"""The README demo: offline, synthetic, one match and one rejection, writes nothing."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agent_diagnosis.demo import DEFAULT_DIR, run_demo


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class DemoTest(unittest.TestCase):
    def test_demo_shows_match_and_rejection_and_writes_nothing(self):
        before = _snapshot(DEFAULT_DIR)
        out, err = io.StringIO(), io.StringIO()
        code = run_demo(DEFAULT_DIR, stdout=out, stderr=err)
        text = out.getvalue()
        self.assertEqual(code, 0, text + err.getvalue())
        self.assertIn("SYNTHETIC", text)
        self.assertRegex(text, r"c1  MATCH ")
        self.assertRegex(text, r"c2  REJECTED .*\n.*\n.*\n    quote_not_found")
        self.assertIn("2/3 matched, 1 rejected", text)
        self.assertEqual(_snapshot(DEFAULT_DIR), before)

    def test_every_demo_file_is_labeled_synthetic(self):
        for p in (DEFAULT_DIR / "incident").iterdir():
            self.assertTrue(p.name.startswith("SYNTHETIC-"), p.name)
            self.assertIn("SYNTHETIC DEMO DATA", p.read_text(encoding="utf-8").splitlines()[0])
        self.assertIn("SYNTHETIC", json.loads((DEFAULT_DIR / "citations.json").read_text())["note"])

    def test_unexpected_result_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "demo"
            shutil.copytree(DEFAULT_DIR, d)
            data = json.loads((d / "citations.json").read_text())
            data["citations"][1]["expect"] = "match"
            (d / "citations.json").write_text(json.dumps(data))
            out = io.StringIO()
            self.assertEqual(run_demo(d, stdout=out, stderr=io.StringIO()), 1)
            self.assertIn("UNEXPECTED", out.getvalue())


if __name__ == "__main__":
    unittest.main()
