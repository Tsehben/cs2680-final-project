"""Markdown rendering of a diagnosis and its citation checks."""

from __future__ import annotations

import json
import re

QUOTE_MATCH_NOTE = (
    "Quote match checks only that each quoted text appears verbatim at the cited "
    "lines of the indexed evidence. A matching quote does not establish that it "
    "supports the claim, and the diagnosis itself has not been checked for "
    "correctness."
)


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}text\n{text}\n{ticks}"


def _indent(text: str, prefix: str = "   ") -> str:
    return text.replace("\n", "\n" + prefix)


def _markers(claim: dict) -> str:
    out = []
    for ref in claim["citations"]:
        if ref["quote_match"]:
            out.append(f"[{ref['id']}]")
        else:
            out.append(f"**[{ref['id']}: FAILED {ref['status']}]**")
    if claim["citation_required"] and not claim["citations"]:
        out.append("**[NO CITATION]**")
    return " ".join(out)


def _claim_line(claim: dict) -> str:
    flag = "⚠️ FLAGGED: " if claim["flagged"] else ""
    return f"{flag}{_indent(claim['text'])} {_markers(claim)}".rstrip()


def render_report(diagnosis: dict, claims: list[dict], check_report: dict, meta: dict,
                  warnings: list[str]) -> str:
    by_path = {c["claim"]: c for c in claims}
    s = check_report["summary"]
    flagged = [c for c in claims if c["flagged"]]
    o, e = diagnosis["outcome"], diagnosis["most_likely_explanation"]
    L = []
    add = L.append

    add(f"# Diagnosis report: `{meta.get('incident_dir')}`")
    add("")
    add(f"Model-generated diagnosis (model `{meta.get('model')}`, one request). "
        "It has not been reviewed by a person.")
    add("")
    add("## Verification summary")
    add("")
    add(f"- **Quote match:** {s['matched']}/{s['total']} citations matched; "
        f"{s['failed']} failed.")
    add(f"- **Citation references:** {len(flagged)} of {len(claims)} claims flagged.")
    add("- **Diagnostic correctness:** not assessed.")
    add("")
    add(f"> {QUOTE_MATCH_NOTE}")
    add("")
    if flagged:
        add("### ⚠️ Flagged claims")
        add("")
        for c in flagged:
            add(f"- `{c['claim']}` ({c['label']}): " + "; ".join(c["problems"]))
        add("")
    if warnings:
        add("### Warnings")
        add("")
        for w in warnings:
            add(f"- {w}")
        add("")

    add("## Outcome")
    add("")
    add(_claim_line(by_path["outcome"]))
    add("")
    for sub, title in (("agent_stop", "Why the agent stopped"),
                       ("submitted_work_failure", "Why the submitted work failed")):
        det = "yes" if o[sub]["determinable"] else "no"
        add(f"### {title}")
        add("")
        add(f"Determinable from the evidence: **{det}**")
        add("")
        add(_claim_line(by_path[f"outcome.{sub}"]))
        add("")

    add("## Observed sequence")
    add("")
    for i in range(1, len(diagnosis["observed_sequence"]) + 1):
        add(f"{i}. {_claim_line(by_path[f'observed_sequence[{i}]'])}")
    add("")

    add("## Most likely explanation (inference)")
    add("")
    add(f"Confidence: **{e['confidence']}**. Evidence sufficient for a root cause: "
        f"**{'yes' if e['evidence_sufficient_for_root_cause'] else 'no'}**.")
    add("")
    add(_claim_line(by_path["most_likely_explanation"]))
    add("")
    add(f"Reasoning: {e['reasoning']}")
    add("")

    add("## Alternative explanations")
    add("")
    if not diagnosis["alternative_explanations"]:
        add("None given.")
    for i, alt in enumerate(diagnosis["alternative_explanations"], start=1):
        add(f"{i}. {_claim_line(by_path[f'alternative_explanations[{i}]'])}")
        add(f"   Assessment: {_indent(alt['assessment'])}")
    add("")

    add("## Uncertainties and evidence limitations")
    add("")
    if not diagnosis["uncertainties"]:
        add("None given.")
    for i in range(1, len(diagnosis["uncertainties"]) + 1):
        add(f"- {_claim_line(by_path[f'uncertainties[{i}]'])}")
    add("")

    add("## Next checks")
    add("")
    if not diagnosis["next_checks"]:
        add("None given.")
    for i, chk in enumerate(diagnosis["next_checks"], start=1):
        add(f"{i}. {_indent(chk['check'])}")
        add(f"   Would distinguish: {_indent(chk['would_distinguish'])}")
    add("")

    add("## Citations")
    add("")
    for r in check_report["results"]:
        verdict = "quote match ✅" if r["quote_match"] else f"FAILED ❌ `{r['status']}`"
        src = r.get("source")
        add(f"### {r.get('id')}: `{src}` lines {r.get('line_start')}–{r.get('line_end')} — {verdict}")
        add("")
        if r.get("reason"):
            add(f"Reason: {r['reason']}")
            add("")
        cite = next((c for c in diagnosis["citations"]
                     if isinstance(c, dict) and c.get("id") == r.get("id")), None)
        quote = cite.get("quote") if isinstance(cite, dict) else None
        if isinstance(quote, str) and quote:
            add("Quoted text:")
            add("")
            add(_fence(quote))
            add("")
        if r.get("source_sha256"):
            add(f"Source sha256: `{r['source_sha256']}`")
            add("")

    add("## Run metadata")
    add("")
    for key in ("model", "response_model", "index_sha256", "request_duration_s",
                "finish_reason"):
        add(f"- {key}: `{meta.get(key)}`")
    usage = meta.get("usage")
    add(f"- usage (as returned by the API): `{json.dumps(usage)}`" if usage is not None
        else "- usage: not returned by the API")
    add("- request_duration_s is the wall-clock time of the single API request, "
        "not human investigation time.")
    add("")
    return "\n".join(L)


def render_failure_report(meta: dict, title: str, details: list[str]) -> str:
    lines = [
        f"# Diagnosis report: `{meta.get('incident_dir')}`",
        "",
        f"## ❌ {title}",
        "",
        "No diagnosis is shown because the model response could not be used.",
        "",
    ]
    lines += [f"- {d}" for d in details]
    lines += [
        "",
        "The raw HTTP response body is preserved in `raw_response.txt`, and the "
        "run details are in `run.json`.",
        "",
    ]
    return "\n".join(lines)
