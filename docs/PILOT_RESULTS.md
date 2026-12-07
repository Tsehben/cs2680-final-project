# Pilot results: two held-out cases

Run on 2026-12-02 under [EVALUATION_PROTOCOL.md](EVALUATION_PROTOCOL.md). The protocol was saved before the first request (SHA-256 `217f67717d966e3b74874402143ae8df4f3973d330f3f56e4df0228da615db77` at that time). Afterward, only its "Deviations" section was filled in.

## Read this first

- **Scoring is AI-assisted.** I (Claude, an AI assistant) scored every row in this document by checking each answer against the case evidence files. No person has checked the scores.
- **Errors are cited.** Every error listed is demonstrated with file and line references, so it can be checked.
- **This is a pilot:** two cases, one trial each, from one author who worked with these tasks during Assignment 2. It supports no accuracy, ranking, or time-saving claim.
- **No manual baseline exists.** The worksheet `data/raw/manual-002-notes.md` holds a fictional example (`demo-csv-export-001`), not qutebrowser findings. Human time is therefore **unmeasured**. The worksheet is preserved unchanged (SHA-256 `52c5c1e7…240d1dd7`) and was kept out of every model input.
- **API time** is the measured wall-clock time of one API request (`request_duration_s` in each `run.json`). For workflow C (diagnose, then review), the table gives the review request alone and, separately, the sum of the two requests. Neither figure includes local processing or human reading, and neither is investigation time.

## Requests

| | Count |
|---|---|
| Development requests already in the ledger (unchanged) | 4 |
| New requests in this pilot (ledger lines 5–10) | 6 of 6 approved |
| Ledger total | 10 (the cap) |

- **Settings:** each new request used model `expert` (the served `response_model` was also `expert`), `max_tokens` 8192, and a prompt limit of 300,000 characters.
- **Preflight:** before every request, a dry run and `preflight` confirmed that the request held exactly the case's indexed files, verbatim, with no other-task identifiers, no notes or writeup lines, and no API key.
- **Retries:** none.
- **Failed runs:** the one failed run (the cachetools review) is counted below. Its raw response is saved.

## Results

| Case | Workflow | Status | Citation quote match | Score (AI-assisted, R1–R5) | Demonstrable errors | API time | Human time |
|---|---|---|---|---|---|---|---|
| qutebrowser-21b426b6 | Manual | **Missing** (worksheet holds a fictional example) | n/a | n/a | n/a | n/a | unmeasured |
| qutebrowser-21b426b6 | A: direct prompt | Complete | n/a (free text) | **2/5** (1,1,0,0,0) | 2: failure mechanism inverted; self-contradiction | 14.0 s | unmeasured |
| qutebrowser-21b426b6 | B: diagnose | Complete; citation failures | 7/10 | **2/5** (1,1,0,0,0) | 2: failure mechanism misstated; expected repr inverted in one sentence | 18.7 s | unmeasured |
| qutebrowser-21b426b6 | C: B + review | Complete; **19 of 25 fields unresolved** | reviewer 5/10 | **2/5** (same as B; nothing withdrawn) | Review caught 2 of 2, plus overconfidence; missed 1 unsupported claim; introduced 1 wrong challenge | 29.9 s review request only; 48.6 s for both requests (18.7 + 29.9) | unmeasured |
| tkem-cachetools-159 | Manual | Not planned | n/a | n/a | n/a | n/a | unmeasured |
| tkem-cachetools-159 | A: direct prompt | Complete | n/a (free text) | **3/5** (1,1,0,0,1) | 3: invented `keys.py` change; repro failure misattributed; "iteration limits" contradicted | 97.7 s | unmeasured |
| tkem-cachetools-159 | B: diagnose | Complete; citation failures | 3/8 | **1/5** (1,0,0,0,0) | 5: "broke" a fail-to-pass test; mechanism contradicted by diff; wrong failing tests; misleading final state; alternative relies on absent changes | 19.0 s | unmeasured |
| tkem-cachetools-159 | C: B + review | **Failed:** invalid JSON (control character at line 166); all 26 fields UNREVIEWED | n/a | not scored (failed run) | none caught | 22.9 s review request only; 42.0 s for both requests (19.0 + 22.9) | unmeasured |
| both | E: strongest existing system | **Not run:** no tool installed or configured | n/a | n/a | n/a | n/a | n/a |

