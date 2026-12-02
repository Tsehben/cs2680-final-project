"""Markdown rendering of an AI evidence review beside the original diagnosis.

The original diagnosis text is reproduced unchanged. Each field is followed by
the review's judgment, or by a visible UNRESOLVED / UNREVIEWED marker. Review
judgments are labelled as AI evidence review and never presented as verified.
"""

from __future__ import annotations

import json

from .report import _fence

SECTIONS = (
    ("outcome", "Outcome"),
    ("observed_sequence", "Observed sequence"),
    ("most_likely_explanation", "Most likely explanation (inference)"),
    ("alternative_explanations", "Alternative explanations"),
    ("uncertainties", "Uncertainties and evidence limitations"),
    ("next_checks", "Next checks"),
)

DISCLAIMER = (
    "This is an **AI evidence review**: a second model's judgments about whether each field "
    "of a model-generated diagnosis follows from the indexed evidence. The judgments have "
    "not been checked by a person. A favorable judgment, or a quotation that matches its "
    "cited lines, does not establish that the diagnosis is correct. The original diagnosis "
    "text is reproduced unchanged."
)

QUOTE_NOTE = (
    "Quote match checks only that each quoted text appears verbatim at the cited lines. It "
    "does not check that the quotation supports the judgment or claim it is attached to."
)


def _blockquote(text: str) -> str:
    return "\n".join("> " + line if line else ">" for line in text.split("\n"))


def _orig_markers(ids, orig_by_id) -> str:
    out = []
    for cid in ids:
        r = orig_by_id.get(cid)
        if r is None:
            out.append(f"[{cid} ❌ unknown id]")
        elif r["quote_match"]:
            out.append(f"[{cid} ✅]")
        else:
            out.append(f"[{cid} ❌ {r['status']}]")
    return " ".join(out)


def _review_markers(refs) -> str:
    return " ".join(f"[{r['id']} ✅]" if r["quote_match"] else f"[{r['id']} ❌ {r['status']}]"
                    for r in refs)


def _original(row, orig_by_id) -> str:
    kind = row["kind"]
    name = row["path"].rsplit(".", 1)[-1]
    if kind == "assertion":
        body = f"{name}: **{json.dumps(row['value'])}**"
    else:
        body = row["value"]
    marks = _orig_markers(row["diagnosis_citation_ids"], orig_by_id)
    head = f"Original diagnosis ({kind})" + (f", citing {marks}" if marks else "") + ":"
    return head + "\n\n" + _blockquote(body)


def _verdict(v: str) -> str:
    return v.replace("_", " ")


def _review_block(row) -> str:
    st = row["status"]
    if st == "reviewed":
        line = (f"**AI evidence review: {_verdict(row['verdict'])}.** {row['explanation']}"
                + (f" {_review_markers(row['citations'])}" if row["citations"] else ""))
        for n in row["notes"]:
            line += f" _(Note: {n}.)_"
        return line
    if st == "citation_problem":
        return (f"**⚠️ AI evidence review: UNRESOLVED (reviewer citation problem).** Stated "
                f"verdict: {_verdict(row['verdict'])}. {row['explanation']} "
                f"{_review_markers(row['citations'])}\n\nProblems: " + "; ".join(row["problems"]))
    if st == "not_reviewed":
        return ("**⚠️ AI evidence review: UNRESOLVED (not reviewed).** The review has no entry "
                "for this field. A missing entry is not approval.")
    if st == "duplicate_entries":
        lines = ["**⚠️ AI evidence review: UNRESOLVED (duplicate entries).** "
                 + "; ".join(row["problems"]) + ". The conflicting entries were:"]
        for e in row["entries"]:
            lines.append(f"- entry {e['position']}: verdict {e.get('verdict')!r}: "
                         f"{e.get('explanation')}")
        return "\n".join(lines)
    if st == "malformed_entry":
        return ("**⚠️ AI evidence review: UNRESOLVED (malformed entry).** "
                + "; ".join(row["problems"]))
    if st == "review_failed":
        return ("**⚠️ AI evidence review: UNREVIEWED.** The review failed, so this field was "
                "not reviewed.")
    return f"**⚠️ AI evidence review: UNRESOLVED ({st}).**"


