"""Build a line-numbered, hash-pinned index of an incident's evidence files.

Evidence is treated strictly as data: files are read as bytes, hashed, and
decoded as UTF-8 without any interpretation of their contents (JSONL records
are not parsed). Lines are split only on "\\n", so each JSONL record stays on
its original physical line even if it contains characters such as U+2028
that ``str.splitlines`` would treat as line breaks. A "\\r" before "\\n" is
kept in the line text, so the original text can be rebuilt exactly with::

    "\\n".join(line["text"] for line in entry["lines"])
    + ("\\n" if entry["ends_with_newline"] else "")
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

SCHEMA_VERSION = 1
SUPPORTED_SUFFIXES = (".jsonl", ".json", ".log", ".diff", ".txt", ".md")
ENCODING = "utf-8"


class IndexBuildError(Exception):
    """Raised for problems that prevent building an index at all."""


def split_lines(text: str) -> tuple[list[str], bool]:
    """Split on "\\n" only. Returns (lines, ends_with_newline).

    An empty string has zero lines. "a\\n" has one line, "a". "a\\n\\n" has
    two lines, "a" and "".
    """
    if text == "":
        return [], False
    parts = text.split("\n")
    ends_with_newline = parts[-1] == ""
    if ends_with_newline:
        parts.pop()
    return parts, ends_with_newline


def join_lines(lines: list[str], ends_with_newline: bool) -> str:
    """Inverse of split_lines."""
    return "\n".join(lines) + ("\n" if ends_with_newline else "")


def _read_no_follow(path: Path) -> bytes:
    """Read a file's bytes, refusing to follow a symlink at the final component."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"not a regular file: {path}")
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _walk(root: Path):
    """Yield (relative_posix_path, absolute_path, kind) for every entry under root.

    kind is "file", "symlink", or "other". Symlinked directories are reported
    and never descended into.
    """
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirpath = Path(dirpath)
        kept_dirs = []
        for name in sorted(dirnames):
            full = dirpath / name
            if full.is_symlink():
                yield full.relative_to(root).as_posix(), full, "symlink"
            else:
                kept_dirs.append(name)
        dirnames[:] = kept_dirs
        for name in sorted(filenames):
            full = dirpath / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                yield rel, full, "symlink"
            elif full.is_file():
                yield rel, full, "file"
            else:
                yield rel, full, "other"


def index_file(root: Path, rel: str, full: Path) -> tuple[dict | None, dict | None]:
    """Index one file. Returns (file_entry, error_entry); one of them is None."""
    try:
        data = _read_no_follow(full)
    except OSError as exc:
        return None, {
            "path": rel,
            "error": "unreadable",
            "detail": f"{type(exc).__name__}: {exc.strerror or exc}",
        }

    sha256 = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode(ENCODING)  # strict: no replacement characters
    except UnicodeDecodeError as exc:
        line_no = data.count(b"\n", 0, exc.start) + 1
        return None, {
            "path": rel,
            "error": "decode_error",
            "detail": (
                f"not valid {ENCODING}: {exc.reason} at byte offset {exc.start} "
                f"(line {line_no})"
            ),
            "sha256": sha256,
            "size_bytes": len(data),
        }

    lines, ends_with_newline = split_lines(text)
    return {
        "path": rel,
        "sha256": sha256,
        "size_bytes": len(data),
        "encoding": ENCODING,
        "line_count": len(lines),
        "ends_with_newline": ends_with_newline,
        "lines": [{"n": i, "text": line} for i, line in enumerate(lines, start=1)],
    }, None