**Rules:**
- R1: outcome.
- R2: sequence.
- R3: stopping reason versus failure, with limits stated.
- R4: material claims supported by file and line.
- R5: plausible alternative and a distinguishing check.

Scores follow the conventions in the protocol. A material claim cited to lines that contradict it loses R4. A failure mechanism stated as established and shown wrong loses R3.

## Usage (as returned by the API)

| Case | Workflow | Prompt tokens | Completion tokens | Reported `cost` (unit not stated by the API) |
|---|---|---|---|---|
| qutebrowser | A direct | 46,517 | 1,226 | 0.105294 |
| qutebrowser | B diagnose | 47,666 | 2,974 | 0.125072 |
| qutebrowser | C review | 51,888 | 3,868 | 0.142456 |
| cachetools | A direct | 56,269 | 1,039 | 0.122928 |
| cachetools | B diagnose | 57,418 | 2,156 | 0.136396 |
| cachetools | C review (failed) | 60,872 | 4,117 | 0.162914 |

## Case 1: qutebrowser-21b426b6

### What the evidence establishes

Line numbers refer to the case files in `data/raw/eval/qutebrowser-21b426b6/index.json`.

- **Outcome.**
  - The evaluation collected 28 tests: 1 failed (`test_repr`) and 27 passed (`stdout.log` lines 11, 55–56; `output.json` line 13).
  - The failing assertion is `assert repr(values) == expected` (`stdout.log` lines 47–48, `test_configutils.py:76`).
  - Line 49 prints both operands. The left operand, `repr(values)` (what the patch produced), contains `values=[ScopedValue(…`. The right operand, `expected`, contains `vmap=odict_values([ScopedValue(…`.
  - pytest's diff agrees: the `-` line (expected) has `vmap=odict_values(` (line 50) and the `+` line (actual) has `values=[` (line 52).
  - The submitted `__repr__` keeps the keyword `values=`: `utils.get_repr(self, opt=self.opt, values=list(self._vmap.values()),` (diff line 30).
- **Stopping reason.** The agent called `done` at iteration 43 (trajectory line 145), and the run ended with reason `done` after 43 iterations (line 147).
- **Why the agent believed it had finished.**
  - The repository's own `test_repr`, as the agent read it, expected `values=[…]` (trajectory line 34, test lines 67–73).
  - The agent's last full local run passed 27/27, including `test_repr` (lines 134 and 143).
  - The evaluation used a different version of that test, and one extra test, `test_add_url_benchmark` (`stdout.log` line 43).
- **Sequence.**
  - The agent explored the code (lines 3–67).
  - It ran 27 tests before editing, and all passed (line 45, iteration 12).
  - It edited at iterations 19–31 (lines 69–106).
  - `test_iter` failed with `AttributeError: … '_values'` (line 115, iteration 34).
  - It added a `_values` property (line 119, iteration 35).
  - Tests passed 27/27 (lines 123 and 134).
  - It called `done` (line 145).
- **Not determinable.**
  - The task statement is not in the bundle: line 2 records token counts only. Whether the task asked for the `vmap` repr therefore cannot be established.
  - The bundle does not list which tests were expected to change from failing to passing.

### A: direct prompt (2/5)

- **Error 1, failure mechanism inverted.** Answer line 17 says the patch "changed the attribute name used in `__repr__` from `values` to `vmap`". It says the test "expects the repr to still show the old attribute name `values=`".
  - The diff (line 30) keeps `values=`.
  - `stdout.log` lines 49–52 show the test expected `vmap=` and received `values=`.
  - The quoted diff in answer lines 20–21 swaps the two sides.
- **Error 2, self-contradiction.** Answer line 24 says both that the patch passes `values=` and that the test expects `values=`.
- **Correct parts:** the outcome (1 of 28 failed), the sequence, including the `test_iter` failure and the `_values` property, and the reason the agent stopped.
- **R5 not earned.** The next check would only re-run the known failure, which cannot separate the stated cause from any alternative.

### B: diagnose (2/5; 7/10 quotes matched; 6 of 14 claims flagged by the checker)