def render_review_report(rows: list[dict], orig_check: dict, meta: dict, *,
                         assessment: dict | None = None, review_check: dict | None = None,
                         review: dict | None = None,
                         failure: tuple[str, list[str]] | None = None) -> str:
    orig_by_id = {}
    for r in orig_check["results"]:
        if isinstance(r.get("id"), str):
            orig_by_id.setdefault(r["id"], r)
    L = []
    add = L.append

    add(f"# AI evidence review: `{meta.get('diagnosis_dir')}`")
    add("")
    add(f"Reviewer model `{meta.get('model')}`, one request. Evidence: `{meta.get('incident_dir')}`.")
    add("")
    add(f"> {DISCLAIMER}")
    add("")
    add("## Review status")
    add("")
    if failure:
        title, details = failure
        add(f"**❌ Review failed: {title}.** The original diagnosis below is **unreviewed**.")
        add("")
        for d in details:
            add(f"- {d}")
        add("")
        add("The raw HTTP response body is preserved in `raw_response.txt`, and the run "
            "details are in `run.json`.")
        add("")
    else:
        s = assessment["summary"]
        q = review_check["summary"]
        add(f"- **Field coverage:** {s['fields_reviewed']} of {s['fields_total']} fields "
            f"reviewed; **{s['fields_unresolved']} unresolved**.")
        add(f"- **Reviewer citations (quote match):** {q['matched']}/{q['total']} matched; "
            f"{q['failed']} failed.")
        v = s["verdicts_on_reviewed_fields"]
        add("- **AI verdicts on reviewed fields:** "
            + ", ".join(f"{_verdict(k)} {n}" for k, n in v.items()) + ".")
        add(f"- **Entries naming unknown fields:** {s['unknown_field_entries']}.")
        add("- **Diagnostic correctness:** not established by this review.")
        add("")
        add(f"> {QUOTE_NOTE}")
        add("")
        unresolved = [r for r in rows if not r["resolved"]]
        if unresolved:
            add("### ⚠️ Unresolved fields")
            add("")
            for r in unresolved:
                add(f"- `{r['path']}` ({r['status']}): " + "; ".join(r["problems"]))
            add("")
        if assessment["warnings"]:
            add("### Warnings")
            add("")
            for w in assessment["warnings"]:
                add(f"- {w}")
            add("")

    add("## Original diagnosis with AI evidence review")
    add("")
    for key, title in SECTIONS:
        section_rows = [r for r in rows if r["section"] == key]
        add(f"### {title}")
        add("")
        if not section_rows:
            add("No fields in this section.")
            add("")
        for r in section_rows:
            add(f"#### `{r['path']}`")
            add("")
            add(_original(r, orig_by_id))
            add("")
            add(_review_block(r))
            add("")

    if assessment and assessment["unknown_entries"]:
        add("## Review entries for unknown fields (not applied)")
        add("")
        for u in assessment["unknown_entries"]:
            e = u["entry"]
            add(f"- entry {u['position']}, field `{u['field']}`: verdict "
                f"{e.get('verdict')!r}: {e.get('explanation')}")
        add("")

    if review_check is not None:
        add("## Reviewer citations")
        add("")
        if not review_check["results"]:
            add("The review cited no evidence.")
            add("")
        cites = review.get("citations", []) if isinstance(review, dict) else []
        for r in review_check["results"]:
            verdict = "quote match ✅" if r["quote_match"] else f"FAILED ❌ `{r['status']}`"
            add(f"### {r.get('id')}: `{r.get('source')}` lines {r.get('line_start')}–"
                f"{r.get('line_end')} — {verdict}")
            add("")
            if r.get("reason"):
                add(f"Reason: {r['reason']}")
                add("")
            cite = next((c for c in cites if isinstance(c, dict) and c.get("id") == r.get("id")),
                        None)
            quote = cite.get("quote") if isinstance(cite, dict) else None
            if isinstance(quote, str) and quote:
                add(_fence(quote))
                add("")

    add("## Original diagnosis citations (quote match, rechecked)")
    add("")
    for r in orig_check["results"]:
        verdict = "quote match ✅" if r["quote_match"] else f"FAILED ❌ `{r['status']}`"
        add(f"- {r.get('id')}: `{r.get('source')}` lines {r.get('line_start')}–"
            f"{r.get('line_end')}: {verdict}")
    add("")

    add("## Run metadata")
    add("")
    for key in ("model", "response_model", "diagnosis_sha256", "index_sha256",
                "request_duration_s", "finish_reason"):
        add(f"- {key}: `{meta.get(key)}`")
    if "usage" in meta:
        usage = meta.get("usage")
        add(f"- usage (as returned by the API): `{json.dumps(usage)}`" if usage is not None
            else "- usage: not returned by the API")
    add("- request_duration_s is the wall-clock time of the single API request, not human "
        "investigation time.")
    add("")
    return "\n".join(L)
