"""The diagnose command: one model request -> validated, citation-checked report.

Outputs written to the output directory:

  request.json         the exact request body (model, messages, max_tokens)
  raw_response.txt     the HTTP response body, byte for byte
  model_output.txt     the assistant message text extracted from the response
  diagnosis.json       the parsed diagnosis (only if it passed schema validation)
  citations.json       the diagnosis citations in the verify command's input format
  citation-check.json  the verifier's quote-match report
  report.md            the Markdown report
  run.json             run metadata (never contains the API key)

A dry run writes only request.json and run.json and makes no network request.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

from .client import ChatClient, OpenAICompatibleClient, parse_chat_response
from .config import ENV_TOKENIZER, Config, redact_url
from .indexer import resolved_output_path, write_json_atomic
from .prompt import PROMPT_VERSION, build_messages, prompt_chars
from .report import render_failure_report, render_report
from .schema import (DiagnosisParseError, assess_claims, limit_warnings, parse_model_content,
                     validate_schema)
from .verifier import EvidenceIndex, VerifyInputError, build_report, load_json_file

EXIT_OK = 0
EXIT_CITATION_FAILURES = 1
EXIT_REJECTED = 2          # bad input, missing config, oversized prompt, budget spent
EXIT_INVALID_RESPONSE = 3  # response could not be parsed or failed schema validation
EXIT_API_ERROR = 4         # the request failed (HTTP error, timeout, connection)

OUT_REQUEST = "request.json"
OUT_RAW = "raw_response.txt"
OUT_MODEL_TEXT = "model_output.txt"
OUT_DIAGNOSIS = "diagnosis.json"
OUT_CITATIONS = "citations.json"
OUT_CHECK = "citation-check.json"
OUT_REPORT = "report.md"
OUT_META = "run.json"
ALL_OUTPUTS = (OUT_REQUEST, OUT_RAW, OUT_MODEL_TEXT, OUT_DIAGNOSIS, OUT_CITATIONS,
               OUT_CHECK, OUT_REPORT, OUT_META)
DRY_RUN_OUTPUTS = {OUT_REQUEST, OUT_META}

DURATION_NOTE = ("request_duration_s is the wall-clock time of the single API request; "
                 "it is not human investigation time.")


class DiagnoseInputError(Exception):
    pass


def default_client_factory(config: Config) -> ChatClient:
    return OpenAICompatibleClient(config.base_url, config.api_key, config.timeout_s)


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_bytes_atomic(data: bytes, path: Path) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def estimate_tokens(messages: list[dict], tokenizer_path: str | None) -> dict:
    """Token count with a locally configured tokenizer.json, or why there is none."""
    if not tokenizer_path:
        return {"available": False,
                "reason": f"no tokenizer configured (set {ENV_TOKENIZER} to a local "
                          "tokenizer.json for the served model)"}
    try:
        from tokenizers import Tokenizer  # optional; never downloads anything
    except ImportError:
        return {"available": False, "reason": "the 'tokenizers' package is not installed"}
    try:
        tok = Tokenizer.from_file(tokenizer_path)
    except Exception as exc:  # noqa: BLE001 - report any load failure
        return {"available": False,
                "reason": f"could not load tokenizer {tokenizer_path}: {type(exc).__name__}"}
    count = sum(len(tok.encode(m["content"]).ids) for m in messages)
    return {"available": True, "label": "ESTIMATE", "tokens": count, "tokenizer": tokenizer_path,
            "note": "message content only; excludes chat-template and role tokens"}


def _check_paths(index_path: Path, out_dir: Path, index: EvidenceIndex, config: Config,
                 overwrite: bool, *, outputs=ALL_OUTPUTS, dry_run_outputs=DRY_RUN_OUTPUTS,
                 protected_dirs: tuple = ()) -> None:
    """Refuse output locations that could overwrite evidence or inputs.

    ``protected_dirs`` are (label, path) pairs, such as a diagnosis being
    reviewed, that the output directory must neither be inside nor contain.
    """
    out_real = resolved_output_path(out_dir)
    if out_dir.exists() and not out_dir.is_dir():
        raise DiagnoseInputError(f"output path exists and is not a directory: {out_dir}")
    if isinstance(index.incident_dir, str) and Path(index.incident_dir).is_dir():
        incident = Path(index.incident_dir).resolve()
        if out_real.is_relative_to(incident) or incident.is_relative_to(out_real):
            raise DiagnoseInputError(
                f"output directory must be outside the incident directory: {out_dir}")
        if resolved_output_path(config.ledger_path).is_relative_to(incident):
            raise DiagnoseInputError("the request ledger must be outside the incident directory")
    for label, d in protected_dirs:
        d_real = Path(d).resolve()
        if out_real.is_relative_to(d_real) or d_real.is_relative_to(out_real):
            raise DiagnoseInputError(
                f"output directory must be outside the {label} directory: {out_dir}")
    protected = {resolved_output_path(index_path), resolved_output_path(config.ledger_path)}
    for name in outputs:
        if out_real / name in protected:
            raise DiagnoseInputError(
                f"refusing to overwrite input file {out_real / name} with {name}")
    if out_dir.is_dir() and not overwrite:
        existing = {name for name in outputs if (out_dir / name).exists()}
        if existing and not (existing <= dry_run_outputs and _is_dry_run_dir(out_dir)):
            raise DiagnoseInputError(
                f"{out_dir} already contains results ({', '.join(sorted(existing))}); "
                "choose a new --output-dir or pass --overwrite")


def _is_dry_run_dir(out_dir: Path) -> bool:
    try:
        return json.loads((out_dir / OUT_META).read_text(encoding="utf-8")).get("mode") == "dry_run"
    except (OSError, ValueError, AttributeError):
        return False


def _ledger_count(path: Path) -> int:
    if not path.exists():
        return 0
    count = 0
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            json.loads(line)
        except json.JSONDecodeError:
            raise DiagnoseInputError(f"request ledger {path} line {n} is not valid JSON") from None
        count += 1
    return count


def _append_ledger(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def run_diagnose(index_path, output_dir, *, dry_run: bool, config: Config,
                 client_factory=default_client_factory, overwrite: bool = False,
                 stdout=None, stderr=None) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    def say(msg=""):
        print(msg, file=stdout)

    def fail(msg, code):
        print(f"error: {msg}", file=stderr)
        return code

    index_path, out_dir = Path(index_path), Path(output_dir)

    # 1. Validate the index with the existing verifier code.
    try:
        index_data = load_json_file(index_path, "index")
        index = EvidenceIndex(index_data, label=f"index {index_path}")
        _check_paths(index_path, out_dir, index, config, overwrite)
    except (VerifyInputError, DiagnoseInputError) as exc:
        return fail(str(exc), EXIT_REJECTED)
    index_sha = _sha256(index_path.read_bytes())

    # 2. Build the request. Nothing is truncated.
    messages = build_messages(index, index_data)
    body = {"model": config.model, "messages": messages,
            "max_tokens": config.max_output_tokens, "stream": False}
    body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
    chars = prompt_chars(messages)
    tokens = estimate_tokens(messages, config.tokenizer_path)
    missing = config.missing()
    oversized = config.max_prompt_chars is not None and chars > config.max_prompt_chars

    meta = {
        "tool": "python3 -m agent_diagnosis diagnose",
        "schema_version": 1,
        "prompt_version": PROMPT_VERSION,
        "mode": "dry_run" if dry_run else "live",
        "started_at_utc": _now(),
        "index_path": str(index_path),
        "index_sha256": index_sha,
        "incident_dir": index.incident_dir,
        "evidence_files": [{"path": p, "sha256": f["sha256"], "lines": len(f["texts"])}
                           for p, f in sorted(index.files.items())],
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
        "structured_output": "not requested from the API (no documented support on the course "
                             "endpoint); JSON is requested in the prompt and validated locally",
        "automatic_retries": 0,
        "api_calls": 0,
    }

    out_dir.mkdir(parents=True, exist_ok=True)

    def save_meta(status, code, **extra):
        meta.update(status=status, exit_code=code, finished_at_utc=_now(), **extra)
        write_json_atomic(meta, out_dir / OUT_META)

    # 3. Dry run: write the prepared request and stop. No client is created.
    if dry_run:
        write_json_atomic(body, out_dir / OUT_REQUEST)
        ready = not missing and not config.problems and not oversized
        save_meta("dry_run", EXIT_OK, live_run_ready=ready, missing_config=missing,
                  config_problems=config.problems)
        n_lines = sum(len(f["texts"]) for f in index.files.values())
        say("dry run: no API request was made")
        say(f"evidence: {len(index.files)} file(s), {n_lines} line(s) from {index.incident_dir}")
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
        say(f"wrote {OUT_REQUEST}, {OUT_META} -> {out_dir}")
        return EXIT_OK

    # 4. Live run: refuse before sending anything if not fully configured.
    if config.problems:
        return fail("invalid configuration: " + "; ".join(config.problems), EXIT_REJECTED)
    if missing:
        return fail("missing configuration: " + "; ".join(missing), EXIT_REJECTED)
    if oversized:
        return fail(f"prompt is {chars} characters, over the configured limit of "
                    f"{config.max_prompt_chars}; nothing was sent and no evidence was truncated",
                    EXIT_REJECTED)
    ledger = Path(config.ledger_path)
    try:
        used = _ledger_count(ledger)
    except DiagnoseInputError as exc:
        return fail(str(exc), EXIT_REJECTED)
    if used >= config.request_budget:
        return fail(f"request budget spent: {used} of {config.request_budget} live requests "
                    f"recorded in {ledger}", EXIT_REJECTED)

    # Remove this command's own earlier outputs (dry-run files, or results the user
    # chose to --overwrite) so stale files never sit beside the new response.
    for name in ALL_OUTPUTS:
        (out_dir / name).unlink(missing_ok=True)
    write_json_atomic(body, out_dir / OUT_REQUEST)
    _append_ledger(ledger, {"time_utc": _now(), "index_sha256": index_sha,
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
        (out_dir / OUT_REPORT).write_text(render_failure_report(meta, title, details),
                                          encoding="utf-8")
        save_meta(status, code, errors=details)
        for d in details:
            print(f"error: {d}", file=stderr)
        say(f"{title}; raw response saved to {out_dir / OUT_RAW}")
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
        diagnosis, parse_notes = parse_model_content(chat.content)
    except DiagnosisParseError as exc:
        details = [str(exc)]
        if chat.finish_reason == "length":
            details.append("finish_reason is 'length': the output hit max_tokens and was cut off")
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Model output is not valid JSON", details)
    if chat.finish_reason == "length":
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Model output was cut off at max_tokens",
                       ["finish_reason is 'length': the output hit max_tokens. It parses as "
                        "JSON but may be incomplete, so it is not accepted"])
    meta["parse_notes"] = parse_notes
    schema_errors = validate_schema(diagnosis)
    if schema_errors:
        return invalid("invalid_response", EXIT_INVALID_RESPONSE,
                       "Model output does not match the diagnosis format", schema_errors)

    # 6. Check citations with the existing verifier, then render.
    write_json_atomic(diagnosis, out_dir / OUT_DIAGNOSIS)
    write_json_atomic({"label": "citations extracted from the model's diagnosis",
                       "citations": diagnosis["citations"]}, out_dir / OUT_CITATIONS)
    check = build_report(index, diagnosis["citations"], index_path, out_dir / OUT_CITATIONS)
    write_json_atomic(check, out_dir / OUT_CHECK)
    claims, warnings = assess_claims(diagnosis, check)
    warnings += limit_warnings(diagnosis)
    flagged = [c for c in claims if c["flagged"]]
    s = check["summary"]
    ok = s["failed"] == 0 and not flagged
    code = EXIT_OK if ok else EXIT_CITATION_FAILURES
    meta.update(quote_match=s, claims_total=len(claims), claims_flagged=len(flagged),
                flagged_claims=[{"claim": c["claim"], "problems": c["problems"]} for c in flagged],
                warnings=warnings,
                correctness_note="Quote match does not establish that a quote supports its "
                                 "claim; diagnostic correctness was not assessed.")
    (out_dir / OUT_REPORT).write_text(render_report(diagnosis, claims, check, meta, warnings),
                                      encoding="utf-8")
    save_meta("ok" if ok else "citation_failures", code)

    say(f"quote match: {s['matched']}/{s['total']} citation(s) matched")
    say(f"claims flagged: {len(flagged)} of {len(claims)}")
    for c in flagged:
        say(f"FLAGGED {c['claim']}: " + "; ".join(c["problems"]))
    for w in warnings:
        say(f"warning: {w}")
    say(f"request duration: {meta['request_duration_s']} s (API request only)")
    say(f"report: {out_dir / OUT_REPORT}")
    return code