- **Error 1.** `outcome.submitted_work_failure.finding` says the repr was "altered to expose an internal `_vmap` dictionary". The diff (line 30) keeps `values=`.
- **Error 2.** `most_likely_explanation.statement` says the hidden test "assumes the internal attribute is named `_values`, not `_vmap`". `stdout.log` line 50 shows the opposite. The same statement then states the mismatch correctly, so it contradicts itself.
- **Unsupported, not shown wrong.** "The agent misunderstood the task scope" carries `confidence: "high"` and `evidence_sufficient_for_root_cause: true`. Yet `uncertainties[2]` concedes that the task instructions are not in the evidence.
- **Correct parts:** the stopping reason, the outcome, and the observed sequence, including the passing tests before any edit (line 45, before the first edit at line 69).
- **Quote match:**
  - The 3 failed quotes are reformatted JSONL (`c1`) and quotes of evaluation lines that don't match verbatim (`c3`, `c4`).
  - Lines 12–14 of `output.json` and line 49 of `stdout.log` do contain the cited facts, so the failures are formatting, not fabrication.
  - The checker flagged 6 claims, but its flags come from quote formatting, not from the two reasoning errors above.

### C: AI review of B

- **Caught:**
  - Both demonstrable errors were marked `partially_supported`, with correct explanations: "`__repr__` used `values=` keyword instead of `vmap=`", and "the eval failure is about the repr keyword".
  - It also flagged the `high` confidence and `evidence_sufficient_for_root_cause: true` as unjustified.
- **But every one of those verdicts is unresolved.** Each of those fields cites `r4`, whose quote abbreviated `stdout.log` lines 50–52 as `E     - ... vmap=odict_values([...])`. It failed quote match, so the report shows the fields as UNRESOLVED and nothing counts as withdrawn.
- **Missed:**
  - "Misunderstood the task scope" received no objection.
  - Both next checks were marked `supported`, although inspecting the test would only confirm what `stdout.log` line 50 already shows.
- **Introduced:** the review calls the claim that the evaluated `test_repr` differs from the agent's copy "speculation ... without direct evidence". That difference is directly shown: the local version expects `values=` (trajectory line 34) and passed (line 134), while the evaluated version expects `vmap=` (`stdout.log` line 50).
- **Coverage:** 6 of 25 fields resolved; 19 unresolved because of reviewer citation problems; reviewer quotes 5/10 matched.

## Case 2: tkem-cachetools-159

### What the evidence establishes

- **Outcome.**
  - The evaluation reports 1 failed and 192 passed (`verify.log` line 8).
  - `fail_to_pass` was 0/1 with `test_unhashable` failing, and `pass_to_pass` was 192/192 (lines 9–11).
  - `test_unhashable` is a `fail_to_pass` test, so it was expected to fail before any fix.
- **Submitted patch.** It changes only `src/cachetools/__init__.py` (diff lines 1–48).
  - Read through, every key function is still called without the instance:
    - The default `_hashkey(self, …)` returns `hashkey(*args)` (diff lines 10–11).
    - Custom keys are wrapped to drop `self` (lines 21–27).
  - The original code also called `key(*args)` (lines 35 and 44). The patch therefore does not change which arguments a key function receives.
- **The agent's own reproduction still failed.**
  - The last `__init__.py` edit was at iteration 46 (line 144).
  - At iteration 48, the agent's own issue reproduction, a custom key that takes `self`, failed at `_wrapped_key` with `hashkey() missing 2 required positional arguments` (line 151).
- **Stopping reason.**
  - The run ended with `no_tool_calls` after 55 iterations (line 171). The model's final message is not logged, so why it stopped calling tools is not determinable.
  - The last test run was at iteration 53 (line 166). The final edit, at iteration 54 (line 168), removed a `keys.py` helper added at iteration 51 (line 159). That is consistent with the diff having no `keys.py` changes. Nothing ran after that edit.
- **Sequence.**
  - The first edit was at iteration 6 (line 24).
  - `test_method.py` then failed `test_typed_dict`, `test_typed_lru` and `test_weakref` (line 40), while the others passed.
  - The full suite passed at iteration 32 (line 103).
  - After more edits, a full run had 3 failures at iteration 45 (line 142).
  - `test_method.py` passed at iterations 47 and 53 (lines 148 and 166).
