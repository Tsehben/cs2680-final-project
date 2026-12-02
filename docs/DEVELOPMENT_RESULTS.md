# Development results: Incident 001

This file records what happened during development of the `diagnose` and `review` commands. All of it is **development work on a single incident**. It is not a held-out evaluation, and it supports no claim about general accuracy, time savings, or human investigation time.

## Scope

- **Incident:** Incident 001, one Assignment 2 custom-test run, `cpburnz__python-pathspec-129__final__r1`. The bundle has three files: the agent trajectory (`.jsonl`, 242 lines), the submitted patch (`.diff`, 88 lines), and the verifier output (`.verify.log`).
- **Why it is development data:**
  - The same incident was used to design, debug, and check the prompts and commands.
  - It was examined repeatedly during the work.
  - Its task family (`cpburnz__python-pathspec-129`) is therefore excluded from held-out evaluation.
- **The evidence audit:**
  - Done with AI assistance during the development session, by reading the indexed evidence lines directly.
  - It has not been independently verified, so it is not a gold reference. It is a development check, labeled as such below.
- **What is stored where:**
  - Generated outputs are in git-ignored `data/raw/` directories. They are not part of the repository.
  - The four live requests are recorded in `data/raw/diagnosis-request-ledger.jsonl`.

## Implementation tests (software behavior, not model quality)

`python3 -m unittest discover -s tests` runs 95 tests, all passing at checkpoint `0ffe434`. They use synthetic fixtures and a fake API client and make no network requests.

They check that:
- indexing and quote matching are deterministic;
- the request budget and ledger are enforced, and dry runs make no request;
- outputs never overwrite evidence, the index, or earlier runs;
- malformed, truncated, or `finish_reason: length` responses are rejected;
- the review enumerates every diagnosis field;
- in reviews, missing, duplicate, unknown, malformed, or mis-cited entries stay visibly unresolved;
- reports show citation failures.

These tests show that the software behaves as specified on constructed inputs. They do not measure whether a model produces a correct diagnosis or catches a wrong one. The only model-quality observations are in the next section, and they come from one incident.

## Model attempts (live requests)

All four requests used the same evidence index, `9dca5c0b…4295`, and the same limits: 300,000 prompt characters and 8,192 output tokens. No request was retried automatically.

| # | Ledger time (UTC) | Command | Model | Prompt | finish_reason | Exit | Outcome |
|---|---|---|---|---|---|---|---|
| 1 | 2026-12-02 03:32:49 | diagnose | starter | v1 | `length` | 3 | Output truncated; rejected |
| 2 | 2026-12-02 04:02:10 | diagnose | starter | v2 | `stop` | 3 | Invalid JSON; rejected |
| 3 | 2026-12-02 04:36:52 | diagnose | expert | v2 | `stop` | 1 | Report produced; 7/9 quotes matched |
| 4 | 2026-12-02 05:29:53 | review of #3 | expert | review v1 | `stop` | 1 | 20/25 fields resolved; 7/11 reviewer quotes matched |

Usage, as returned by the API:

| # | Request duration (s) | Prompt tokens | Completion tokens | Reported `cost` |
|---|---|---|---|---|
| 1 | 32.822 | 85,712 | 8,192 | 0.0011847525 |
| 2 | 7.237 | 85,958 | 770 | 0.0008879005 |
| 3 | 51.301 | 86,103 | 1,876 | 0.190966 |
| 4 | 65.909 | 88,993 | 2,884 | 0.206826 |

- **Cost:** the `cost` values are copied unchanged from the API's `usage` object. The API does not state a currency or unit, so none is given here.
- **Request duration:** the wall-clock time of the single HTTP request. It is not human investigation time, which was not measured.

### 1. Starter, prompt v1: output truncated by repeated citation IDs

- **Directory:** `data/raw/manual-001-diagnosis-starter/`
- **What happened:**
  - The output reached the 8,192-token limit (`finish_reason: length`).
  - Of the 15,625 characters in the model output, about 15,278 (about 98%) are one citation list that counts upward from `"c1"` to `"c1820"`.
  - The JSON was cut off inside that list ("Unterminated string … line 4 column 15292"), and the command rejected it.
- **Change made in response:** prompt v2 added explicit limits:
  - at most 6 timeline entries, 3 alternatives, and 12 citations;
  - quotes of at most 300 characters;
  - about 800 words of prose;
  - no enumerated ID sequences.

  Truncated output is still always rejected.

### 2. Starter, prompt v2: completed output, invalid JSON

- **Directory:** `data/raw/manual-001-diagnosis-starter-r2/`
- **What happened:**
  - The model stopped normally after 770 completion tokens.
  - The output was not valid JSON ("Expecting ',' delimiter (line 38, column 3)"), and the command rejected it without repair.
- **Change made in response:** none to the prompt. The next attempt changed only the model.

