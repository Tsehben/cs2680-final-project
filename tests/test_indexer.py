"""Synthetic checks for line numbering and exact text preservation.

Run with: python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_diagnosis.indexer import (
    IndexBuildError,
    build_index,
    join_lines,
    split_lines,
    write_index,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

# Bytes chosen to stress whitespace, line endings, and JSONL physical lines.
SAMPLES: dict[str, bytes] = {
    "empty.diff": b"",
    "agent.jsonl": (
        b'{"step": 1, "msg": "hello"}\n'
        b'{"step": 2, "msg": "line\\nbreak escaped, sep:\xe2\x80\xa8 nel:\xc2\x85"}\n'
        b'{"step": 3, "msg": "  padded  "}\n'
    ),
    "trailing_ws.log": b"  leading\ttab\ntrailing   \n\n\nform\x0cfeed\x1cgs\nlast line no newline   ",
    "crlf.txt": b"one\r\ntwo\r\n\r\nthree",
    "only_newline.md": b"\n",
    "unicode.json": '{"name": "café", "emoji": "\U0001F600"}\n'.encode("utf-8"),
    "bom.txt": b"\xef\xbb\xbfwith bom\n",
    "patch.diff": b"--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-old \n+new\t\n",
}

EXPECTED_LINES = {
    "empty.diff": [],
    "agent.jsonl": [
        '{"step": 1, "msg": "hello"}',
        '{"step": 2, "msg": "line\\nbreak escaped, sep:  nel:\x85"}',
        '{"step": 3, "msg": "  padded  "}',
    ],
    "trailing_ws.log": ["  leading\ttab", "trailing   ", "", "", "form\x0cfeed\x1cgs", "last line no newline   "],
    "crlf.txt": ["one\r", "two\r", "\r", "three"],
    "only_newline.md": [""],
    "unicode.json": ['{"name": "café", "emoji": "\U0001F600"}'],
    "bom.txt": ["﻿with bom"],
    "patch.diff": ["--- a/x.py", "+++ b/x.py", "@@ -1 +1 @@", "-old ", "+new\t"],
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SplitJoinTest(unittest.TestCase):
    def test_round_trip(self):
        for text in ["", "\n", "\n\n", "a", "a\n", "a\n\n", "a\r\nb", " \t \n \t "]:
            with self.subTest(text=text):
                self.assertEqual(join_lines(*split_lines(text)), text)

    def test_empty_has_no_lines(self):
        self.assertEqual(split_lines(""), ([], False))


class BuildIndexTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.incident = self.base / "incident"
        self.incident.mkdir()
        for name, data in SAMPLES.items():
            (self.incident / name).write_bytes(data)

    def tearDown(self):
        os.chmod(self.incident, 0o755)
        for p in self.incident.rglob("*"):
            if not p.is_symlink():
                os.chmod(p, 0o755 if p.is_dir() else 0o644)
        self._tmp.cleanup()

    def _by_path(self, index):
        return {f["path"]: f for f in index["files"]}

    def test_lines_numbering_and_exact_preservation(self):
        index = build_index(self.incident)
        files = self._by_path(index)
        self.assertEqual(sorted(files), sorted(SAMPLES))
        for name, data in SAMPLES.items():
            with self.subTest(file=name):
                entry = files[name]
                self.assertEqual(entry["sha256"], _sha(data))
                self.assertEqual(entry["size_bytes"], len(data))
                texts = [line["text"] for line in entry["lines"]]
                self.assertEqual(texts, EXPECTED_LINES[name])
                self.assertEqual(
                    [line["n"] for line in entry["lines"]],
                    list(range(1, len(texts) + 1)),
                )
                self.assertEqual(entry["line_count"], len(texts))
                rebuilt = join_lines(texts, entry["ends_with_newline"]).encode("utf-8")
                self.assertEqual(rebuilt, data)

    def test_empty_file(self):
        entry = self._by_path(build_index(self.incident))["empty.diff"]
        self.assertEqual(entry["size_bytes"], 0)
        self.assertEqual(entry["line_count"], 0)
        self.assertEqual(entry["lines"], [])
        self.assertFalse(entry["ends_with_newline"])
        self.assertEqual(entry["sha256"], _sha(b""))

    def test_jsonl_record_stays_on_its_physical_line(self):
        entry = self._by_path(build_index(self.incident))["agent.jsonl"]
        self.assertEqual(entry["line_count"], 3)
        for line in entry["lines"]:
            self.assertEqual(json.loads(line["text"])["step"], line["n"])

    def test_json_output_round_trips_exactly(self):
        out = self.base / "out" / "index.json"
        write_index(build_index(self.incident), out, self.incident)
        loaded = json.loads(out.read_text(encoding="utf-8"))
        for entry in loaded["files"]:
            with self.subTest(file=entry["path"]):
                texts = [line["text"] for line in entry["lines"]]
                rebuilt = join_lines(texts, entry["ends_with_newline"]).encode("utf-8")
                self.assertEqual(_sha(rebuilt), entry["sha256"])

    def test_decode_error_reported(self):
        (self.incident / "bad.log").write_bytes(b"ok\n\xff\xfe broken\n")
        index = build_index(self.incident)
        self.assertNotIn("bad.log", self._by_path(index))
        (err,) = [e for e in index["errors"] if e["path"] == "bad.log"]
        self.assertEqual(err["error"], "decode_error")
        self.assertIn("byte offset 3", err["detail"])
        self.assertIn("line 2", err["detail"])

    @unittest.skipIf(os.geteuid() == 0, "root can read chmod 000 files")
    def test_unreadable_file_reported(self):
        locked = self.incident / "locked.txt"
        locked.write_bytes(b"secret\n")
        os.chmod(locked, 0)
        index = build_index(self.incident)
        (err,) = [e for e in index["errors"] if e["path"] == "locked.txt"]
        self.assertEqual(err["error"], "unreadable")
        self.assertIn("PermissionError", err["detail"])

    def test_symlinks_skipped_and_outside_files_not_read(self):
        outside = self.base / "outside.txt"
        outside.write_bytes(b"outside data\n")
        outside_dir = self.base / "outside_dir"
        outside_dir.mkdir()
        (outside_dir / "leak.log").write_bytes(b"leak\n")
        (self.incident / "link.txt").symlink_to(outside)
        (self.incident / "inner_link.log").symlink_to(self.incident / "crlf.txt")
        (self.incident / "linkdir").symlink_to(outside_dir, target_is_directory=True)
        index = build_index(self.incident)
        paths = set(self._by_path(index))
        self.assertNotIn("link.txt", paths)
        self.assertNotIn("inner_link.log", paths)
        self.assertFalse(any(p.startswith("linkdir") for p in paths))
        skipped = {s["path"]: s["reason"] for s in index["skipped"]}
        for name in ("link.txt", "inner_link.log", "linkdir"):
            self.assertEqual(skipped[name], "symbolic link")

    def test_subdirectories_and_unsupported_types(self):
        sub = self.incident / "nested"
        sub.mkdir()
        (sub / "inner.txt").write_bytes(b"x\n")
        (self.incident / "image.png").write_bytes(b"\x89PNG")
        index = build_index(self.incident)
        self.assertIn("nested/inner.txt", self._by_path(index))
        skipped = {s["path"]: s["reason"] for s in index["skipped"]}
        self.assertEqual(skipped["image.png"], "unsupported file type")

    def test_refuses_output_inside_incident(self):
        with self.assertRaises(IndexBuildError):
            write_index(build_index(self.incident), self.incident / "index.json", self.incident)

    def test_missing_directory(self):
        with self.assertRaises(IndexBuildError):
            build_index(self.base / "nope")

    def test_evidence_untouched(self):
        before = {p.name: _sha(p.read_bytes()) for p in self.incident.iterdir()}
        write_index(build_index(self.incident), self.base / "i.json", self.incident)
        after = {p.name: _sha(p.read_bytes()) for p in self.incident.iterdir()}
        self.assertEqual(before, after)

    def test_cli(self):
        out = self.base / "cli-index.json"
        proc = subprocess.run(
            [sys.executable, "-m", "agent_diagnosis", "index", str(self.incident), "--output", str(out)],
            cwd=REPO_ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        loaded = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(loaded["totals"]["files_indexed"], len(SAMPLES))
        self.assertEqual(
            loaded["totals"]["lines_indexed"], sum(len(v) for v in EXPECTED_LINES.values())
        )

    def test_cli_exit_code_on_file_errors(self):
        (self.incident / "bad.log").write_bytes(b"\xff")
        proc = subprocess.run(
            [sys.executable, "-m", "agent_diagnosis", "index", str(self.incident),
             "--output", str(self.base / "x.json")],
            cwd=REPO_ROOT, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("bad.log: decode_error", proc.stderr)
        self.assertTrue((self.base / "x.json").exists())


if __name__ == "__main__":
    unittest.main()