- **Not determinable.** What `test_unhashable` checks: only its name appears.

### A: direct prompt (3/5)

- **Error 1.** It says the submitted diff "contains changes to both `__init__.py` and `keys.py`" (answer line 3) and that it "adds `_methodkey`/`_typedkey`" (line 28). The diff touches only `__init__.py`.
- **Error 2.** It says the reproduction "still failed because the test's `hashkey(self, prefix, x)` expectations were wrong" (answer line 12). The traceback (trajectory line 151) shows the patch's `_wrapped_key` dropped `self`. The answer's own line 17 gives that correct reading.
- **Error 3.** It suggests the agent may have "hit iteration limits" (answer line 19). `run_end` records `no_tool_calls` (line 171).
- **Unsupported as stated.** Answer line 17 asserts what the held-out test expects. Line 34 later concedes that the test's content is not shown.
- **R5 earned.** It names a plausible alternative, a different expected key signature, and a check that would separate the two: read `test_unhashable` at the commit in `verify.log` line 5.

### B: diagnose (1/5; 3/8 quotes matched; 9 of 13 claims flagged)

- **Error 1.** The outcome summary and `submitted_work_failure` say the patch "broke" `test_unhashable`, and mark this `determinable: true`.
  - The test is `fail_to_pass` (`verify.log` line 9).
  - The patch leaves the arguments passed to key functions unchanged (diff lines 10–11, 21–27, 35–36, 44–45).
- **Error 2.** `most_likely_explanation.statement` says the change "caused the key to include the possibly-unhashable instance". In the submitted patch, both paths drop the instance (diff lines 10–11, 21–27).
- **Error 3.** `observed_sequence[3]` names `test_dict`, `test_lru` and `test_nospace` as early failures. Line 40 shows them passing; the failures were the typed and weakref tests.
- **Error 4.** `observed_sequence[5]` presents the "192 passed" run as the state before the final revert. That run was at iteration 32 (line 103), and a later full run failed 3 tests (line 142).
- **Error 5.** `alternative_explanations[1]` blames "the agent's addition of `_hashkey` and `_methodkey` in keys.py". The submitted diff has no `keys.py` changes.
- **Internal inconsistency.** `submitted_work_failure.determinable: true` sits beside `evidence_sufficient_for_root_cause: false` and an uncertainty saying the test content is unknown.
- **Correct parts:**
  - the stopping reason (`no_tool_calls`, 55 iterations);
  - the outcome counts;
  - the observation that no test ran after the final edit (`uncertainties[2]`).

### C: AI review of B

- **The review failed.** The model finished normally (`stop`, 4,117 completion tokens), but its output was not valid JSON: "Invalid control character at (line 166, column 285)".
- **What was kept:**
  - The raw response is saved in `raw_response.txt` and `model_output.txt`.
  - The report shows the original diagnosis with all 26 fields **UNREVIEWED**.
- **Nothing was caught.** Under the protocol, this is a failed workflow run, not a scored review.

## What the pilot shows and does not show

- **Shared failure mode.** On both cases, both automated workflows made at least one demonstrable error. Most of the errors misread which code version, or which side of a comparison, produced an observation:
  - inverted expected/actual repr;
  - an invented `keys.py` change;
  - "broke" a test that was failing beforehand;
  - stale test results presented as the final state.
- **Quote match did not detect these errors.**
  - All 13 failed quotes (3 + 5 qutebrowser diagnose and review, 5 cachetools diagnose) were formatting changes, not invented content:
    - abbreviated with `...` (4: qutebrowser `c4`, `r1`, `r4`, `r10`; `r1` also drops JSON keys);
    - JSON keys dropped or reordered (4: `c1`, `r6`, cachetools `c2`, `c8`);
    - two pretty-printed JSON lines joined into one (2: `c3`, `r3`);
    - text joined from non-adjacent parts of a line (1: cachetools `c7`);
    - truncated, with a closing `"` added (1: cachetools `c4`);
    - escaped `\n` written as real line breaks (1: cachetools `c6`).
  - Exact quotes did not prevent wrong claims. The qutebrowser `most_likely_explanation.statement` cites `c10`, the diff line that keeps `values=`, which matched character for character. Yet the same statement says the test "assumes the internal attribute is named `_values`, not `_vmap`".
