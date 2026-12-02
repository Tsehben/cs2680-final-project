"""Parsing and validation of the model's structured diagnosis.

Two kinds of problem are distinguished:

* Schema errors (missing sections, wrong types, unparseable JSON) make the
  response unusable: no report body is rendered, and the raw response is kept.
* Citation reference problems (a claim citing an unknown id, or a claim that
  needs a citation but has none) leave the diagnosis readable: the affected
  claims are flagged in the report and the command exits nonzero.

Nothing is repaired. The only text removed before parsing is a leading
``<think>...</think>`` block or one enclosing Markdown code fence, and each
removal is recorded in ``parse_notes``.
"""

from __future__ import annotations

import json
import re

from .prompt import (MAX_ALTERNATIVES, MAX_CITATIONS, MAX_OBSERVED_STEPS, MAX_PROSE_WORDS,
                     MAX_QUOTE_CHARS)

CONFIDENCE_LEVELS = ("low", "medium", "high")

TOP_LEVEL_KEYS = (
    "outcome", "observed_sequence", "most_likely_explanation",
    "alternative_explanations", "uncertainties", "next_checks", "citations",
)

_THINK_RE = re.compile(r"\A\s*<think>.*?</think>\s*", re.DOTALL)
_FENCE_RE = re.compile(r"\A```(?:json)?[ \t]*\n(.*)\n```\Z", re.DOTALL)


class DiagnosisParseError(Exception):
    pass


def _reject_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise DiagnosisParseError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def parse_model_content(content: str) -> tuple[dict, list[str]]:
    notes = []
    text = content
    m = _THINK_RE.match(text)
    if m:
        text = text[m.end():]
        notes.append("removed a leading <think>...</think> block before parsing")
    text = text.strip()
    m = _FENCE_RE.match(text)
    if m:
        text = m.group(1)
        notes.append("removed one enclosing Markdown code fence before parsing")
    try:
        obj = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise DiagnosisParseError(
            f"model output is not a single JSON object: {exc.msg} (line {exc.lineno}, "
            f"column {exc.colno})"
        ) from None
    if not isinstance(obj, dict):
        raise DiagnosisParseError(f"model output is JSON {type(obj).__name__}, not an object")
    return obj, notes


# ------------------------------------------------------------ schema checks


class _Checker:
    def __init__(self):
        self.errors: list[str] = []

    def obj(self, value, where) -> bool:
        if not isinstance(value, dict):
            self.errors.append(f"{where} must be an object")
            return False
        return True

    def text(self, parent, key, where):
        value = parent.get(key)
        if not isinstance(value, str) or not value.strip():
            self.errors.append(f"{where}.{key} must be a nonempty string")

    def boolean(self, parent, key, where):
        if not isinstance(parent.get(key), bool):
            self.errors.append(f"{where}.{key} must be true or false")

    def id_list(self, parent, key, where):
        value = parent.get(key)
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            self.errors.append(f"{where}.{key} must be a list of citation id strings")

    def items(self, parent, key, nonempty=False):
        value = parent.get(key)
        if not isinstance(value, list):
            self.errors.append(f"{key} must be a list")
            return []
        if nonempty and not value:
            self.errors.append(f"{key} must not be empty")
        good = []
        for i, item in enumerate(value, start=1):
            if self.obj(item, f"{key}[{i}]"):
                good.append((i, item))
        return good


def validate_schema(d: dict) -> list[str]:
    c = _Checker()
    for key in TOP_LEVEL_KEYS:
        if key not in d:
            c.errors.append(f"missing required section {key!r}")
    if c.errors:
        return c.errors

    if c.obj(d["outcome"], "outcome"):
        o = d["outcome"]
        c.text(o, "summary", "outcome")
        c.id_list(o, "citation_ids", "outcome")
        for sub in ("agent_stop", "submitted_work_failure"):
            where = f"outcome.{sub}"
            if c.obj(o.get(sub), where):
                c.text(o[sub], "finding", where)
                c.boolean(o[sub], "determinable", where)
                c.id_list(o[sub], "citation_ids", where)

    for i, item in c.items(d, "observed_sequence", nonempty=True):
        c.text(item, "observation", f"observed_sequence[{i}]")
        c.id_list(item, "citation_ids", f"observed_sequence[{i}]")

    if c.obj(d["most_likely_explanation"], "most_likely_explanation"):
        e, where = d["most_likely_explanation"], "most_likely_explanation"
        if e.get("kind") != "inference":
            c.errors.append(f"{where}.kind must be \"inference\"")
        c.text(e, "statement", where)
        c.text(e, "reasoning", where)
        if e.get("confidence") not in CONFIDENCE_LEVELS:
            c.errors.append(f"{where}.confidence must be one of {', '.join(CONFIDENCE_LEVELS)}")
        c.boolean(e, "evidence_sufficient_for_root_cause", where)
        c.id_list(e, "supporting_citation_ids", where)

    for i, item in c.items(d, "alternative_explanations"):
        c.text(item, "statement", f"alternative_explanations[{i}]")
        c.text(item, "assessment", f"alternative_explanations[{i}]")
        c.id_list(item, "citation_ids", f"alternative_explanations[{i}]")

    for i, item in c.items(d, "uncertainties"):
        c.text(item, "statement", f"uncertainties[{i}]")
        c.id_list(item, "citation_ids", f"uncertainties[{i}]")

    for i, item in c.items(d, "next_checks"):
        c.text(item, "check", f"next_checks[{i}]")
        c.text(item, "would_distinguish", f"next_checks[{i}]")

    if not isinstance(d["citations"], list):
        c.errors.append("citations must be a list")
    elif not d["citations"]:
        c.errors.append("citations must not be empty")
    # Individual citation fields are checked by the existing verifier.
    return c.errors