def _selected(root: Path, include: list[str]):
    """Yield (rel, full, kind) for explicitly named files only, in the given order.

    Each name must be a relative path to an existing regular file under root.
    Nothing else under root is visited, so unselected files are never read or
    listed. Problems raise IndexBuildError instead of being skipped, because a
    named file that cannot be used means the selection is wrong.
    """
    seen = set()
    for raw in include:
        rel_path = Path(raw)
        if rel_path.is_absolute() or ".." in rel_path.parts or not raw.strip():
            raise IndexBuildError(f"--include path must be relative and inside the root: {raw}")
        rel = rel_path.as_posix()
        if rel in seen:
            raise IndexBuildError(f"--include path given twice: {rel}")
        seen.add(rel)
        full = root / rel_path
        # Refuse a symlink anywhere along the path, not just at the final component.
        cur = root
        for part in rel_path.parts:
            cur = cur / part
            if cur.is_symlink():
                raise IndexBuildError(f"--include path goes through a symbolic link: {rel}")
        if not full.is_file():
            raise IndexBuildError(f"--include path is not an existing regular file: {rel}")
        yield rel, full, "file"


def build_index(incident_dir: str | os.PathLike, include: list[str] | None = None) -> dict:
    """Index every supported, regular, non-symlinked file under incident_dir.

    With ``include``, index only those relative paths (a case drawn from a
    shared directory). Unselected files are neither read nor listed.
    """
    root = Path(incident_dir)
    if root.is_symlink():
        raise IndexBuildError(f"incident directory is a symbolic link: {root}")
    if not root.is_dir():
        raise IndexBuildError(f"incident directory not found: {root}")
    root_real = root.resolve()

    files, skipped, errors = [], [], []
    entries = _walk(root) if include is None else _selected(root, include)
    for rel, full, kind in entries:
        if kind == "symlink":
            skipped.append({"path": rel, "reason": "symbolic link"})
            continue
        if kind == "other":
            skipped.append({"path": rel, "reason": "not a regular file"})
            continue
        if full.suffix.lower() not in SUPPORTED_SUFFIXES:
            if include is not None:
                raise IndexBuildError(f"--include path has an unsupported file type: {rel}")
            skipped.append({"path": rel, "reason": "unsupported file type"})
            continue
        # Defense in depth: never read anything that resolves outside root.
        if not full.resolve().is_relative_to(root_real):
            skipped.append({"path": rel, "reason": "resolves outside incident directory"})
            continue
        entry, error = index_file(root, rel, full)
        if entry is not None:
            files.append(entry)
        else:
            errors.append(error)

    index = {
        "schema_version": SCHEMA_VERSION,
        "incident_dir": str(incident_dir),
        "line_splitting": "split on LF only; CR kept in text; 1-based line numbers",
        "totals": {
            "files_indexed": len(files),
            "lines_indexed": sum(f["line_count"] for f in files),
            "bytes_indexed": sum(f["size_bytes"] for f in files),
            "files_skipped": len(skipped),
            "files_with_errors": len(errors),
        },
        "files": files,
        "skipped": skipped,
        "errors": errors,
    }
    if include is not None:
        index["selection"] = {
            "mode": "include",
            "paths": [Path(p).as_posix() for p in include],
            "note": "only these files under incident_dir were read; other files there were "
                    "not read or listed",
        }
    return index


def resolved_output_path(output: str | os.PathLike) -> Path:
    """Absolute path of output with its parent resolved (the file need not exist)."""
    out = Path(output)
    return out.parent.resolve() / out.name


def write_index(index: dict, output: str | os.PathLike, incident_dir: str | os.PathLike) -> Path:
    """Atomically write the index as JSON. Refuses to write inside incident_dir."""
    if resolved_output_path(output).is_relative_to(Path(incident_dir).resolve()):
        raise IndexBuildError(
            f"refusing to write the index inside the incident directory: {output}"
        )
    return write_json_atomic(index, output)


def write_json_atomic(obj: dict, output: str | os.PathLike) -> Path:
    """Write obj as UTF-8 JSON via a temp file and rename, so readers never see a partial file."""
    out = Path(output)
    out_parent = out.parent.resolve()
    out_parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{out.name}.", suffix=".tmp", dir=out_parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, out)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return out
