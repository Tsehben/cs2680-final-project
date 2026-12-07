"""Offline preflight of a prepared request: does it contain only the case evidence?

Checks a request.json written by a dry run of diagnose, direct, or review:

1. evidence_files: the files framed in the request are exactly the files in the
   index (same paths and SHA-256), with no others.
2. evidence_text: the rendered evidence block appears verbatim, so every line
   sent is the indexed original line.
3. forbidden_strings: none of the given strings (other task IDs, reference
   labels) appears outside the evidence block. Occurrences inside the case's
   own original files are reported separately as notes, since they are part of
   the case evidence rather than something added to the prompt.
4. forbidden_files: no line (of at least MIN_LINE_CHARS characters) of a
   protected file, such as human notes or a reference answer, appears anywhere
   in the request, and the file's hash is not framed as evidence.
5. api_key: the value of the API key environment variable, if set, does not
   appear. The value is never printed.

No network access. The report never prints forbidden-file contents.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from .config import ENV_API_KEY
from .prompt import render_evidence
from .verifier import EvidenceIndex, VerifyInputError, load_json_file

MIN_LINE_CHARS = 20
_HEADER = re.compile(r'<<<BEGIN FILE (EV-[0-9a-f]+) path=("(?:[^"\\]|\\.)*") sha256=([0-9a-f]{64}) ')


class PreflightInputError(Exception):
    pass


def _request_text(body: dict) -> str:
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not all(
            isinstance(m, dict) and isinstance(m.get("content"), str) for m in msgs):
        raise PreflightInputError("request.json has no list of messages with string content")
    return "\n".join(m["content"] for m in msgs)


def run_preflight(request_path, index_path, *, forbid_strings=(), forbid_files=(),
                  env=None) -> dict:
    env = os.environ if env is None else env
    try:
        body = load_json_file(Path(request_path), "request")
        index_data = load_json_file(Path(index_path), "index")
        index = EvidenceIndex(index_data, label=f"index {index_path}")
    except VerifyInputError as exc:
        raise PreflightInputError(str(exc)) from None
    if not isinstance(body, dict):
        raise PreflightInputError("request.json must be a JSON object")
    text = _request_text(body)
    checks = {}

    # 1. Framed files == indexed files.
    framed = {}
    for m in _HEADER.finditer(text):
        framed.setdefault(json.loads(m.group(2)), set()).add(m.group(3))
    indexed = {p: {f["sha256"]} for p, f in index.files.items()}
    problems = []
    for p in sorted(set(framed) | set(indexed)):
        if p not in indexed:
            problems.append(f"framed but not in the index: {p}")
        elif p not in framed:
            problems.append(f"indexed but not framed: {p}")
        elif framed[p] != indexed[p]:
            problems.append(f"hash differs from the index: {p}")
    checks["evidence_files"] = {"ok": not problems, "files": sorted(indexed), "problems": problems}

    # 2. Evidence text verbatim.
    evidence = render_evidence(index)
    count = text.count(evidence)
    checks["evidence_text"] = {
        "ok": count == 1,
        "detail": "rendered evidence appears exactly once" if count == 1
        else f"rendered evidence appears {count} times (expected exactly once)",
    }

    # 3. Forbidden strings, outside vs. inside the case's own evidence.
    outside = text.replace(evidence, "\u0000", 1) if count else text
    hits, notes = [], []
    for s in forbid_strings:
        if not s:
            continue
        n_out = outside.lower().count(s.lower())
        n_in = evidence.lower().count(s.lower()) if count else 0
        if n_out:
            hits.append({"string": s, "occurrences_outside_evidence": n_out})
        if n_in:
            notes.append({"string": s, "occurrences_in_case_evidence": n_in})
    checks["forbidden_strings"] = {"ok": not hits, "checked": len([s for s in forbid_strings if s]),
                                   "hits": hits, "in_case_evidence": notes}

    # 4. Protected files: no long line and no hash appears.
    file_results = []
    for fp in forbid_files:
        data = Path(fp).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        lines = [ln.strip() for ln in data.decode("utf-8", errors="replace").splitlines()
                 if len(ln.strip()) >= MIN_LINE_CHARS]
        leaked = sum(1 for ln in lines if ln in text)
        file_results.append({"file": str(fp), "sha256": sha, "lines_checked": len(lines),
                             "lines_found_in_request": leaked,
                             "hash_framed_as_evidence": sha in {h for hs in framed.values() for h in hs}})
    checks["forbidden_files"] = {
        "ok": all(r["lines_found_in_request"] == 0 and not r["hash_framed_as_evidence"]
                  for r in file_results),
        "files": file_results,
    }

    # 5. API key (value never printed).
    key = env.get(ENV_API_KEY)
    checks["api_key"] = {"ok": not (key and key in text),
                         "detail": "key not set in environment; nothing to check" if not key
                         else ("key value found in request" if key in text else "key value not in request")}

    return {
        "request": str(request_path),
        "request_sha256": hashlib.sha256(Path(request_path).read_bytes()).hexdigest(),
        "index": str(index_path),
        "index_sha256": hashlib.sha256(Path(index_path).read_bytes()).hexdigest(),
        "ok": all(c["ok"] for c in checks.values()),
        "checks": checks,
    }
