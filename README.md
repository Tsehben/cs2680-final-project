# Evidence-Grounded Diagnosis of Coding-Agent Failures

A CS2680 final project that uses logs, traces, and configuration files to explain why a coding-agent run failed. Each report cites its evidence and identifies what remains uncertain.

## Usage

Requires Python 3.9+ (standard library only). Run from the repository root.

### Index an incident's evidence

```sh
python3 -m agent_diagnosis index data/raw/manual-001 --output data/raw/manual-001-index.json
```

- Reads `.jsonl`, `.json`, `.log`, `.diff`, `.txt`, and `.md` files anywhere under the incident directory. Symbolic links and other file types are skipped and listed under `skipped`.
- For each file, the index records the relative `path`, `sha256` of the original bytes, `size_bytes`, and `lines` as `{"n": <1-based line number>, "text": ...}`.
- Lines are split on `\n` only, so each JSONL record stays on its original physical line. Whitespace and any `\r` are kept in `text`. To rebuild a file exactly, join the `text` values with `\n` and add a final `\n` if `ends_with_newline` is true. An empty file has `line_count: 0`.
- Files that cannot be read or are not valid UTF-8 are listed under `errors`, with the byte offset and line of any decoding error. The CLI exits with `0` when every file was indexed, `1` when some files failed (the index is still written), and `2` for a missing directory or an output path inside the incident directory.
- The evidence files are never modified. The index must be written outside the incident directory. `data/raw/` is git-ignored.

### Check citations (quote match)

```sh
python3 -m agent_diagnosis verify data/raw/manual-001-index.json data/raw/manual-001-citations.json --output data/raw/manual-001-citation-check.json
```

The citations file is a JSON object with a `"citations"` list. Extra keys, such as a claim, are allowed and ignored.

```json
{"citations": [
  {"id": "c1", "source": "run.verify.log", "line_start": 3, "line_end": 4, "quote": "exact text"}
]}
```

**Quote match** checks the quote and its location against the indexed evidence. A citation matches when:

- its `source` is the exact relative filename recorded in the index,
- `1 <= line_start <= line_end <=` the file's line count, and
- its `quote` is a nonempty, exact substring of the cited lines.

Quote match does **not** check whether the quotation supports the claim it is attached to. That needs a separate assessment.

Matching convention (diagnosis generation must use the same one):

- **Cited text.** The cited text is lines `line_start`..`line_end`, each followed by its original `\n`. The last line of the file has a `\n` only if `ends_with_newline` is true. A quote may span lines and may include those newlines.
- **Exactness.** Matching is exact: case- and whitespace-sensitive, with no trimming or Unicode normalization. A `\r` from Windows (CRLF) line endings is part of the line text.
- **JSONL and JSON sources.** Quote the original serialized text of the physical line exactly as stored in the index, with escapes such as `\"` and `\n` written as they appear in the file. Do not quote decoded field values or a re-serialized record.

Each result in the report gives the citation's `id`, `quote_match` (true/false), `status`, `reason`, and the cited source's `source_sha256` from the index (when the source is indexed). The possible statuses are:

- `match`
- `quote_not_at_location` (the report lists where the quote actually occurs)
- `quote_not_found`
- `source_not_found`
- `source_not_indexed` (the indexer skipped the file or could not read it)
- `invalid_range`
- `invalid_citation` (missing or ill-typed fields, or an empty quote)
- `duplicate_id` (every citation that shares the ID fails)

The checker refuses to use an index whose lines no longer reproduce the recorded SHA-256.

Exit codes:

| Code | Meaning |
|---|---|
| `0` | Every citation matched. |
| `1` | At least one citation failed. |
| `2` | Unusable input: unreadable or invalid JSON, a missing `citations` list, a corrupt index, or an output path that would overwrite an input or write into the incident directory. |
| `3` | The list is empty. The CLI prints `no citations`. |

### Run the tests

```sh
python3 -m unittest discover -s tests -t . -v
```
