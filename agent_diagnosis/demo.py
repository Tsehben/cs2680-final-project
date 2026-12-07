"""Offline demo of quote matching on a small SYNTHETIC incident.

python3 -m agent_diagnosis demo

Indexes examples/synthetic-demo/incident in memory, checks the citations in
examples/synthetic-demo/citations.json, and prints one result per citation.
No network access, no API key, and no files written. All demo data is invented.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .indexer import IndexBuildError, build_index
from .verifier import EvidenceIndex, VerifyInputError, check_citations, extract_citations

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "examples" / "synthetic-demo"

EXIT_AS_EXPECTED = 0
EXIT_UNEXPECTED = 1
EXIT_BAD_INPUT = 2


def run_demo(example_dir=DEFAULT_DIR, stdout=None, stderr=None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    example_dir = Path(example_dir)
    try:
        index = EvidenceIndex(build_index(example_dir / "incident"), label="demo index")
        data = json.loads((example_dir / "citations.json").read_text(encoding="utf-8"))
        citations = extract_citations(data)
    except (IndexBuildError, VerifyInputError, OSError, ValueError) as exc:
        print(f"error: demo input unusable: {exc}", file=err)
        return EXIT_BAD_INPUT

    say = lambda s="": print(s, file=out)  # noqa: E731
    say("SYNTHETIC DEMO: the evidence and citations are invented for this example.")
    shown = example_dir / "incident"
    try:
        shown = shown.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        pass
    say(f"Evidence: {shown} ({len(index.files)} files, indexed in memory)")
    say("Offline: no API request, no files written.")
    results = check_citations(index, citations)
    unexpected = 0
    for c, r in zip(citations, results):
        verdict = "MATCH" if r["quote_match"] else "REJECTED"
        expected = c.get("expect")
        if expected and (expected == "match") != r["quote_match"]:
            unexpected += 1
            verdict += "  (UNEXPECTED)"
        say()
        say(f"{r['id']}  {verdict}  {r['source']} lines {r['line_start']}-{r['line_end']}")
        say(f"    claim: {c.get('claim', '')}")
        say(f"    quote: {json.dumps(c.get('quote'))}")
        if r["quote_match"]:
            say("    cited text contains the quote exactly")
        else:
            say(f"    {r['status']}: {r['reason']}")
    say()
    matched = sum(1 for r in results if r["quote_match"])
    say(f"quote match: {matched}/{len(citations)} matched, {len(citations) - matched} rejected.")
    say("Quote match checks that the words are in the file. It does not check that the claim "
        "follows from them (see c3).")
    return EXIT_UNEXPECTED if unexpected else EXIT_AS_EXPECTED
