# Evidence-Grounded Diagnosis of Coding-Agent Failures

A CS2680 final project that uses logs, traces, and configuration files to explain why a coding-agent run failed. Each report cites its evidence and identifies what remains uncertain.

## Quick demo (offline, synthetic data)

```sh
python3 -m agent_diagnosis demo
```

This runs the citation checker on a small **synthetic** incident in [examples/synthetic-demo/](examples/synthetic-demo/). Every file there is invented and labeled `SYNTHETIC`. The command makes no API request, needs no key, and writes no files. It prints three citations:

- `c1` quotes the evaluation log exactly: **MATCH**.
- `c2` makes the same claim but abbreviates the quoted lines with `...`: **REJECTED** (`quote_not_found`).
- `c3` quotes the log exactly but attaches a claim the line contradicts: **MATCH**. Quote match checks the words, not the reasoning.

Exit code `0` means all three results came out as listed.

Results from the two-case pilot are in [docs/PILOT_RESULTS.md](docs/PILOT_RESULTS.md).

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

**Selecting one case from a shared directory.** Pass `--include <relative path>` once per file to index only those files, read in place:

```sh
python3 -m agent_diagnosis index ../assignments/assignment2/mytest/results/agent_runs \
  --include tkem__cachetools-159__final__r1.jsonl --include tkem__cachetools-159__final__r1.diff \
  --include tkem__cachetools-159__final__r1.verify.log --output data/raw/eval/tkem-cachetools-159/index.json
```

- Other files in the directory are neither read nor listed, so the prompt never names them.
- The index records the selection under `selection`, and the prompt says the evidence consists of exactly these files.
- A named file that is missing, outside the root, reached through a symbolic link, of an unsupported type, or named twice is an error, not a skip.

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

### Generate a diagnosis

```sh
# Prepare and measure the prompt. No network request is made.
python3 -m agent_diagnosis diagnose data/raw/manual-001-index.json \
  --output-dir data/raw/manual-001-diagnosis --dry-run

# Live run: exactly one model request.
python3 -m agent_diagnosis diagnose data/raw/manual-001-index.json \
  --output-dir data/raw/manual-001-diagnosis
```

The command does the following:

1. Validates the index with the verifier's code.
2. Builds a prompt containing every indexed line as `<line number>|<original text>` under its source filename. Nothing is truncated. Only the index is read, so notes or reference diagnoses next to it are never included.
3. Makes **one** request, with no automatic retries.
4. Parses and validates the structured diagnosis.
5. Quote-matches its citations with the existing verifier.
6. Renders `report.md`.

#### Setup and environment variables

The course API is OpenAI-compatible: `POST {base_url}/chat/completions` with `Authorization: Bearer <key>`, as in the assignments' `OpenAI(base_url=..., api_key=...)` clients. The client uses only the standard library and does not follow redirects. Structured-output API features are not used, because neither course endpoint documents support for them. The prompt asks for JSON, and the command validates it locally.

| Variable | Required for a live run | Meaning |
|---|---|---|
| `CS2680_BASE_URL` | yes | API base URL ending in `/v1`. The Assignment 2 course proxy was `https://api.cs2680.com/v1`. For your own Assignment 4/5 server, use the URL you reach it at, plus `/v1`. |
| `CS2680_API_KEY` | yes | API key. It is never printed, saved, or written to the ledger. |
| `AGENT_DIAGNOSIS_MODEL`, or `CS2680_MODEL_STANDARD` | yes | Model id. Assignment 2 used `qwen3.6-35b-a3b`; the Assignment 5 server serves `cs2680-model`. `--model` overrides both variables. |
| `AGENT_DIAGNOSIS_MAX_PROMPT_CHARS` | yes | Largest prompt to send, in characters. Larger prompts are rejected before sending. They are never truncated. |
| `AGENT_DIAGNOSIS_MAX_OUTPUT_TOKENS` | yes | Sent as `max_tokens`. |
| `AGENT_DIAGNOSIS_REQUEST_BUDGET` | yes | Total live requests allowed, counted in the ledger. |
| `AGENT_DIAGNOSIS_LEDGER` | no | Ledger path. Default: `data/raw/diagnosis-request-ledger.jsonl`. |
| `AGENT_DIAGNOSIS_TIMEOUT_S` | no | Request timeout in seconds. Default: 300, as in the Assignment 2 client. |
| `AGENT_DIAGNOSIS_TOKENIZER` | no | Path to a local `tokenizer.json` for the served model. It needs the `tokenizers` package. When set, a dry-run reports a labeled token **estimate**. Otherwise it reports characters only. |

The `--model`, `--max-prompt-chars`, `--max-output-tokens`, `--request-budget`, and `--timeout-s` options override the matching environment variables. A dry-run lists exactly which settings are still missing.

#### Context and output limits

Set the limits from the model server's actual context length. The context length is a server setting, so it is not assumed here.

