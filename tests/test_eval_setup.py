"""Offline tests for the evaluation setup: include-mode indexing, the direct-model
baseline, and request preflight. Synthetic fixtures and fake clients only.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from agent_diagnosis.client import RawResponse
from agent_diagnosis.config import Config
from agent_diagnosis.diagnose import run_diagnose
from agent_diagnosis.direct import run_direct
from agent_diagnosis.direct_prompt import build_direct_messages
from agent_diagnosis.indexer import IndexBuildError, build_index, write_index
from agent_diagnosis.preflight import run_preflight
from agent_diagnosis.prompt import build_messages, not_indexed_note, render_evidence
from agent_diagnosis.verifier import EvidenceIndex

from tests.test_diagnose import API_KEY, FakeClient, chat_body, fake_ok

CASE_FILES = {
    "logs/task-a/run_1.jsonl": b'{"event": "run_start"}\n{"event": "run_end", "reason": "done"}\n',
    "patches/task-a.diff": b"--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old\n+new\n",
    "eval/task-a/output.json": b'{"tests": [{"name": "test_x", "status": "FAILED"}]}\n',
}
OTHER_FILES = {
    "logs/task-a/run_0.jsonl": b'{"event": "run_start", "note": "EARLIER-RUN-SAME-TASK"}\n',
    "logs/task-b/run_1.jsonl": b'{"event": "run_start", "note": "OTHER-TASK-B-SECRET"}\n',
    "patches/task-b.diff": b"+OTHER-TASK-B-PATCH\n",
    "reference/gold.diff": b"+GOLD-PATCH-SECRET\n",
    "samples.csv": b"id,tests\ntask-b,OTHER\n",
}
NOTES = "- Human finding: THE-HUMAN-NOTES-ANSWER is that the loop skips a row.\n"


class EvalBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.shared = self.base / "shared"
        for rel, data in {**CASE_FILES, **OTHER_FILES}.items():
            p = self.shared / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.originals = {rel: hashlib.sha256((self.shared / rel).read_bytes()).hexdigest()
                          for rel in {**CASE_FILES, **OTHER_FILES}}
        self.work = self.base / "work"
        self.work.mkdir()
        self.notes = self.work / "notes.md"
        self.notes.write_text(NOTES, encoding="utf-8")
        self.index_path = self.work / "index.json"
        write_index(build_index(self.shared, include=list(CASE_FILES)), self.index_path, self.shared)
        self.ledger = self.work / "ledger.jsonl"

    def tearDown(self):
        for rel, sha in self.originals.items():
            self.assertEqual(hashlib.sha256((self.shared / rel).read_bytes()).hexdigest(), sha,
                             f"original evidence changed: {rel}")
        self._tmp.cleanup()

    def config(self, **kw) -> Config:
        values = dict(base_url="https://example.invalid/v1", api_key=API_KEY, model="test-model",
                      model_source="test", max_prompt_chars=1_000_000, max_output_tokens=4000,
                      request_budget=10, ledger_path=str(self.ledger))
        values.update(kw)
        return Config(**values)

    def index(self):
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        return data, EvidenceIndex(data)

    def direct(self, out, *, dry_run=False, client=None, **kw):
        stdout, stderr = io.StringIO(), io.StringIO()

        def factory(cfg):
            if client is None:
                raise AssertionError("no client may be created")
            return client
        code = run_direct(self.index_path, out, dry_run=dry_run, config=self.config(**kw),
                          client_factory=factory, stdout=stdout, stderr=stderr)
        return code, stdout.getvalue(), stderr.getvalue()


class IncludeIndexTest(EvalBase):
    def test_only_named_files_are_read_and_listed(self):
        data, index = self.index()
        self.assertEqual(sorted(index.files), sorted(CASE_FILES))
        self.assertEqual(data["skipped"], [])
        self.assertEqual(data["selection"]["mode"], "include")
        blob = self.index_path.read_text(encoding="utf-8")
        for marker in ("EARLIER-RUN-SAME-TASK", "OTHER-TASK-B", "GOLD-PATCH", "task-b", "samples.csv"):
            self.assertNotIn(marker, blob)

    def test_bad_selections_are_refused(self):
        bad = [["/etc/passwd"], ["../outside.jsonl"], ["logs/task-a/missing.jsonl"],
               ["samples.csv"], ["patches/task-a.diff", "patches/task-a.diff"], ["logs"]]
        for include in bad:
            with self.subTest(include=include), self.assertRaises(IndexBuildError):
                build_index(self.shared, include=include)

    def test_symlink_in_path_is_refused(self):
        (self.shared / "link").symlink_to(self.shared / "logs")
        with self.assertRaises(IndexBuildError):
            build_index(self.shared, include=["link/task-a/run_1.jsonl"])

    def test_prompt_note_names_no_other_files(self):
        data, _ = self.index()
        note = not_indexed_note(data)
        self.assertEqual(note, "The evidence for this case consists of exactly the files below.")
        # Without a selection the existing sentence is unchanged.
        plain = build_index(self.shared / "patches")
        self.assertEqual(not_indexed_note(plain), "Every file in the incident directory was indexed.")


class DirectBaselineTest(EvalBase):
    def test_same_evidence_as_diagnose(self):
        data, index = self.index()
        ev = render_evidence(index)
        self.assertIn(ev, build_direct_messages(index, data)[1]["content"])
        self.assertIn(ev, build_messages(index, data)[1]["content"])

    def test_dry_run_makes_no_request(self):
        out = self.work / "direct"
        code, stdout, _ = self.direct(out, dry_run=True)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["request.json", "run.json"])
        self.assertFalse(self.ledger.exists())
        self.assertNotIn(API_KEY, (out / "request.json").read_text() + (out / "run.json").read_text())

    def test_live_saves_answer_verbatim_and_records_ledger(self):
        out = self.work / "direct"
        answer = "Outcome: test_x failed (output.json line 1).\n"
        code, stdout, _ = self.direct(out, client=fake_ok(answer))
        self.assertEqual(code, 0)
        self.assertEqual((out / "answer.md").read_text(encoding="utf-8"), answer)
        self.assertNotIn("test_x", stdout)  # the answer is not displayed
        entry = json.loads(self.ledger.read_text().splitlines()[0])
        self.assertEqual(entry["command"], "direct")
        meta = json.loads((out / "run.json").read_text())
        self.assertEqual(meta["api_calls"], 1)
        self.assertNotIn(API_KEY, json.dumps(meta))

    def test_cut_off_answer_is_not_saved_as_answer(self):
        out = self.work / "direct"
        client = FakeClient(RawResponse(200, chat_body("partial", finish_reason="length"), 0.1))
        code, _, _ = self.direct(out, client=client)
        self.assertEqual(code, 3)
        self.assertFalse((out / "answer.md").exists())
        self.assertTrue((out / "raw_response.txt").exists())

    def test_budget_shared_with_other_commands(self):
        self.ledger.write_text('{"command": "review"}\n{"model": "x"}\n', encoding="utf-8")
        code, _, stderr = self.direct(self.work / "direct", client=fake_ok("x"), request_budget=2)
        self.assertEqual(code, 2)
        self.assertIn("budget spent", stderr)
        self.assertEqual(len(self.ledger.read_text().splitlines()), 2)


class PreflightTest(EvalBase):
    def dry_request(self, which="direct"):
        out = self.work / which
        runner = run_direct if which == "direct" else run_diagnose
        code = runner(self.index_path, out, dry_run=True, config=self.config(),
                      client_factory=lambda c: None, stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(code, 0)
        return out / "request.json"

    def check(self, request, **kw):
        kw.setdefault("forbid_strings", ["task-b", "OTHER-TASK-B", "GOLD-PATCH"])
        kw.setdefault("forbid_files", [self.notes])
        kw.setdefault("env", {"CS2680_API_KEY": API_KEY})
        return run_preflight(request, self.index_path, **kw)

    def tamper(self, request, fn):
        body = json.loads(request.read_text(encoding="utf-8"))
        body["messages"][1]["content"] = fn(body["messages"][1]["content"])
        bad = request.with_name("tampered.json")
        bad.write_text(json.dumps(body), encoding="utf-8")
        return bad

    def test_clean_requests_pass(self):
        for which in ("direct", "diagnose"):
            with self.subTest(which=which):
                report = self.check(self.dry_request(which))
                self.assertTrue(report["ok"], json.dumps(report["checks"], indent=1))

    def test_forbidden_string_in_instructions_fails(self):
        bad = self.tamper(self.dry_request(), lambda t: t + "\nCompare with task-b.")
        report = self.check(bad)
        self.assertFalse(report["checks"]["forbidden_strings"]["ok"])

    def test_string_inside_case_evidence_is_a_note_not_a_failure(self):
        report = self.check(self.dry_request(), forbid_strings=["run_start"])
        fs = report["checks"]["forbidden_strings"]
        self.assertTrue(fs["ok"])
        self.assertEqual(fs["in_case_evidence"][0]["string"], "run_start")

    def test_notes_line_fails(self):
        bad = self.tamper(self.dry_request(), lambda t: t + "\n" + NOTES)
        report = self.check(bad)
        self.assertFalse(report["checks"]["forbidden_files"]["ok"])
        self.assertNotIn("THE-HUMAN-NOTES-ANSWER", json.dumps(report))

    def test_extra_or_altered_evidence_fails(self):
        req = self.dry_request()
        extra = self.tamper(req, lambda t: t + '\n<<<BEGIN FILE EV-0000000000000000 path="x.log" '
                            "sha256=" + "0" * 64 + " line_count=1>>>\n1|leak")
        self.assertFalse(self.check(extra)["checks"]["evidence_files"]["ok"])
        altered = self.tamper(req, lambda t: t.replace("+new", "+NEW", 1))
        self.assertFalse(self.check(altered)["checks"]["evidence_text"]["ok"])

    def test_api_key_detected_without_printing_it(self):
        bad = self.tamper(self.dry_request(), lambda t: t + API_KEY)
        report = self.check(bad)
        self.assertFalse(report["checks"]["api_key"]["ok"])
        self.assertNotIn(API_KEY, json.dumps(report))


if __name__ == "__main__":
    unittest.main()
