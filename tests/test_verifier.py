"""Quote-match checks against indexes built from synthetic evidence.

Run with: python3 -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_diagnosis.indexer import build_index, write_index
from agent_diagnosis.verifier import (
    EvidenceIndex,
    VerifyInputError,
    build_report,
    extract_citations,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

EVIDENCE = {
    "agent.jsonl": (
        b'{"step": 1, "tool": "bash", "cmd": "pytest -q"}\n'
        b'{"step": 2, "output": "said \\"done\\"\\nnext"}\n'
        b'{"step": 3, "tool": "bash", "cmd": "pytest -q"}\n'
    ),
    "verify.log": b"header\n  2 failed, 85 passed  \nunresolved",
    "crlf.txt": b"one\r\ntwo\r\n",
    "empty.diff": b"",
    "bad.log": b"\xff\xfe",
}


def cite(id, source, start, end, quote, **extra):
    return {"id": id, "source": source, "line_start": start, "line_end": end, "quote": quote, **extra}


class VerifierTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.incident = self.base / "incident"
        self.incident.mkdir()
        for name, data in EVIDENCE.items():
            (self.incident / name).write_bytes(data)
        self.index_path = self.base / "index.json"
        write_index(build_index(self.incident), self.index_path, self.incident)
        self.index = EvidenceIndex(json.loads(self.index_path.read_text(encoding="utf-8")))

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, *citations):
        return build_report(self.index, list(citations), "i", "c")

    def one(self, citation):
        (result,) = self.check(citation)["results"]
        return result

    # --- matches -------------------------------------------------------

    def test_correct_quote_and_location(self):
        r = self.one(cite("c1", "verify.log", 2, 2, "2 failed, 85 passed"))
        self.assertTrue(r["quote_match"])
        self.assertEqual(r["status"], "match")
        self.assertIsNone(r["reason"])
        self.assertEqual(r["source_sha256"], self.index.files["verify.log"]["sha256"])

    def test_multiline_quote_uses_preserved_line_endings(self):
        self.assertTrue(self.one(cite("c", "verify.log", 1, 2, "header\n  2 failed"))["quote_match"])
        self.assertTrue(self.one(cite("c", "crlf.txt", 1, 2, "one\r\ntwo\r\n"))["quote_match"])
        # A line's own newline is part of the cited text...
        self.assertTrue(self.one(cite("c", "verify.log", 1, 1, "header\n"))["quote_match"])
        # ...but the last line of a file without a final newline has none.
        r = self.one(cite("c", "verify.log", 3, 3, "unresolved\n"))
        self.assertEqual(r["status"], "quote_not_found")

    def test_jsonl_matches_serialized_text_only(self):
        serialized = r'"output": "said \"done\"\nnext"'
        self.assertTrue(self.one(cite("c", "agent.jsonl", 2, 2, serialized))["quote_match"])
        decoded = json.loads(EVIDENCE["agent.jsonl"].splitlines()[1])["output"]
        r = self.one(cite("c", "agent.jsonl", 2, 2, decoded))
        self.assertFalse(r["quote_match"])
        self.assertEqual(r["status"], "quote_not_found")

    def test_exact_whitespace_and_case(self):
        self.assertTrue(self.one(cite("c", "verify.log", 2, 2, "  2 failed, 85 passed  "))["quote_match"])
        self.assertFalse(self.one(cite("c", "verify.log", 2, 2, "2 failed,  85 passed"))["quote_match"])
        self.assertFalse(self.one(cite("c", "verify.log", 3, 3, "Unresolved"))["quote_match"])

    # --- wrong location / invented ---------------------------------------

    def test_real_quote_on_wrong_line(self):
        r = self.one(cite("c", "verify.log", 1, 1, "2 failed, 85 passed"))
        self.assertFalse(r["quote_match"])
        self.assertEqual(r["status"], "quote_not_at_location")
        self.assertEqual(r["found_at"], [{"line_start": 2, "line_end": 2}])
        self.assertIn("line(s) 2", r["reason"])

    def test_quote_spilling_past_cited_range(self):
        r = self.one(cite("c", "verify.log", 1, 1, "header\n  2 failed"))
        self.assertEqual(r["status"], "quote_not_at_location")
        self.assertEqual(r["found_at"], [{"line_start": 1, "line_end": 2}])

    def test_repeated_quote_lists_all_locations(self):
        r = self.one(cite("c", "agent.jsonl", 2, 2, '"cmd": "pytest -q"'))
        self.assertEqual(r["found_at"], [{"line_start": 1, "line_end": 1},
                                         {"line_start": 3, "line_end": 3}])

    def test_invented_quote(self):
        r = self.one(cite("c", "verify.log", 2, 2, "all tests passed"))
        self.assertFalse(r["quote_match"])
        self.assertEqual(r["status"], "quote_not_found")
        self.assertNotIn("found_at", r)

    # --- sources and ranges ---------------------------------------------

    def test_missing_source(self):
        r = self.one(cite("c", "verify.txt", 1, 1, "header"))
        self.assertEqual(r["status"], "source_not_found")
        self.assertIn("did you mean 'verify.log'", r["reason"])
        self.assertIsNone(r["source_sha256"])

    def test_source_must_be_exact_relative_name(self):
        for bad in ("./verify.log", "incident/verify.log", "VERIFY.LOG", "verify.log "):
            with self.subTest(source=bad):
                self.assertEqual(self.one(cite("c", bad, 1, 1, "header"))["status"], "source_not_found")

    def test_source_with_decode_error_is_not_indexed(self):
        r = self.one(cite("c", "bad.log", 1, 1, "x"))
        self.assertEqual(r["status"], "source_not_indexed")
        self.assertIn("decode_error", r["reason"])

    def test_invalid_line_ranges(self):
        cases = {
            (0, 1): "less than 1",
            (-2, 1): "less than 1",
            (3, 2): "before line_start",
            (2, 4): "past the end",
            (4, 4): "past the end",
        }
        for (start, end), reason in cases.items():
            with self.subTest(start=start, end=end):
                r = self.one(cite("c", "verify.log", start, end, "header"))
                self.assertEqual(r["status"], "invalid_range")
                self.assertIn(reason, r["reason"])
                self.assertEqual(r["source_sha256"], self.index.files["verify.log"]["sha256"])

    def test_empty_file_has_no_citable_lines(self):
        r = self.one(cite("c", "empty.diff", 1, 1, "x"))
        self.assertEqual(r["status"], "invalid_range")
        self.assertIn("has 0 line(s)", r["reason"])

    # --- malformed citations and ids ------------------------------------

    def test_malformed_citation_fields(self):
        cases = [
            ({"id": "c", "source": "verify.log", "line_start": 1, "line_end": 1}, "missing field 'quote'"),
            (cite("c", "verify.log", 1, 1, ""), "'quote' must be a nonempty string"),
            (cite("c", "verify.log", "1", 1, "header"), "'line_start' must be an integer"),
            (cite("c", "verify.log", 1, True, "header"), "'line_end' must be an integer"),
            (cite("c", "verify.log", 1.0, 1, "header"), "'line_start' must be an integer"),
            (cite("", "verify.log", 1, 1, "header"), "'id' must be a nonempty string"),
            (cite(7, "verify.log", 1, 1, "header"), "'id' must be a nonempty string"),
            (cite("c", None, 1, 1, "header"), "'source' must be a nonempty string"),
            ("not an object", "must be a JSON object"),
        ]
        for citation, reason in cases:
            with self.subTest(citation=citation):
                r = self.one(citation)
                self.assertEqual(r["status"], "invalid_citation")
                self.assertIn(reason, r["reason"])

    def test_duplicate_ids_fail_every_occurrence(self):
        report = self.check(
            cite("dup", "verify.log", 1, 1, "header"),
            cite("ok", "verify.log", 1, 1, "header"),
            cite("dup", "verify.log", 2, 2, "failed"),
        )
        statuses = [r["status"] for r in report["results"]]
        self.assertEqual(statuses, ["duplicate_id", "match", "duplicate_id"])
        self.assertIn("position 3", report["results"][0]["reason"])
        self.assertIn("position 1", report["results"][2]["reason"])
        self.assertEqual(report["status"], "some_failed")
        sha = self.index.files["verify.log"]["sha256"]
        self.assertTrue(all(r["source_sha256"] == sha for r in report["results"]))

    def test_source_hash_reported_even_for_malformed_citation(self):
        r = self.one(cite("c", "verify.log", 1, 1, ""))
        self.assertEqual(r["status"], "invalid_citation")
        self.assertEqual(r["source_sha256"], self.index.files["verify.log"]["sha256"])

    def test_empty_citations(self):
        report = self.check()
        self.assertEqual(report["status"], "no_citations")
        self.assertEqual(report["summary"]["total"], 0)

    def test_extra_fields_allowed(self):
        self.assertTrue(self.one(cite("c", "verify.log", 1, 1, "header", claim="x"))["quote_match"])

    def test_malformed_citations_document(self):
        for doc, msg in [
            ([], "top level must be a JSON object"),
            ({}, "missing required key 'citations'"),
            ({"citations": {"id": "x"}}, "'citations' must be a list"),
        ]:
            with self.subTest(doc=doc):
                with self.assertRaisesRegex(VerifyInputError, msg):
                    extract_citations(doc)

    def test_edited_index_is_rejected(self):
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        entry = next(f for f in data["files"] if f["path"] == "verify.log")
        entry["lines"][1]["text"] = "  0 failed, 87 passed  "
        with self.assertRaisesRegex(VerifyInputError, "do not reproduce the recorded sha256"):
            EvidenceIndex(data)

    # --- CLI --------------------------------------------------------------

    def run_cli(self, citations_doc, raw: bytes | None = None, output: Path | None = None):
        cpath = self.base / "citations.json"
        if raw is not None:
            cpath.write_bytes(raw)
        else:
            cpath.write_text(json.dumps(citations_doc), encoding="utf-8")
        out = output or (self.base / "report.json")
        proc = subprocess.run(
            [sys.executable, "-m", "agent_diagnosis", "verify",
             str(self.index_path), str(cpath), "--output", str(out)],
            cwd=REPO_ROOT, capture_output=True, text=True,
        )
        return proc, out

    def test_cli_exit_codes(self):
        good = {"citations": [cite("c1", "verify.log", 2, 2, "2 failed")]}
        proc, out = self.run_cli(good)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(out.read_text())["status"], "all_match")

        mixed = {"citations": [cite("c1", "verify.log", 2, 2, "2 failed"),
                               cite("c2", "verify.log", 2, 2, "invented")]}
        proc, out = self.run_cli(mixed)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAIL [2] id='c2': quote_not_found", proc.stdout)

        proc, out = self.run_cli({"citations": []})
        self.assertEqual(proc.returncode, 3)
        self.assertIn("no citations", proc.stdout)
        self.assertEqual(json.loads(out.read_text())["status"], "no_citations")

    def test_cli_malformed_input(self):
        proc, _ = self.run_cli(None, raw=b'{"citations": [')
        self.assertEqual(proc.returncode, 2)
        self.assertIn("is not valid JSON", proc.stderr)

        proc, _ = self.run_cli({"cites": []})
        self.assertEqual(proc.returncode, 2)
        self.assertIn("missing required key 'citations'", proc.stderr)

    def test_cli_refuses_to_overwrite_inputs_or_write_into_incident(self):
        doc = {"citations": [cite("c1", "verify.log", 1, 1, "header")]}
        before = self.index_path.read_bytes()
        proc, _ = self.run_cli(doc, output=self.index_path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("refusing to overwrite input file", proc.stderr)
        self.assertEqual(self.index_path.read_bytes(), before)

        proc, _ = self.run_cli(doc, output=self.incident / "report.json")
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((self.incident / "report.json").exists())


if __name__ == "__main__":
    unittest.main()