- The prompt plus `max_tokens` must fit in that context. Characters are not tokens, so either:
  - set `AGENT_DIAGNOSIS_TOKENIZER` and read the token estimate from a dry-run, or
  - choose a conservative `AGENT_DIAGNOSIS_MAX_PROMPT_CHARS`.
- Incident 001's prompt is 259,308 characters.
- If the output stops at `max_tokens`, `finish_reason` is `length`. The response is rejected with exit `3` even if it happens to parse as JSON, because it may be incomplete. The raw response is kept, and nothing is repaired.
- The prompt bounds the reply (see [Diagnosis format](#diagnosis-format)) so that a complete diagnosis fits well within `max_tokens`. The evidence itself is never shortened.

#### Request budget

Before live use, set `AGENT_DIAGNOSIS_REQUEST_BUDGET`, for example to `1` for the first run.

- Each live request appends a line (time, index hash, request hash, model, output directory) to the ledger **before** it is sent. Failed requests therefore count too.
- The command refuses to send once the ledger holds `budget` entries.
- To allow more requests, raise the budget deliberately. Deleting the ledger resets the count.

Usage and cost limits on the course side are not visible to this tool. It records usage only when the API returns it, and it never estimates cost.

#### Outputs (in `--output-dir`)

| File | Contents |
|---|---|
| `request.json` | The exact request body: model, messages, `max_tokens`. |
| `raw_response.txt` | The HTTP response body, byte for byte. |
| `model_output.txt` | The assistant's message text. |
| `diagnosis.json` | The parsed diagnosis, written only if it passed validation. Nothing is repaired. A leading `<think>` block or one enclosing code fence is removed, and the removal is noted in `run.json`. |
| `citations.json`, `citation-check.json` | The diagnosis citations and their quote-match results. The `verify` command can recheck them. |
| `report.md` | The report. Claims with failed, unknown, or missing citations are marked **FLAGGED**. |
| `run.json` | Model, input index hash, request hash, prompt size, request duration, `usage` exactly as returned (null if absent), `finish_reason`, status, and exit code. |

- The request duration is the time taken by the single API request. It is not human investigation time.
- The output directory must be outside the incident directory. Existing results are not replaced unless `--overwrite` is given, and dry-run files may be replaced by a live run.
- Quote match and diagnostic correctness are reported separately. A matching quote does not establish that it supports the claim.

#### Diagnosis format

The prompt specifies these sections:

- `outcome` (`summary`)
- `outcome.agent_stop`, and separately `outcome.submitted_work_failure`. Each has `finding`, `determinable` (true/false), and `citation_ids`.
- `observed_sequence`
- `most_likely_explanation`, with `kind: "inference"`, `confidence`, `evidence_sufficient_for_root_cause`, and `supporting_citation_ids`
- `alternative_explanations`
- `uncertainties`
- `next_checks`
- `citations`, in the verifier's schema

Citation requirements:

- Every citation id a claim references must exist.
- `outcome`, every observed step, and the most likely explanation need at least one citation.
- `agent_stop` and `submitted_work_failure` need at least one citation when `determinable` is true.
- Quotes follow the matching convention above. For JSONL, quote the raw serialized text, escapes included.

Length limits stated in the prompt:

- At most 6 `observed_sequence` entries, 3 `alternative_explanations`, and 12 `citations`.
- Each quote is at most 300 characters: a short exact substring of the cited line, not the whole line. A fragment from the middle of a long JSONL line is a valid quote, cited by its original file and line number.
- Each `citation_ids` list names only defined citations, each once.
- About 800 words of prose in total, and only the JSON object.

A reply that exceeds a limit is not trimmed or rejected. Each overrun is listed as a warning in `report.md`, `run.json`, and the command output.

#### Exit codes

| Code | Meaning |
|---|---|
| `0` | Every citation matched and every claim's references are valid. A dry-run also exits `0`. |
| `1` | One or more citations failed or claims were flagged. The report is still written. |
| `2` | Rejected before sending: invalid input, configuration, output path, prompt size, or request budget. |
| `3` | The model response could not be parsed or validated, or was cut off at `max_tokens`. The raw response is kept. |
| `4` | The API request failed. The response body, if any, is kept. |

### Review a diagnosis (AI evidence review)

```sh
# Prepare and measure the review prompt. No network request is made.
python3 -m agent_diagnosis review data/raw/manual-001-index.json \
  data/raw/manual-001-diagnosis-expert-r1 \
  --output-dir data/raw/manual-001-diagnosis-expert-r1-review --dry-run

# Live review: exactly one model request.
python3 -m agent_diagnosis review data/raw/manual-001-index.json \
  data/raw/manual-001-diagnosis-expert-r1 \
  --output-dir data/raw/manual-001-diagnosis-expert-r1-review
```

A second model request judges whether each field of an existing diagnosis follows from the indexed evidence. The command uses the same configuration, request ledger, budget, and size limits as `diagnose`, and every review request counts toward the same budget.

- **Inputs.**
  - The diagnosis directory is only read. Its `diagnosis.json` must pass the diagnosis format check.
  - If its `run.json` names a different index hash, the command refuses.
  - The output directory must be outside both the diagnosis directory and the incident directory.
- **What the reviewer sees.** The complete indexed evidence, the diagnosis JSON, and a list of fields. Nothing else is included: no notes or reference diagnoses.
- **What the reviewer is asked to check.** The instructions are general rules:
  - every part of a compound claim
  - the order of events
  - which code version each observation concerns
  - the agent's intermediate checks versus verification of the submitted artifact
  - tests that were already failing versus new failures
  - conclusions limited to the cases actually tested
  - an outcome versus an explanation of its cause
  - internal contradictions and unjustified certainty
- **Fields.** They are enumerated in a fixed order with stable paths, such as `most_likely_explanation.reasoning` and `alternative_explanations[1].assessment`. Kinds:
  - claims: summaries, findings, observations, statements, reasoning, assessments, and uncertainties
  - assertions: `determinable`, `confidence`, and `evidence_sufficient_for_root_cause`
  - proposals: next checks
- **Review entries.** The reviewer gives one entry per field:
  - a verdict: `supported`, `partially_supported`, `contradicted`, or `insufficient_evidence`
  - an explanation
  - citations in the verifier's schema, with ids `r1`, `r2`, … and the same quoting rules as above. For diffs, each line of a multi-line quote keeps its `+`, `-`, or space prefix.
- **Resolution.** A field counts as reviewed only when exactly one well-formed entry covers it and every citation it uses passes quote match. Otherwise it stays **unresolved** and is shown that way. The causes:
  - `not_reviewed` (no entry)
  - `duplicate_entries`
  - `malformed_entry`
  - `citation_problem` (an unknown id or a failed quote match)

  Entries that name unknown fields are listed and not applied. A missing entry is never treated as approval.
- **Unusable responses.** If the response can't be used (not JSON, wrong format, or `finish_reason` `length`), the raw response is kept. The report then shows the original diagnosis with every field marked **UNREVIEWED**.

Outputs, in `--output-dir`:

| File | Contents |
|---|---|
| `request.json`, `fields.json` | The exact request body and the enumerated fields. |
| `raw_response.txt`, `model_output.txt` | The HTTP response body, byte for byte, and the assistant text. |
| `review.json` | The parsed review, written only if it passed format validation. |
| `citations.json`, `citation-check.json` | The reviewer's citations and their quote-match results. |
| `review-report.md` | The original diagnosis text, unchanged, with each field followed by its **AI evidence review** judgment or an UNRESOLVED / UNREVIEWED marker. It also includes the reviewer's citations and the original citations, rechecked. |
| `run.json` | Model, input hashes (index and diagnosis), request hash, prompt size, request duration, `usage` exactly as returned, `finish_reason`, coverage counts, and exit code. |

The verdicts are model judgments. Neither a favorable verdict nor a matching quotation establishes that the diagnosis is correct.

Exit codes:

| Code | Meaning |
|---|---|
| `0` | Every field was reviewed exactly once, every reviewer citation matched, and no entry named an unknown field. This means the review is complete, not that the diagnosis is correct. |
| `1` | Unresolved fields, unknown field entries, or reviewer citation failures. |
| `2` | Rejected before sending. |
| `3` | The response could not be parsed or validated, or was cut off at `max_tokens`. |
| `4` | The API request failed. |

### Direct-model baseline

```sh
python3 -m agent_diagnosis direct data/raw/eval/<case>/index.json --output-dir data/raw/eval/<case>/direct-expert-t1 --dry-run
```

- Sends the same rendered evidence as `diagnose` with a short plain request covering the rubric topics (`direct_prompt.py`). It uses no schema, citation format, or reasoning rules.
- Saves the answer verbatim to `answer.md` without printing it.
- A cut-off answer (`finish_reason` `length`) is kept only in `raw_response.txt`.
- Shares the ledger, budget, size limit, and output protections with `diagnose` and `review`.
- Exit codes: `0` answer saved (or dry run), `2` rejected before sending, `3` unusable or cut-off response, `4` API error.

### Preflight a prepared request

```sh
python3 -m agent_diagnosis preflight <run>/request.json <index.json> \
  --forbid-strings-file <list.json> --forbid-file data/raw/manual-002-notes.md -o <run>/preflight.json
```

This is an offline check with no network access. It passes (exit `0`) only if all of the following hold:
- the files framed in the request are exactly the indexed files;
- the rendered evidence appears verbatim, once;
- no forbidden string appears outside the case's own files;
- no line of a protected file, such as notes or a reference answer, appears;
- the API key value is absent.

Occurrences inside the case's own files are reported as notes. Exit `1` means a check failed, and `2` means the input is unusable.

See [docs/EVALUATION_PROTOCOL.md](docs/EVALUATION_PROTOCOL.md) for how these commands are used in the evaluation.

### Run the tests

```sh
python3 -m unittest discover -s tests -t . -v
```

The tests use synthetic fixtures and fake API clients. They make no network requests.