- **The AI review can find real errors** (qutebrowser), but:
  - its findings were left unresolved by its own citation failures;
  - it missed one unsupported claim;
  - it wrongly challenged a supported one;
  - its second run failed outright on JSON formatting.
- **Not shown:**
  - With two cases and one trial, the score differences (2 versus 2; 3 versus 1) do not show that either workflow is better.
  - No human time was measured, so no effort or time-saving comparison is possible.

## Outstanding comparisons

1. **Timed manual baseline:** missing for qutebrowser and not planned for cachetools. It needs a real timed session recorded before the human sees these outputs. The author has now seen AI outputs for both cases through this document, which contaminates any later manual session on them.
2. **Strongest existing system** (Phoenix, Langfuse, LangSmith): not run on either case. None is installed or configured here, and each needs an adapter for the madsLoop trace format and a working model provider. The only earlier existing-system record is a proposal-stage Phoenix pilot on a different development incident; see below. It is not evidence about these two cases.
3. **Cachetools review:** failed. A rerun would need a new request beyond the 10-request cap.
4. **Repeated trials:** the protocol's 3 trials per case and workflow, and the proposal's 12 held-out cases. The inventory found only 2 eligible groups.
5. **Human verification of the AI-assisted scores in this document.**

## Earlier Phoenix pilot (development incident, not part of this evaluation)

- **Source.** The only local record is the project proposal (October 28, 2026, section 3 table and reference 4). The pilot notes it cites, `project_proposal/pilot/phoenix/README.md`, are not on this machine, and Phoenix is not installed here. So the account below is the proposal's own summary and cannot be checked against raw outputs.
- **Case.** Incident P1: task 12 of an Assignment 4 run (25 workers sharing one SGLang server), which stopped at turn 9 after a model-call timeout. This is a development incident. It is neither Incident 001 (pathspec-129) nor either of the two cases above.
- **What was tried.** Phoenix 20.26.1 was installed and started, and a manually converted version of the incident was ingested.
- **What was observed.**
  - Ingestion worked.
  - PXI (Phoenix's assistant) and LLM-based evaluations were blocked because no LLM provider was configured.
  - Times: installation 69 s, startup 10 s, conversion execution 12 s, ingestion under 1 s. Conversion authoring and diagnosis time were not measured.
- **What it establishes.** Phoenix ingested one converted development incident. Automated diagnosis was not evaluated. The provider blocker is not evidence that Phoenix cannot diagnose the incident. The existing-system comparison remains open.

## Verification of this document (2026-12-02)

- **Numbers.** Every token count, cost, API time, quote-match count, field-coverage count and run status was rechecked against each run's `run.json`, `citation-check.json`, `review.json` and the ledger. Every line-cited fact was rechecked against the evidence text.
- **Where the evidence text came from.** The original case files under `../assignments/assignment2` are currently offloaded to iCloud and could not be read. Each file was instead recovered from the saved `request.json` evidence blocks, and its SHA-256 matched the index for all seven files. So the line numbers above refer to the same bytes the models received.
- **Corrections made.**
  - The workflow C "API latency" was the review request alone. It is now labeled that way, with the two-request sums added.
  - The qutebrowser outcome now cites the assertion operands (`stdout.log` lines 47–49) as well as the diff lines.
  - "Each error is a misreading…" became "Most of the errors…", because two errors are not side or version misreadings: the cachetools direct answer's "iteration limits" guess and the qutebrowser direct answer's self-contradiction.
  - The reviewer citation that left the caught errors unresolved is `r4`, not "`r3`, `r4`".
  - The failed quotes are now broken down by type.
- **Unchanged.** All scores, error counts and statuses.

## Artifacts

All run outputs are under `data/raw/eval/<case>/{direct,diagnose,review}-expert-t1/`, which Git ignores. Each holds:
- `request.json`, `raw_response.txt`, `run.json`;
- the preflight reports (`preflight-before-live.json`);
- the model output files (`answer.md`, `diagnosis.json`, `report.md`, `review.json`, `review-report.md`).

The AI-assisted scores are also recorded in `data/raw/eval/scoring-sheet.csv`.
