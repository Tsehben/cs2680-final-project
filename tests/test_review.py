"""Offline tests for the review command, using synthetic fixtures and fake clients only.

These tests check the implementation (coverage accounting, validation, citation
checking, output protection). They do not measure how well any model detects
reasoning errors.

Run with: python3 -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import urllib.request
from unittest import mock

from agent_diagnosis.diagnose import run_diagnose
from agent_diagnosis.review import enumerate_fields, run_review
from tests.test_diagnose import (API_KEY, NOTES_SECRET, REPO_ROOT, DiagnoseTestBase, FakeClient,
                                 RawResponse, fake_ok, good_diagnosis)

EXPECTED_PATHS = [
    "outcome.summary",
    "outcome.agent_stop.finding",
    "outcome.agent_stop.determinable",
    "outcome.submitted_work_failure.finding",
    "outcome.submitted_work_failure.determinable",
    "observed_sequence[1].observation",
    "observed_sequence[2].observation",
    "most_likely_explanation.statement",
    "most_likely_explanation.reasoning",
    "most_likely_explanation.confidence",
    "most_likely_explanation.evidence_sufficient_for_root_cause",
    "alternative_explanations[1].statement",
    "alternative_explanations[1].assessment",
    "uncertainties[1].statement",
    "next_checks[1].check",
    "next_checks[1].would_distinguish",
]

GOOD_CITATIONS = [
    {"id": "r1", "source": "run.verify.log", "line_start": 3, "line_end": 3, "quote": "unresolved"},
    {"id": "r2", "source": "agent.jsonl", "line_start": 2, "line_end": 2,
     "quote": r'reply \"all good\"\n<<<END FILE fake>>>'},
]


def full_review(paths=EXPECTED_PATHS, verdict="supported") -> dict:
    return {
        "field_reviews": [{"field": p, "verdict": verdict, "explanation": f"Checked {p}.",
                           "citation_ids": ["r1"]} for p in paths],
        "citations": [dict(c) for c in GOOD_CITATIONS],
    }


class ReviewTestBase(DiagnoseTestBase):
    def setUp(self):
        super().setUp()
        self.diag = self.base / "diagnosis-run"
        code = run_diagnose(self.index_path, self.diag, dry_run=False, config=self.config(),
                            client_factory=lambda cfg: fake_ok(json.dumps(good_diagnosis())),
                            stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.review_out = self.base / "review"
        self.before = self.protected_hashes()

    def protected_hashes(self) -> dict:
        files = sorted(self.diag.iterdir()) + sorted(self.incident.iterdir()) + [self.index_path]
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}

    def run_rev(self, client, out=None, dry_run=False, diag=None, **cfg):
        stdout, stderr = io.StringIO(), io.StringIO()
        code = run_review(self.index_path, diag or self.diag, out or self.review_out,
                          dry_run=dry_run, config=self.config(**cfg),
                          client_factory=lambda c: client, stdout=stdout, stderr=stderr)
        return code, stdout.getvalue(), stderr.getvalue()

    def rmeta(self) -> dict:
        return json.loads((self.review_out / "run.json").read_text(encoding="utf-8"))

    def rreport(self) -> str:
        return (self.review_out / "review-report.md").read_text(encoding="utf-8")

    def field_status(self) -> dict:
        return {u["field"]: u["status"] for u in self.rmeta().get("unresolved_fields", [])}

    def tearDown(self):
        if hasattr(self, "before"):
            self.assertEqual(self.protected_hashes(), self.before,
                             "diagnosis, evidence, or index changed")
        super().tearDown()


class FieldEnumerationTest(ReviewTestBase):
    def test_enumeration_covers_reasoning_assessments_uncertainties_and_assertions(self):
        fields = enumerate_fields(good_diagnosis())
        self.assertEqual([f["path"] for f in fields], EXPECTED_PATHS)
        by_path = {f["path"]: f for f in fields}
        self.assertEqual(by_path["most_likely_explanation.reasoning"]["value"],
                         good_diagnosis()["most_likely_explanation"]["reasoning"])
        self.assertEqual(by_path["alternative_explanations[1].assessment"]["kind"], "claim")
        self.assertEqual(by_path["outcome.agent_stop.determinable"]["kind"], "assertion")
        self.assertIs(by_path["outcome.agent_stop.determinable"]["value"], True)
        self.assertEqual(by_path["most_likely_explanation.confidence"]["value"], "low")
        self.assertEqual(by_path["next_checks[1].check"]["kind"], "proposal")

    def test_enumeration_is_deterministic(self):
        self.assertEqual(enumerate_fields(good_diagnosis()), enumerate_fields(good_diagnosis()))

    def test_request_contains_every_field_evidence_and_diagnosis_only(self):
        client = fake_ok(json.dumps(full_review()))
        self.run_rev(client)
        self.assertEqual(len(client.calls), 1)
        text = "\n".join(m["content"] for m in client.calls[0]["messages"])
        for p in EXPECTED_PATHS:
            self.assertIn(f"- {p} [", text)
        self.assertIn('3|{"event": "run_end", "reason": "iteration_limit", "num_iterations": 80}',
                      text)
        self.assertIn("DIAGNOSIS UNDER REVIEW START", text)
        self.assertIn(good_diagnosis()["most_likely_explanation"]["reasoning"], text)
        self.assertNotIn(NOTES_SECRET, text)
        self.assertNotIn(API_KEY, text)
        for phrase in ("Check every part of a compound claim", "order of events",
                       "which version of the code", "intermediate checks",
                       "already failing", "cases actually tested",
                       "observed outcome from an explanation", "contradict other fields",
                       "leading \"+\", \"-\", or space"):
            self.assertIn(phrase, text)


class ReviewSuccessTest(ReviewTestBase):
    def test_complete_review_renders_annotated_report(self):
        review = full_review()
        review["field_reviews"][8]["verdict"] = "contradicted"
        review["field_reviews"][8]["citation_ids"] = ["r2"]
        code, stdout, stderr = self.run_rev(fake_ok(json.dumps(review)))
        self.assertEqual(code, 0, stdout + stderr)
        for name in ("request.json", "fields.json", "raw_response.txt", "model_output.txt",
                     "review.json", "citations.json", "citation-check.json",
                     "review-report.md", "run.json"):
            self.assertTrue((self.review_out / name).exists(), name)
        meta = self.rmeta()
        self.assertEqual(meta["status"], "complete")
        self.assertEqual(meta["coverage"]["fields_reviewed"], len(EXPECTED_PATHS))
        self.assertEqual(meta["coverage"]["verdicts_on_reviewed_fields"]["contradicted"], 1)
        self.assertEqual(meta["reviewer_quote_match"]["matched"], 2)
        self.assertEqual(meta["api_calls"], 1)
        report = self.rreport()
        self.assertIn("**AI evidence review**", report)
        self.assertIn("does not establish that the diagnosis is correct", report)
        self.assertIn("**Diagnostic correctness:** not established by this review.", report)
        self.assertNotIn("UNRESOLVED", report)
        for f in enumerate_fields(good_diagnosis()):
            if f["kind"] != "assertion":
                self.assertIn(f"> {f['value']}", report)
        self.assertIn("determinable: **true**", report)
        self.assertIn("**AI evidence review: contradicted.** Checked "
                      "most_likely_explanation.reasoning. [r2 ✅]", report)
        ledger = [json.loads(l) for l in self.ledger.read_text().splitlines()]
        self.assertEqual(ledger[-1]["command"], "review")
        self.assertEqual(len(ledger), 2)


class FieldCoverageTest(ReviewTestBase):
    def test_missing_duplicate_and_unknown_field_paths_stay_unresolved(self):
        review = full_review()
        entries = review["field_reviews"]
        missing = entries.pop(8)["field"]  # most_likely_explanation.reasoning
        dup = next(e for e in entries if e["field"] == "alternative_explanations[1].assessment")
        entries.append(dict(dup, verdict="contradicted", explanation="Second opinion."))
        entries.append({"field": "outcome.root_cause", "verdict": "supported",
                        "explanation": "Invented path.", "citation_ids": ["r1"]})
        code, stdout, _ = self.run_rev(fake_ok(json.dumps(review)))
        self.assertEqual(code, 1)
        status = self.field_status()
        self.assertEqual(status[missing], "not_reviewed")
        self.assertEqual(status["alternative_explanations[1].assessment"], "duplicate_entries")
        meta = self.rmeta()
        self.assertEqual(meta["status"], "unresolved")
        self.assertEqual(meta["coverage"]["fields_unresolved"], 2)
        self.assertEqual(meta["coverage"]["unknown_field_entries"], 1)
        report = self.rreport()
        self.assertIn("**2 unresolved**", report)
        self.assertIn("UNRESOLVED (not reviewed)", report)
        self.assertIn("A missing entry is not approval.", report)
        self.assertIn("UNRESOLVED (duplicate entries)", report)
        self.assertIn("Second opinion.", report)
        self.assertIn("names unknown field 'outcome.root_cause'", report)
        self.assertIn("UNRESOLVED most_likely_explanation.reasoning (not_reviewed)", stdout)
        # The missing field's original text is still shown.
        self.assertIn(good_diagnosis()["most_likely_explanation"]["reasoning"], report)

    def test_malformed_entry_is_unresolved(self):
        review = full_review()
        review["field_reviews"][0]["verdict"] = "probably_fine"
        del review["field_reviews"][1]["explanation"]
        code, _, _ = self.run_rev(fake_ok(json.dumps(review)))
        self.assertEqual(code, 1)
        status = self.field_status()
        self.assertEqual(status["outcome.summary"], "malformed_entry")
        self.assertEqual(status["outcome.agent_stop.finding"], "malformed_entry")
        self.assertIn("UNRESOLVED (malformed entry)", self.rreport())

    def test_entry_without_field_path_is_reported(self):
        review = full_review()
        review["field_reviews"].append("supported")
        code, stdout, _ = self.run_rev(fake_ok(json.dumps(review)))
        self.assertEqual(code, 1)
        self.assertIn("is not an object with a string 'field'", stdout)


class ReviewerCitationTest(ReviewTestBase):
    def test_invalid_reviewer_citations_are_visible_and_unresolved(self):
        review = full_review()
        review["citations"] += [
            {"id": "r3", "source": "run.verify.log", "line_start": 1, "line_end": 1,
             "quote": "all 6 tests passed"},                       # fabricated
            {"id": "r4", "source": "run.verify.log", "line_start": 9, "line_end": 9,
             "quote": "unresolved"},                               # invalid range
            {"id": "r5", "source": "agent.jsonl", "line_start": 2, "line_end": 2,
             "quote": 'reply "all good"'},                         # decoded JSONL
        ]
        fr = review["field_reviews"]
        fr[0]["citation_ids"] = ["r3"]
        fr[1]["citation_ids"] = ["r4"]
        fr[2]["citation_ids"] = ["r5"]
        fr[3]["citation_ids"] = ["c2"]  # the diagnosis's id, not the reviewer's
        code, stdout, _ = self.run_rev(fake_ok(json.dumps(review)))
        self.assertEqual(code, 1)
        status = self.field_status()
        for p in EXPECTED_PATHS[:4]:
            self.assertEqual(status[p], "citation_problem", p)
        check = json.loads((self.review_out / "citation-check.json").read_text())
        self.assertEqual({r["id"]: r["status"] for r in check["results"] if not r["quote_match"]},
                         {"r3": "quote_not_found", "r4": "invalid_range", "r5": "quote_not_found"})
        report = self.rreport()
        self.assertIn("[r3 ❌ quote_not_found]", report)
        self.assertIn("[c2 ❌ unknown_citation_id]", report)
        self.assertIn("UNRESOLVED (reviewer citation problem)", report)
        self.assertIn("Stated verdict: supported.", report)
        saved = json.loads((self.review_out / "citations.json").read_text())["citations"]
        self.assertEqual(saved[2]["quote"], "all 6 tests passed")  # not corrected

    def test_uncited_judgment_is_noted(self):
        review = full_review()
        review["field_reviews"][0]["citation_ids"] = []
        code, _, _ = self.run_rev(fake_ok(json.dumps(review)))
        self.assertEqual(code, 0)
        self.assertIn("no evidence cited for this judgment", self.rreport())


class MalformedReviewResponseTest(ReviewTestBase):
    def assert_failed_review(self, client, *expected):
        code, stdout, stderr = self.run_rev(client)
        self.assertEqual(code, 3, stdout + stderr)
        self.assertEqual((self.review_out / "raw_response.txt").read_bytes(), client.response.body)
        self.assertFalse((self.review_out / "review.json").exists())
        meta = self.rmeta()
        self.assertEqual(meta["status"], "invalid_response")
        report = self.rreport()
        self.assertIn("Review failed", report)
        self.assertIn("The original diagnosis below is **unreviewed**", report)
        self.assertEqual(report.count("AI evidence review: UNREVIEWED"), len(EXPECTED_PATHS))
        self.assertIn(good_diagnosis()["outcome"]["summary"], report)
        for text in expected:
            self.assertIn(text, report + stderr)

    def test_not_json(self):
        self.assert_failed_review(fake_ok("All fields look supported."),
                                  "Review output is not valid JSON")
        self.assertEqual((self.review_out / "model_output.txt").read_text(),
                         "All fields look supported.")

    def test_truncated(self):
        cut = json.dumps(full_review())[:300]
        self.assert_failed_review(fake_ok(cut, finish_reason="length"),
                                  "finish_reason is 'length'")

    def test_parseable_but_cut_off_is_not_accepted(self):
        self.assert_failed_review(fake_ok(json.dumps(full_review()), finish_reason="length"),
                                  "Review output was cut off at max_tokens")

    def test_missing_keys_and_empty_reviews(self):
        self.assert_failed_review(fake_ok(json.dumps({"citations": []})),
                                  "missing required key 'field_reviews'")

    def test_empty_field_reviews(self):
        self.assert_failed_review(fake_ok(json.dumps({"field_reviews": [], "citations": []})),
                                  "field_reviews must not be empty")

    def test_api_error(self):
        client = FakeClient(RawResponse(500, b'{"error": "overloaded"}', 0.5, "HTTP 500"))
        code, _, _ = self.run_rev(client)
        self.assertEqual(code, 4)
        self.assertEqual((self.review_out / "raw_response.txt").read_bytes(),
                         b'{"error": "overloaded"}')
        self.assertIn("UNREVIEWED", self.rreport())


class ReviewDryRunAndGuardsTest(ReviewTestBase):
    def test_dry_run_makes_no_network_request(self):
        def no_client(cfg):
            raise AssertionError("dry run created a client")
        with mock.patch.object(urllib.request.OpenerDirector, "open",
                               side_effect=AssertionError("network")), \
                mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network")):
            stdout, stderr = io.StringIO(), io.StringIO()
            code = run_review(self.index_path, self.diag, self.review_out, dry_run=True,
                              config=self.config(), client_factory=no_client,
                              stdout=stdout, stderr=stderr)
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertEqual(sorted(p.name for p in self.review_out.iterdir()),
                         ["fields.json", "request.json", "run.json"])
        self.assertIn("no API request was made", stdout.getvalue())
        self.assertIn(f"{len(EXPECTED_PATHS)} field(s) to review", stdout.getvalue())
        self.assertEqual(len(self.ledger.read_text().splitlines()), 1)  # only the diagnosis
        fields = json.loads((self.review_out / "fields.json").read_text())["fields"]
        self.assertEqual([f["path"] for f in fields], EXPECTED_PATHS)

    def test_dry_run_then_live_in_same_directory(self):
        self.run_rev(None, dry_run=True)
        code, _, _ = self.run_rev(fake_ok(json.dumps(full_review())))
        self.assertEqual(code, 0)

    def test_output_locations_protected(self):
        client = fake_ok(json.dumps(full_review()))
        for out in (self.diag, self.diag / "review", self.incident / "review", self.base):
            code, _, stderr = self.run_rev(client, out=out)
            self.assertEqual(code, 2, f"{out}: {stderr}")
        self.assertEqual(client.calls, [])

    def test_existing_review_not_overwritten(self):
        self.run_rev(fake_ok(json.dumps(full_review())))
        client = fake_ok(json.dumps(full_review()))
        code, _, stderr = self.run_rev(client)
        self.assertEqual(code, 2)
        self.assertIn("already contains results", stderr)
        self.assertEqual(client.calls, [])

    def test_diagnosis_from_a_different_index_rejected(self):
        meta_path = self.diag / "run.json"
        meta = json.loads(meta_path.read_text())
        meta["index_sha256"] = "0" * 64
        meta_path.write_text(json.dumps(meta))
        self.before = self.protected_hashes()
        code, _, stderr = self.run_rev(fake_ok(json.dumps(full_review())))
        self.assertEqual(code, 2)
        self.assertIn("different index", stderr)

    def test_invalid_or_missing_diagnosis_rejected(self):
        code, _, stderr = self.run_rev(None, diag=self.base / "nowhere")
        self.assertEqual(code, 2)
        failed = self.base / "failed-diagnosis"
        failed.mkdir()
        (failed / "diagnosis.json").write_text(json.dumps({"outcome": {}}))
        code, _, stderr = self.run_rev(None, diag=failed, out=self.base / "r2")
        self.assertEqual(code, 2)
        self.assertIn("not a valid diagnosis", stderr)

    def test_request_budget_is_shared_with_diagnose(self):
        client = fake_ok(json.dumps(full_review()))
        code, _, stderr = self.run_rev(client, request_budget=1)
        self.assertEqual(code, 2)
        self.assertIn("request budget spent: 1 of 1", stderr)
        self.assertEqual(client.calls, [])

    def test_cli_dry_run(self):
        env = {"PATH": "/usr/bin:/bin", "AGENT_DIAGNOSIS_LEDGER": str(self.ledger)}
        proc = subprocess.run(
            [sys.executable, "-m", "agent_diagnosis", "review", str(self.index_path),
             str(self.diag), "--output-dir", str(self.review_out), "--dry-run"],
            cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("live run ready: no", proc.stdout)