### 3. Expert, prompt v2: report produced, reasoning errors not caught by quote matching

- **Directory:** `data/raw/manual-001-diagnosis-expert-r1/`
- **Request:** the same messages as attempt 2. Only the `model` field differed.
- **Automatic checks:**
  - The response parsed and passed schema validation.
  - Quote matching: 7 of 9 citations matched. `c5` and `c7` were `quote_not_found`; both were multi-line diff quotes without their `+` prefixes.
  - The checker flagged 3 of 14 claims because they relied on those citations: `observed_sequence[2]`, `observed_sequence[4]`, and `alternative_explanations[2]`.
- **Development evidence audit (AI-assisted):** the audit found chronology and code-version errors that quote matching cannot detect. Line numbers below refer to the trajectory `.jsonl`.
  - **Test after the final edit.** The report says the agent's test run "after the final edit" showed two cases failing. The last test runs were at iteration 73 (lines 219–220) and iteration 78 (lines 234–235). The final edit was at iteration 80 (line 240), followed only by its edit result (line 241) and `run_end` (line 242). No test ran on the final code.
  - **Regression attributed to the submitted patch.** The report says the submitted fix "regresses the normal negation case". The failures it relies on were observed on intermediate versions (iterations 66–78), before the final edit. The submitted patch was never run on that case. The verifier reports `pass_to_pass: 85/85 passed (0 regressions)` and `fail_to_pass: 0/2 passed`. "0 regressions" covers only the verifier's tests.
  - **Related problems:**
    - `observed_sequence[4]` attributes a helper to the iteration-80 edit, but the helper first appears at iteration 77.
    - `alternative_explanations[2]` repeats the "failed with the final version" claim.
    - The report states `confidence: "high"` while also stating `evidence_sufficient_for_root_cause: false`.

### 4. Expert AI evidence review of attempt 3: missed the errors and added one

- **Directory:** `data/raw/manual-001-diagnosis-expert-r1-review/`
- **Coverage:**
  - 25 fields were enumerated, and each received exactly one entry. No entries named unknown fields.
  - 20 fields were resolved, all with the verdict `supported`.
  - 5 fields stayed unresolved because their reviewer citations failed.
- **Reviewer quote matching:** 7 of 11 matched.
  - 3 were `quote_not_found`: one decoded the JSONL escapes, and two dropped diff `+` prefixes.
  - 1 was `quote_not_at_location`.
- **Comparison with the development audit:**
  - **Regression claim (`most_likely_explanation.statement`): judged `supported`.** The stated reason was that the agent's tests "after the final edit" showed the failure. The cited line is from iteration 78, before the final edit.
  - **Reasoning (`most_likely_explanation.reasoning`): stated verdict `partially_supported`,** left unresolved because of a citation failure. The explanation introduced a new chronology error: it says one case "passed after" the final edit. No test ran after the final edit.
  - **Also judged `supported`:**
    - the `high` confidence;
    - the iteration-80 attribution in `observed_sequence[4]`;
    - the "failed with the final version" claim in `alternative_explanations[2]`.
  - **Internal inconsistency:** its entry for `uncertainties[2].statement` correctly places line 235 before the final edit.
  - **Wrong challenges:** it challenged no field that the audit considers correct. Its only non-`supported` verdict fell on a field that does contain an error, but for an incorrect reason.

## What these results do and do not show

- **They show:** on this one incident, the following failure modes occurred:
  - the starter model's output degenerated into a repeated ID list;
  - the starter model also produced invalid JSON;
  - the expert diagnosis made errors about chronology and code version;
  - quote matching did not catch those errors;
  - one expert review pass also did not catch them.
- **Quote matching** confirms only that quoted text appears at the cited lines. It does not show that the text supports the claim.
- **They do not show:**
  - accuracy rates for any model or command;
  - comparative performance;
  - time savings;
  - investigation time.

  The sample is one incident, examined repeatedly during development, with an AI-assisted audit as the only comparison.
- **What remains:** held-out evaluation on previously unexamined incidents.

## Artifact hashes

| Artifact | SHA-256 |
|---|---|
| Evidence index `manual-001-index.json` | `9dca5c0b743c720e53c3fab556008e40748c5c302fdf23621b1b45456c1e4295` |
| Trajectory `.jsonl` | `57d2dfd277d2689d60128d3d5c2d2b562704b9fa8f6fabf2746153c5f71a7c60` |
| Patch `.diff` | `fb66f4e81ba63b5ec49245b44396dede9f1f4a997bbbde7f90239a45bda8d8b4` |
| Expert `diagnosis.json` (attempt 3) | `5196e23232c95d01516e995649d8ca42efc30d57080a1ae7b593ccdf03fea022` |
| Request bodies 1–4 | `aa8549a4…`, `cd68cace…`, `bb9aad88…`, `f38bb58f…` (full values in the ledger) |
