"""The review command: one model request that judges an existing diagnosis.

The diagnosis directory is only read. Outputs go to a separate directory:

  request.json         the exact request body
  fields.json          the enumerated diagnosis fields under review
  raw_response.txt     the HTTP response body, byte for byte
  model_output.txt     the assistant message text
  review.json          the parsed review (only if it passed format validation)
  citations.json       the reviewer's citations, in the verify command's input format
  citation-check.json  the verifier's quote-match report for those citations
  review-report.md     the annotated report: original diagnosis + AI evidence review
  run.json             run metadata (never contains the API key)

A dry run writes request.json, fields.json, and run.json and makes no network
request. A field counts as reviewed only when exactly one well-formed entry
covers it and every citation it uses passes quote match. Anything else stays
visibly unresolved; a missing entry is never treated as approval.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .client import parse_chat_response
from .config import Config, redact_url
from .diagnose import (DURATION_NOTE, EXIT_API_ERROR, EXIT_CITATION_FAILURES,
                       EXIT_INVALID_RESPONSE, EXIT_OK, EXIT_REJECTED, DiagnoseInputError,
                       _append_ledger, _check_paths, _ledger_count, _now, _sha256,
                       _write_bytes_atomic, default_client_factory, estimate_tokens)
from .indexer import write_json_atomic
from .prompt import prompt_chars
from .review_prompt import REVIEW_PROMPT_VERSION, VERDICTS, build_review_messages
from .review_report import render_review_report
from .schema import DiagnosisParseError, parse_model_content, validate_schema
from .verifier import EvidenceIndex, VerifyInputError, build_report, load_json_file

# Exit codes (same meanings as diagnose):
#   0 every field reviewed exactly once and every reviewer citation matched
#   1 some fields unresolved, unknown field paths, or reviewer citation failures
#   2 rejected before sending   3 unusable response   4 API request failed
# Exit 0 says the review is complete. It says nothing about whether the
# diagnosis is correct.

OUT_REQUEST = "request.json"
OUT_FIELDS = "fields.json"
OUT_RAW = "raw_response.txt"
OUT_MODEL_TEXT = "model_output.txt"
OUT_REVIEW = "review.json"
OUT_CITATIONS = "citations.json"
OUT_CHECK = "citation-check.json"
OUT_REPORT = "review-report.md"
OUT_META = "run.json"
ALL_OUTPUTS = (OUT_REQUEST, OUT_FIELDS, OUT_RAW, OUT_MODEL_TEXT, OUT_REVIEW, OUT_CITATIONS,
               OUT_CHECK, OUT_REPORT, OUT_META)
DRY_RUN_OUTPUTS = {OUT_REQUEST, OUT_FIELDS, OUT_META}

DIAGNOSIS_FILE = "diagnosis.json"
DIAGNOSIS_META = "run.json"

STATUS_REVIEWED = "reviewed"
STATUS_NOT_REVIEWED = "not_reviewed"
STATUS_DUPLICATE = "duplicate_entries"
STATUS_MALFORMED = "malformed_entry"
STATUS_CITATION_PROBLEM = "citation_problem"
STATUS_REVIEW_FAILED = "review_failed"

REVIEW_TOP_LEVEL_KEYS = ("field_reviews", "citations")


class ReviewInputError(Exception):
    pass


# ------------------------------------------------------------ field enumeration


def enumerate_fields(d: dict) -> list[dict]:
    """List every substantive field of a schema-valid diagnosis with a stable path.

    Paths use 1-based list positions, matching the diagnosis report. Kinds:
    claim (prose to check), assertion (a stated value), proposal (a next check).
    """
    fields: list[dict] = []

    def add(path, section, kind, value, citation_ids=()):
        fields.append({"path": path, "section": section, "kind": kind, "value": value,
                       "diagnosis_citation_ids": list(citation_ids)})

    o = d["outcome"]
    add("outcome.summary", "outcome", "claim", o["summary"], o["citation_ids"])
    for sub in ("agent_stop", "submitted_work_failure"):
        s = o[sub]
        add(f"outcome.{sub}.finding", "outcome", "claim", s["finding"], s["citation_ids"])
        add(f"outcome.{sub}.determinable", "outcome", "assertion", s["determinable"],
            s["citation_ids"])
    for i, item in enumerate(d["observed_sequence"], start=1):
        add(f"observed_sequence[{i}].observation", "observed_sequence", "claim",
            item["observation"], item["citation_ids"])
    e = d["most_likely_explanation"]
    ids = e["supporting_citation_ids"]
    add("most_likely_explanation.statement", "most_likely_explanation", "claim",
        e["statement"], ids)
    add("most_likely_explanation.reasoning", "most_likely_explanation", "claim",
        e["reasoning"], ids)
    add("most_likely_explanation.confidence", "most_likely_explanation", "assertion",
        e["confidence"], ids)
    add("most_likely_explanation.evidence_sufficient_for_root_cause",
        "most_likely_explanation", "assertion", e["evidence_sufficient_for_root_cause"], ids)
    for i, item in enumerate(d["alternative_explanations"], start=1):
        add(f"alternative_explanations[{i}].statement", "alternative_explanations", "claim",
            item["statement"], item["citation_ids"])
        add(f"alternative_explanations[{i}].assessment", "alternative_explanations", "claim",
            item["assessment"], item["citation_ids"])
    for i, item in enumerate(d["uncertainties"], start=1):
        add(f"uncertainties[{i}].statement", "uncertainties", "claim", item["statement"],
            item["citation_ids"])
    for i, item in enumerate(d["next_checks"], start=1):
        add(f"next_checks[{i}].check", "next_checks", "proposal", item["check"])
        add(f"next_checks[{i}].would_distinguish", "next_checks", "proposal",
            item["would_distinguish"])
    return fields


# ------------------------------------------------------------ review validation


def validate_review_format(r: dict) -> list[str]:
    """Whole-response problems. Problems with single entries are handled per field."""
    errors = [f"missing required key {k!r}" for k in REVIEW_TOP_LEVEL_KEYS if k not in r]
    if errors:
        return errors
    if not isinstance(r["field_reviews"], list):
        errors.append("field_reviews must be a list")
    elif not r["field_reviews"]:
        errors.append("field_reviews must not be empty")
    if not isinstance(r["citations"], list):
        errors.append("citations must be a list")
    return errors


def _entry_problems(e: dict) -> list[str]:
    problems = []
    if e.get("verdict") not in VERDICTS:
        problems.append(f"verdict {e.get('verdict')!r} is not one of {', '.join(VERDICTS)}")
    if not isinstance(e.get("explanation"), str) or not e["explanation"].strip():
        problems.append("explanation must be a nonempty string")
    ids = e.get("citation_ids")
    if not isinstance(ids, list) or not all(isinstance(x, str) and x for x in ids):
        problems.append("citation_ids must be a list of citation id strings")
    return problems


def assess_review(fields: list[dict], review: dict, check_report: dict) -> dict:
    """Resolve each enumerated field against the review entries and citation checks."""
    known = {f["path"] for f in fields}
    by_path: dict[str, list[tuple[int, dict]]] = {}
    unknown, unpathed = [], []
    for pos, e in enumerate(review["field_reviews"], start=1):
        if not isinstance(e, dict) or not isinstance(e.get("field"), str):
            unpathed.append({"position": pos, "entry": e,
                             "problem": "entry is not an object with a string 'field'"})
        elif e["field"] not in known:
            unknown.append({"position": pos, "field": e["field"], "entry": e})
        else:
            by_path.setdefault(e["field"], []).append((pos, e))

    results_by_id: dict[str, list[dict]] = {}
    for res in check_report["results"]:
        if isinstance(res.get("id"), str):
            results_by_id.setdefault(res["id"], []).append(res)

    out_fields, referenced = [], set()
    for f in fields:
        entries = by_path.get(f["path"], [])
        row = dict(f, status=None, verdict=None, explanation=None, citations=[], problems=[],
                   notes=[], entries=[{"position": p, **e} for p, e in entries])
        if not entries:
            row["status"] = STATUS_NOT_REVIEWED
            row["problems"].append("no review entry for this field")
        elif len(entries) > 1:
            row["status"] = STATUS_DUPLICATE
            row["problems"].append(
                f"{len(entries)} review entries (positions "
                f"{', '.join(str(p) for p, _ in entries)}); none is used")
            for _, e in entries:
                if isinstance(e.get("citation_ids"), list):
                    referenced.update(x for x in e["citation_ids"] if isinstance(x, str))
        else:
            e = entries[0][1]
            problems = _entry_problems(e)
            if problems:
                row["status"] = STATUS_MALFORMED
                row["problems"] += problems
            else:
                row["verdict"], row["explanation"] = e["verdict"], e["explanation"]
                for cid in e["citation_ids"]:
                    referenced.add(cid)
                    matches = results_by_id.get(cid)
                    if not matches:
                        row["citations"].append({"id": cid, "status": "unknown_citation_id",
                                                 "quote_match": False})
                        row["problems"].append(f"cites {cid!r}, which is not in the "
                                               "reviewer's citations list")
                        continue
                    res = matches[0]
                    row["citations"].append({"id": cid, "status": res["status"],
                                             "quote_match": res["quote_match"]})
                    if not res["quote_match"]:
                        row["problems"].append(
                            f"reviewer citation {cid!r} failed quote match ({res['status']})")
                row["status"] = STATUS_CITATION_PROBLEM if row["problems"] else STATUS_REVIEWED
                if not e["citation_ids"] and e["verdict"] != "insufficient_evidence":
                    row["notes"].append("no evidence cited for this judgment")
        row["resolved"] = row["status"] == STATUS_REVIEWED
        out_fields.append(row)

    warnings = [f"reviewer citation {cid!r} is not referenced by any review entry"
                for cid in sorted(results_by_id) if cid not in referenced]
    for u in unknown:
        warnings.append(f"review entry {u['position']} names unknown field {u['field']!r}; "
                        "it was not applied to any field")
    for u in unpathed:
        warnings.append(f"review entry {u['position']}: {u['problem']}")

    by_status: dict[str, int] = {}
    by_verdict = {v: 0 for v in VERDICTS}
    for row in out_fields:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        if row["resolved"]:
            by_verdict[row["verdict"]] += 1
    summary = {
        "fields_total": len(out_fields),
        "fields_reviewed": by_status.get(STATUS_REVIEWED, 0),
        "fields_unresolved": len(out_fields) - by_status.get(STATUS_REVIEWED, 0),
        "by_status": by_status,
        "verdicts_on_reviewed_fields": by_verdict,
        "unknown_field_entries": len(unknown),
        "malformed_entries_without_field": len(unpathed),
    }
    return {"fields": out_fields, "unknown_entries": unknown, "unpathed_entries": unpathed,
            "warnings": warnings, "summary": summary}


def unreviewed_fields(fields: list[dict], reason: str) -> list[dict]:
    return [dict(f, status=STATUS_REVIEW_FAILED, resolved=False, verdict=None, explanation=None,
                 citations=[], problems=[reason], notes=[], entries=[]) for f in fields]


# ------------------------------------------------------------ inputs


def load_diagnosis(diagnosis_dir: Path, index_sha: str) -> tuple[dict, str]:
    path = diagnosis_dir / DIAGNOSIS_FILE
    if not diagnosis_dir.is_dir():
        raise ReviewInputError(f"diagnosis directory not found: {diagnosis_dir}")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ReviewInputError(f"cannot read {path}: {exc.strerror or exc}") from None
    try:
        diagnosis = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReviewInputError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(diagnosis, dict):
        raise ReviewInputError(f"{path} must contain a JSON object")
    errors = validate_schema(diagnosis)
    if errors:
        raise ReviewInputError(f"{path} is not a valid diagnosis: " + "; ".join(errors))
    meta_path = diagnosis_dir / DIAGNOSIS_META
    if meta_path.exists():
        try:
            recorded = json.loads(meta_path.read_text(encoding="utf-8")).get("index_sha256")
        except (OSError, ValueError, AttributeError):
            recorded = None
        if isinstance(recorded, str) and recorded != index_sha:
            raise ReviewInputError(
                f"the diagnosis was generated from a different index (sha256 {recorded}); "
                f"this index has sha256 {index_sha}")
    return diagnosis, _sha256(raw)


# ------------------------------------------------------------ command


def run_review(index_path, diagnosis_dir, output_dir, *, dry_run: bool, config: Config,
               client_factory=default_client_factory, overwrite: bool = False,
               stdout=None, stderr=None) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    def say(msg=""):
        print(msg, file=stdout)

    def fail(msg, code):
        print(f"error: {msg}", file=stderr)
        return code

    index_path, diag_dir, out_dir = Path(index_path), Path(diagnosis_dir), Path(output_dir)

    # 1. Validate inputs and output location. The diagnosis directory is read only.
    try:
        index_data = load_json_file(index_path, "index")
        index = EvidenceIndex(index_data, label=f"index {index_path}")
        index_sha = _sha256(index_path.read_bytes())
        diagnosis, diagnosis_sha = load_diagnosis(diag_dir, index_sha)
        _check_paths(index_path, out_dir, index, config, overwrite, outputs=ALL_OUTPUTS,
                     dry_run_outputs=DRY_RUN_OUTPUTS, protected_dirs=(("diagnosis", diag_dir),))
    except (VerifyInputError, DiagnoseInputError, ReviewInputError) as exc:
        return fail(str(exc), EXIT_REJECTED)

    fields = enumerate_fields(diagnosis)
    # The diagnosis's own citations, quote-matched in memory for display only.
    orig_check = build_report(index, diagnosis["citations"], index_path,
                              diag_dir / DIAGNOSIS_FILE)

    # 2. Build the request. Nothing is truncated.
    messages = build_review_messages(index, index_data, diagnosis, fields)
    body = {"model": config.model, "messages": messages,
            "max_tokens": config.max_output_tokens, "stream": False}
    body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
    chars = prompt_chars(messages)
    tokens = estimate_tokens(messages, config.tokenizer_path)
    missing = config.missing()
    oversized = config.max_prompt_chars is not None and chars > config.max_prompt_chars

    meta = {
        "tool": "python3 -m agent_diagnosis review",
        "schema_version": 1,
        "review_prompt_version": REVIEW_PROMPT_VERSION,
        "mode": "dry_run" if dry_run else "live",
        "started_at_utc": _now(),
        "index_path": str(index_path),
        "index_sha256": index_sha,
        "incident_dir": index.incident_dir,
        "diagnosis_dir": str(diag_dir),
        "diagnosis_sha256": diagnosis_sha,
        "fields_enumerated": len(fields),
        "model": config.model,
        "model_source": config.model_source,
        "base_url": redact_url(config.base_url),
        "config": config.public(),
        "prompt": {
            "chars": chars,
            "chars_by_role": {m["role"]: len(m["content"]) for m in messages},
            "request_body_bytes": len(body_bytes),
            "request_sha256": _sha256(body_bytes),
            "max_prompt_chars": config.max_prompt_chars,
            "within_limit": None if config.max_prompt_chars is None else not oversized,
        },
        "token_estimate": tokens,
        "structured_output": "not requested from the API; JSON is requested in the prompt "
                             "and validated locally",
        "automatic_retries": 0,
        "api_calls": 0,
        "label": "AI evidence review: model judgments, not verified diagnostic truth",
    }

    out_dir.mkdir(parents=True, exist_ok=True)

    def save_meta(status, code, **extra):
        meta.update(status=status, exit_code=code, finished_at_utc=_now(), **extra)
        write_json_atomic(meta, out_dir / OUT_META)

    # 3. Dry run: no client is created and nothing is sent.
    if dry_run:
        write_json_atomic(body, out_dir / OUT_REQUEST)
        write_json_atomic({"fields": fields}, out_dir / OUT_FIELDS)
        ready = not missing and not config.problems and not oversized
        save_meta("dry_run", EXIT_OK, live_run_ready=ready, missing_config=missing,
                  config_problems=config.problems)
        say("dry run: no API request was made")
        say(f"diagnosis: {diag_dir / DIAGNOSIS_FILE}; {len(fields)} field(s) to review")
        say(f"prompt: {chars} characters ({', '.join(f'{k} {v}' for k, v in meta['prompt']['chars_by_role'].items())}); "
            f"request body {len(body_bytes)} bytes")
        if tokens["available"]:
            say(f"token ESTIMATE: {tokens['tokens']} tokens ({tokens['note']})")
        else:
            say(f"token estimate: unavailable ({tokens['reason']})")
        if config.max_prompt_chars is None:
            say("prompt limit: not configured")
        else:
            say(f"prompt limit: {config.max_prompt_chars} characters -> "
                + ("EXCEEDED; a live run would be rejected" if oversized else "within limit"))
        for p in config.problems:
            say(f"invalid configuration: {p}")
        if missing:
            say("missing configuration for a live run:")
            for m in missing:
                say(f"  - {m}")
        say(f"live run ready: {'yes' if ready else 'no'}")
        say(f"wrote {OUT_REQUEST}, {OUT_FIELDS}, {OUT_META} -> {out_dir}")
        return EXIT_OK

    # 4. Live run: refuse before sending anything if not fully configured.
    if config.problems:
        return fail("invalid configuration: " + "; ".join(config.problems), EXIT_REJECTED)
    if missing:
        return fail("missing configuration: " + "; ".join(missing), EXIT_REJECTED)
    if oversized:
        return fail(f"prompt is {chars} characters, over the configured limit of "
                    f"{config.max_prompt_chars}; nothing was sent and nothing was truncated",
                    EXIT_REJECTED)
    ledger = Path(config.ledger_path)
    try:
        used = _ledger_count(ledger)
    except DiagnoseInputError as exc:
        return fail(str(exc), EXIT_REJECTED)
    if used >= config.request_budget:
        return fail(f"request budget spent: {used} of {config.request_budget} live requests "
                    f"recorded in {ledger}", EXIT_REJECTED)

    for name in ALL_OUTPUTS:
        (out_dir / name).unlink(missing_ok=True)
    write_json_atomic(body, out_dir / OUT_REQUEST)
    write_json_atomic({"fields": fields}, out_dir / OUT_FIELDS)
    _append_ledger(ledger, {"time_utc": _now(), "command": "review",
                            "index_sha256": index_sha, "diagnosis_sha256": diagnosis_sha,
                            "request_sha256": meta["prompt"]["request_sha256"],
                            "model": config.model, "output_dir": str(out_dir)})
    meta["request_budget"] = {"limit": config.request_budget, "used_including_this": used + 1}

    # 5. Exactly one request.
    client = client_factory(config)
    meta["api_calls"] = 1
    raw = client.send(body)
    _write_bytes_atomic(raw.body, out_dir / OUT_RAW)
    meta.update(request_duration_s=round(raw.duration_s, 3), request_duration_note=DURATION_NOTE,
                http_status=raw.http_status, raw_response_sha256=_sha256(raw.body))

    def invalid(status, code, title, details):
        rows = unreviewed_fields(fields, f"review failed: {title}")
        (out_dir / OUT_REPORT).write_text(
            render_review_report(rows, orig_check, meta, failure=(title, details)),
            encoding="utf-8")
        save_meta(status, code, errors=details)
        for d in details:
            print(f"error: {d}", file=stderr)
        say(f"{title}; every field is left unreviewed; raw response saved to {out_dir / OUT_RAW}")
        return code

    if raw.error or raw.http_status is None or not 200 <= raw.http_status < 300:
        return invalid("api_error", EXIT_API_ERROR, "API request failed",
                       [raw.error or f"HTTP status {raw.http_status}"])

    chat = parse_chat_response(raw.body)
    meta.update(usage=chat.usage, usage_note="as returned by the API; null when not returned",
                finish_reason=chat.finish_reason, response_model=chat.response_model)
    if chat.error:
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Model response could not be read", [chat.error])
    (out_dir / OUT_MODEL_TEXT).write_text(chat.content, encoding="utf-8")

    try:
        review, parse_notes = parse_model_content(chat.content)
    except DiagnosisParseError as exc:
        details = [str(exc).replace("model output", "review output")]
        if chat.finish_reason == "length":
            details.append("finish_reason is 'length': the output hit max_tokens and was cut off")
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Review output is not valid JSON", details)
    if chat.finish_reason == "length":
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Review output was cut off at max_tokens",
                       ["finish_reason is 'length': the output hit max_tokens. It parses as "
                        "JSON but may be incomplete, so it is not accepted"])
    meta["parse_notes"] = parse_notes
    format_errors = validate_review_format(review)
    if format_errors:
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Review output does not match the review format", format_errors)

    # 6. Check reviewer citations with the existing verifier, resolve fields, render.
    write_json_atomic(review, out_dir / OUT_REVIEW)
    write_json_atomic({"label": "citations extracted from the AI evidence review",
                       "citations": review["citations"]}, out_dir / OUT_CITATIONS)
    check = build_report(index, review["citations"], index_path, out_dir / OUT_CITATIONS)
    write_json_atomic(check, out_dir / OUT_CHECK)
    assessment = assess_review(fields, review, check)
    s, q = assessment["summary"], check["summary"]
    ok = (s["fields_unresolved"] == 0 and q["failed"] == 0 and not assessment["unknown_entries"]
          and not assessment["unpathed_entries"])
    code = EXIT_OK if ok else EXIT_CITATION_FAILURES
    meta.update(coverage=s, reviewer_quote_match=q, warnings=assessment["warnings"],
                unresolved_fields=[{"field": r["path"], "status": r["status"],
                                    "problems": r["problems"]}
                                   for r in assessment["fields"] if not r["resolved"]],
                correctness_note="The review's verdicts are model judgments. Quote match does "
                                 "not establish that a quote supports a judgment, and a "
                                 "favorable review does not establish that the diagnosis is "
                                 "correct.")
    (out_dir / OUT_REPORT).write_text(
        render_review_report(assessment["fields"], orig_check, meta, assessment=assessment,
                             review_check=check, review=review),
        encoding="utf-8")
    save_meta("complete" if ok else "unresolved", code)

    say(f"fields reviewed: {s['fields_reviewed']}/{s['fields_total']}; "
        f"unresolved: {s['fields_unresolved']}")
    say("AI verdicts on reviewed fields: "
        + ", ".join(f"{k} {v}" for k, v in s["verdicts_on_reviewed_fields"].items()))
    say(f"reviewer quote match: {q['matched']}/{q['total']} citation(s) matched")
    for r in assessment["fields"]:
        if not r["resolved"]:
            say(f"UNRESOLVED {r['path']} ({r['status']}): " + "; ".join(r["problems"]))
    for w in assessment["warnings"]:
        say(f"warning: {w}")
    say(f"request duration: {meta['request_duration_s']} s (API request only)")
    say(f"report: {out_dir / OUT_REPORT}")
    return code