# ----------------------------------------------------------------- claims


def iter_claims(d: dict):
    """Yield (claim_path, label, text, citation_ids, citation_required) for each claim."""
    o = d["outcome"]
    yield "outcome", "Outcome", o["summary"], o["citation_ids"], True
    for sub, label in (("agent_stop", "Why the agent stopped"),
                       ("submitted_work_failure", "Why the submitted work failed")):
        s = o[sub]
        yield f"outcome.{sub}", label, s["finding"], s["citation_ids"], s["determinable"]
    for i, item in enumerate(d["observed_sequence"], start=1):
        yield (f"observed_sequence[{i}]", f"Observed step {i}", item["observation"],
               item["citation_ids"], True)
    e = d["most_likely_explanation"]
    yield ("most_likely_explanation", "Most likely explanation (inference)", e["statement"],
           e["supporting_citation_ids"], True)
    for i, item in enumerate(d["alternative_explanations"], start=1):
        yield (f"alternative_explanations[{i}]", f"Alternative {i}", item["statement"],
               item["citation_ids"], False)
    for i, item in enumerate(d["uncertainties"], start=1):
        yield (f"uncertainties[{i}]", f"Uncertainty {i}", item["statement"],
               item["citation_ids"], False)


def assess_claims(d: dict, check_report: dict) -> tuple[list[dict], list[str]]:
    """Combine claim citation references with quote-match results.

    Returns (claims, warnings). A claim is flagged when it cites an unknown id,
    cites a citation that failed quote match, or lacks a required citation.
    """
    results_by_id: dict[str, list[dict]] = {}
    for r in check_report["results"]:
        if isinstance(r.get("id"), str):
            results_by_id.setdefault(r["id"], []).append(r)

    claims, referenced = [], set()
    for path, label, text, ids, required in iter_claims(d):
        problems, refs = [], []
        if required and not ids:
            problems.append("no citation for a claim that requires evidence")
        for cid in ids:
            referenced.add(cid)
            matches = results_by_id.get(cid)
            if not matches:
                refs.append({"id": cid, "status": "unknown_citation_id", "quote_match": False})
                problems.append(f"cites {cid!r}, which is not in the citations list")
                continue
            r = matches[0]
            refs.append({"id": cid, "status": r["status"], "quote_match": r["quote_match"]})
            if not r["quote_match"]:
                problems.append(f"citation {cid!r} failed quote match ({r['status']})")
        claims.append({
            "claim": path, "label": label, "text": text, "citations": refs,
            "citation_required": required, "flagged": bool(problems), "problems": problems,
        })

    warnings = [
        f"citation {cid!r} is not referenced by any claim"
        for cid in sorted(results_by_id) if cid not in referenced
    ]
    return claims, warnings


def _prose(d: dict):
    o = d["outcome"]
    yield o["summary"]
    yield o["agent_stop"]["finding"]
    yield o["submitted_work_failure"]["finding"]
    for item in d["observed_sequence"]:
        yield item["observation"]
    e = d["most_likely_explanation"]
    yield e["statement"]
    yield e["reasoning"]
    for item in d["alternative_explanations"]:
        yield item["statement"]
        yield item["assessment"]
    for item in d["uncertainties"]:
        yield item["statement"]
    for item in d["next_checks"]:
        yield item["check"]
        yield item["would_distinguish"]


def limit_warnings(d: dict) -> list[str]:
    """Report where a schema-valid diagnosis exceeds the prompt's length limits.

    Nothing is trimmed or rejected: exceeding a limit is a warning only.
    """
    warnings = []
    for key, limit in (("observed_sequence", MAX_OBSERVED_STEPS),
                       ("alternative_explanations", MAX_ALTERNATIVES),
                       ("citations", MAX_CITATIONS)):
        if len(d[key]) > limit:
            warnings.append(f"{key} has {len(d[key])} entries; the prompt allows at most {limit}")
    for c in d["citations"]:
        if isinstance(c, dict) and isinstance(c.get("quote"), str) \
                and len(c["quote"]) > MAX_QUOTE_CHARS:
            warnings.append(f"citation {c.get('id')!r} quote is {len(c['quote'])} characters; "
                            f"the prompt allows at most {MAX_QUOTE_CHARS}")
    words = sum(len(t.split()) for t in _prose(d))
    if words > MAX_PROSE_WORDS:
        warnings.append(f"prose is {words} words; the prompt asks for about "
                        f"{MAX_PROSE_WORDS} at most")
    return warnings
