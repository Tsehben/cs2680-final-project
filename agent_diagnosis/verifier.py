"""Quote-match checking of citations against an evidence index.

A citation passes *quote match* when its ``quote`` is an exact substring of
the cited lines of the cited source, as recorded in the index produced by
``agent_diagnosis.indexer``. This checks only that the quote and location
agree with the indexed evidence. Whether the quote supports the claim it is
attached to needs a separate assessment.

Matching convention (diagnosis generation must follow the same one):

* The cited text is lines ``line_start``..``line_end`` (1-based, inclusive),
  each followed by its original ``"\\n"`` if it had one. The last line of a file
  has a ``"\\n"`` only when the index entry's ``ends_with_newline`` is true. A
  ``"\\r"`` from CRLF endings is part of the line text.
* Comparison is exact: case-sensitive, whitespace-sensitive, with no Unicode
  normalization and no trimming.
* For JSONL (and JSON) sources, the quote must come from the original
  serialized text on the physical line, exactly as it appears in the file
  (for example ``\\"`` and ``\\n`` escapes stay as written), not from decoded
  JSON values or a re-serialized record.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
from pathlib import Path

from .indexer import SCHEMA_VERSION as INDEX_SCHEMA_VERSION
from .indexer import join_lines, resolved_output_path, write_json_atomic

REPORT_SCHEMA_VERSION = 1
REQUIRED_FIELDS = ("id", "source", "line_start", "line_end", "quote")
MAX_LOCATIONS_REPORTED = 3

STATUS_MATCH = "match"
STATUS_INVALID = "invalid_citation"
STATUS_DUPLICATE = "duplicate_id"
STATUS_NO_SOURCE = "source_not_found"
STATUS_NOT_INDEXED = "source_not_indexed"
STATUS_BAD_RANGE = "invalid_range"
STATUS_ELSEWHERE = "quote_not_at_location"
STATUS_NOT_FOUND = "quote_not_found"

REPORT_NOTE = (
    "Quote match checks only that each quote appears verbatim at the cited "
    "lines of the indexed evidence. It does not assess whether the quote "
    "supports the associated claim."
)


class VerifyInputError(Exception):
    """Raised when the index or citations file cannot be used at all."""


# ---------------------------------------------------------------- loading


def load_json_file(path: str | os.PathLike, what: str):
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise VerifyInputError(f"cannot read {what} {p}: {exc.strerror or exc}") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VerifyInputError(
            f"{what} {p} is not valid UTF-8 (byte offset {exc.start})"
        ) from None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise VerifyInputError(
            f"{what} {p} is not valid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"
        ) from None


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class EvidenceIndex:
    """Validated view of an index produced by the indexer."""

    def __init__(self, data, label: str = "index"):
        if not isinstance(data, dict):
            raise VerifyInputError(f"{label}: top level must be a JSON object")
        if data.get("schema_version") != INDEX_SCHEMA_VERSION:
            raise VerifyInputError(
                f"{label}: unsupported schema_version {data.get('schema_version')!r} "
                f"(expected {INDEX_SCHEMA_VERSION})"
            )
        files = data.get("files")
        if not isinstance(files, list):
            raise VerifyInputError(f"{label}: 'files' must be a list")

        self.incident_dir = data.get("incident_dir")
        self.files: dict[str, dict] = {}
        self.full_text: dict[str, str] = {}
        for i, entry in enumerate(files):
            where = f"{label}: files[{i}]"
            if not isinstance(entry, dict):
                raise VerifyInputError(f"{where} must be an object")
            path = entry.get("path")
            if not isinstance(path, str) or not path:
                raise VerifyInputError(f"{where}.path must be a nonempty string")
            where = f"{label}: file {path!r}"
            if path in self.files:
                raise VerifyInputError(f"{where} appears more than once")
            lines = entry.get("lines")
            if not isinstance(lines, list):
                raise VerifyInputError(f"{where}: 'lines' must be a list")
            texts = []
            for j, line in enumerate(lines, start=1):
                if not (isinstance(line, dict) and line.get("n") == j and _is_int(line.get("n"))
                        and isinstance(line.get("text"), str)):
                    raise VerifyInputError(
                        f"{where}: lines[{j - 1}] must be {{\"n\": {j}, \"text\": <string>}}"
                    )
                texts.append(line["text"])
            if entry.get("line_count") != len(texts):
                raise VerifyInputError(f"{where}: line_count does not match number of lines")
            ends = entry.get("ends_with_newline")
            if not isinstance(ends, bool):
                raise VerifyInputError(f"{where}: 'ends_with_newline' must be true or false")
            if ends and not texts:
                raise VerifyInputError(f"{where}: ends_with_newline is true but there are no lines")
            sha = entry.get("sha256")
            if not isinstance(sha, str):
                raise VerifyInputError(f"{where}: 'sha256' must be a string")
            full = join_lines(texts, ends)
            if hashlib.sha256(full.encode("utf-8")).hexdigest() != sha:
                raise VerifyInputError(
                    f"{where}: indexed lines do not reproduce the recorded sha256; "
                    "the index is corrupt or was edited"
                )
            self.files[path] = {"texts": texts, "ends_with_newline": ends, "sha256": sha}
            self.full_text[path] = full

        # Files the indexer saw but could not index, so we can explain why.
        self.not_indexed: dict[str, str] = {}
        for kind in ("errors", "skipped"):
            for item in data.get(kind) or []:
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    reason = item.get("error") or item.get("reason") or kind
                    detail = item.get("detail")
                    self.not_indexed[item["path"]] = f"{reason}: {detail}" if detail else str(reason)

    def cited_text(self, path: str, line_start: int, line_end: int) -> str:
        """Lines line_start..line_end, each with its preserved line ending."""
        f = self.files[path]
        texts, n = f["texts"], len(f["texts"])
        return "".join(
            texts[i - 1] + ("\n" if (i < n or f["ends_with_newline"]) else "")
            for i in range(line_start, line_end + 1)
        )

    def locate(self, path: str, quote: str, limit: int = MAX_LOCATIONS_REPORTED) -> list[dict]:
        """Line ranges of up to `limit` occurrences of quote anywhere in the file."""
        full = self.full_text[path]
        found, start = [], full.find(quote)
        while start != -1 and len(found) < limit:
            end = start + len(quote) - 1
            found.append({
                "line_start": full.count("\n", 0, start) + 1,
                "line_end": full.count("\n", 0, end) + 1,
            })
            start = full.find(quote, start + 1)
        return found


def extract_citations(data, label: str = "citations") -> list:
    if not isinstance(data, dict):
        raise VerifyInputError(f"{label}: top level must be a JSON object with a 'citations' list")
    if "citations" not in data:
        raise VerifyInputError(f"{label}: missing required key 'citations'")
    citations = data["citations"]
    if not isinstance(citations, list):
        raise VerifyInputError(
            f"{label}: 'citations' must be a list, got {type(citations).__name__}"
        )
    return citations


# --------------------------------------------------------------- checking


def _field_problems(c) -> list[str]:
    if not isinstance(c, dict):
        return [f"citation must be a JSON object, got {type(c).__name__}"]
    problems = [f"missing field '{k}'" for k in REQUIRED_FIELDS if k not in c]
    if "id" in c and not (isinstance(c["id"], str) and c["id"]):
        problems.append("'id' must be a nonempty string")
    if "source" in c and not (isinstance(c["source"], str) and c["source"]):
        problems.append("'source' must be a nonempty string")
    for k in ("line_start", "line_end"):
        if k in c and not _is_int(c[k]):
            problems.append(f"'{k}' must be an integer, got {json.dumps(c[k])}")
    if "quote" in c and not (isinstance(c["quote"], str) and c["quote"]):
        problems.append("'quote' must be a nonempty string")
    return problems


def check_citations(index: EvidenceIndex, citations: list) -> list[dict]:
    id_positions: dict[str, list[int]] = {}
    for pos, c in enumerate(citations, start=1):
        if isinstance(c, dict) and isinstance(c.get("id"), str) and c["id"]:
            id_positions.setdefault(c["id"], []).append(pos)

    results = []
    for pos, c in enumerate(citations, start=1):
        get = c.get if isinstance(c, dict) else (lambda _k: None)
        result = {
            "position": pos,
            "id": get("id"),
            "source": get("source"),
            "line_start": get("line_start"),
            "line_end": get("line_end"),
            "quote_match": False,
            "status": None,
            "reason": None,
            "source_sha256": None,
        }
        if isinstance(result["source"], str) and result["source"] in index.files:
            result["source_sha256"] = index.files[result["source"]]["sha256"]
        results.append(result)

        def fail(status, reason, **extra):
            result.update(status=status, reason=reason, **extra)

        problems = _field_problems(c)
        if problems:
            fail(STATUS_INVALID, "; ".join(problems))
            continue

        cid, source, start, end, quote = (c[k] for k in REQUIRED_FIELDS)
        others = [p for p in id_positions[cid] if p != pos]
        if others:
            fail(STATUS_DUPLICATE,
                 f"id {cid!r} is not unique; also used by citation(s) at position "
                 + ", ".join(map(str, others)))
            continue

        if source not in index.files:
            if source in index.not_indexed:
                fail(STATUS_NOT_INDEXED,
                     f"source {source!r} was not indexed ({index.not_indexed[source]})")
            else:
                hint = difflib.get_close_matches(source, list(index.files), n=1)
                fail(STATUS_NO_SOURCE,
                     f"source {source!r} is not in the index"
                     + (f"; did you mean {hint[0]!r}?" if hint else ""))
            continue

        line_count = len(index.files[source]["texts"])
        if start < 1:
            fail(STATUS_BAD_RANGE, f"line_start {start} is less than 1")
            continue
        if end < start:
            fail(STATUS_BAD_RANGE, f"line_end {end} is before line_start {start}")
            continue
        if end > line_count:
            fail(STATUS_BAD_RANGE,
                 f"line_end {end} is past the end of {source!r}, which has {line_count} line(s)")
            continue

        if quote in index.cited_text(source, start, end):
            result.update(quote_match=True, status=STATUS_MATCH)
            continue

        found = index.locate(source, quote)
        if found:
            where = ", ".join(
                f"{f['line_start']}" if f["line_start"] == f["line_end"]
                else f"{f['line_start']}-{f['line_end']}"
                for f in found
            )
            fail(STATUS_ELSEWHERE,
                 f"quote is not within lines {start}-{end} but occurs in {source!r} "
                 f"at line(s) {where}",
                 found_at=found)
        else:
            fail(STATUS_NOT_FOUND, f"quote does not occur anywhere in {source!r}")
    return results


def build_report(index: EvidenceIndex, citations: list, index_path, citations_path) -> dict:
    results = check_citations(index, citations)
    matched = sum(r["quote_match"] for r in results)
    by_status: dict[str, int] = {}
    for r in results:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    if not results:
        status = "no_citations"
    elif matched == len(results):
        status = "all_match"
    else:
        status = "some_failed"
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "check": "quote_match",
        "note": REPORT_NOTE,
        "index_path": str(index_path),
        "citations_path": str(citations_path),
        "status": status,
        "summary": {
            "total": len(results),
            "matched": matched,
            "failed": len(results) - matched,
            "by_status": by_status,
        },
        "results": results,
    }


def verify_files(index_path, citations_path) -> tuple[dict, EvidenceIndex]:
    index = EvidenceIndex(load_json_file(index_path, "index"), label=f"index {index_path}")
    citations = extract_citations(
        load_json_file(citations_path, "citations file"), label=f"citations file {citations_path}"
    )
    return build_report(index, citations, index_path, citations_path), index


def check_output_path(output, index: EvidenceIndex, *inputs) -> None:
    out = resolved_output_path(output)
    for p in inputs:
        if out == resolved_output_path(p):
            raise VerifyInputError(f"refusing to overwrite input file {p} with the report")
    if isinstance(index.incident_dir, str) and Path(index.incident_dir).is_dir():
        if out.is_relative_to(Path(index.incident_dir).resolve()):
            raise VerifyInputError(
                f"refusing to write the report inside the incident directory: {output}"
            )


def write_report(report: dict, output) -> Path:
    return write_json_atomic(report, output)
