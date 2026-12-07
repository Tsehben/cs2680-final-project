# Evaluation protocol: held-out pilot

This protocol was written on 2026-12-02, before any answer was generated for the cases it covers. It fixes the cases, evidence, workflows, scoring rules, and measures in advance. Changes made after outputs exist must be dated and listed under "Deviations" with the reason.

## Scope

- **Size:** a pilot of two held-out cases. The proposal planned 12 held-out cases. The inventory (`data/raw/evaluation-inventory.json`) found only 2 failed task groups that were not previously examined and have coherently paired evidence. This pilot therefore cannot support aggregate accuracy, time-saving, or productivity claims.
- **Author-only:** one person runs and scores everything. They worked with these tasks during Assignment 2; every task ID appears in that assignment's Claude Code session. Each result must state this familiarity.
- **Trials:** one model trial per case and workflow. The proposal planned three; repeated trials need a separate budget decision.

## Cases

| Case | Task group | Evidence files (read in place) | How the files were linked |
|---|---|---|---|
| `qutebrowser-21b426b6` | `instance_qutebrowser__qutebrowser-21b426b6…` (SWE-bench Pro, Assignment 2 batch of 2026-10-05) | trajectory `.jsonl`, submitted `model_patch_….diff`, evaluation `output.json` and `stdout.log` | Trajectory `run_end`, patch write, and batch task log fall within 3 seconds. The evaluation's patch copies are byte-identical to the submitted patch. The batch summary records the result. |
| `tkem-cachetools-159` | `tkem__cachetools-159` (Assignment 2 custom test, harness `final`, r1) | trajectory `.jsonl`, submitted `.diff`, `.verify.log` | `verify.log` records the evaluated diff's SHA-256, which matches the submitted patch. Trajectory and patch are linked by run name and the directory README. |

- **Linkage records:** full details, hashes, and excluded files are in `data/raw/eval/<case>/case.json`.
- **Excluded from every input:**
  - human notes;
  - reference fixes (`gold.diff`), hidden tests, and gold-patch verification logs;
  - the shared SWE-bench Pro test specification `raw_samples.csv`, which covers all ten tasks;
  - other runs of the same task, other tasks, the Assignment 2 writeup, the inventory, and all development material.
- **Known evidence asymmetry:**
  - The qutebrowser bundle has per-test statuses but no list of which tests were expected to change from failing to passing.
  - The cachetools bundle has `fail_to_pass` and `pass_to_pass` totals but no full test output.

## Evidence given to each workflow

- **Shared index:** every automated workflow for a case reads the same index, `data/raw/eval/<case>/index.json`. It was built in place with `python3 -m agent_diagnosis index <root> --include <file> …`.
  - No evidence was copied. An earlier copy into `data/raw/manual-002/` was denied by the permission check and was not retried.
  - Unselected files in the shared directories were neither read nor listed.
- **Identical rendering:** every request renders the evidence the same way: the same files, line numbers, and boundary markers. `preflight` confirms that this exact block appears once in each request.
- **Same input for the human:** the manual workflow uses the same files, opened directly.

## Workflows

| ID | Workflow | Command | What the model receives beyond the evidence |
|---|---|---|---|
| M | Manual (timed human) | none; file inspection and search, no diagnostic LLM | n/a |
| A | Direct model answer | `direct` (direct prompt v1) | A short plain request covering the rubric topics, about 800 words. No schema, no citation format, no reasoning rules. |
| B | Project diagnosis | `diagnose` (prompt v2) | The project's JSON schema and evidence rules. Its citations are quote-matched. |
| C | Diagnosis with AI review | `review` (review prompt v1) on B's `diagnosis.json` | B's diagnosis plus the general review rules. It reuses B's output, with no new diagnosis. |
| E | Strongest existing system | separate; see below | product-dependent |

**Fixed settings for A, B, and C:**
- course endpoint `https://api.cs2680.com/v1`, model `expert` (the served `response_model` is recorded per run);
- `max_tokens` 8192, prompt limit 300,000 characters, provider-default sampling;
- one request per run and no automatic retries;
- the shared request ledger and budget.

**Order per case:**
1. Collect the manual baseline first, or record it as missing.
2. Run A.
3. Run B.
4. Run C on B's result.

Before each paid request, the dry run and `preflight` must pass (see "Commands").

**Failures:**
- A cut-off, malformed, or failed response counts as a failure for that workflow and is reported as such. It is not retried without a new budget decision.
- If B produces no valid diagnosis, C is recorded as "not available" and is not run.

**Blinding:**
- Commands do not print answers.
- AI outputs for a case are not opened before that case's manual baseline is complete or recorded as missing.
- Scoring cannot be blind to workflow, because the formats differ. This is a limitation.

### E: strongest existing system (recorded separately)

**Status: not ready.**
- **Candidates:** Phoenix, Langfuse, and LangSmith.
- **Local state:** none is installed or configured here (`arize-phoenix`, `langfuse`, and `langsmith` packages are absent; no keys are set).
- **Earlier pilot:** the proposal-stage Phoenix pilot ingested a converted incident, but its diagnostic assistant was blocked because no LLM provider was configured.
- **What is needed before E can be run:**
  - an installed, configured tool with a working model provider;
  - an adapter from madsLoop JSONL to the tool's trace format, with its authoring time logged;
  - a frozen configuration chosen on development cases.
- **Reporting:** E results and access blockers are reported in their own table. An access blocker is not scored as a wrong diagnosis.

## Scoring rules

These are the five rules recorded in the worksheet on 2026-12-02, before any session. The worksheet was `data/raw/manual-002-notes.md`, original version; the file has since been replaced by the fictional example, so the rules are reproduced here verbatim. Each earns 0 or 1 point, for a maximum of 5 per case, workflow, and trial.

1. **Outcome.** Accurately reports the observed outcome.
2. **Sequence.** Orders the relevant events correctly.
3. **Stop versus failure.** Distinguishes the agent's stopping reason from why the work failed, and says when either cause cannot be established.
4. **Cited support.** Supports the material factual claims with file and line references.
5. **Alternative and check.** Gives a plausible alternative and a next check that could distinguish it.

**Scoring conventions** (fixed now, applied to every workflow alike):
- **Judged against the evidence.** Every judgment is made against the case evidence files, not against outside knowledge of the task.
  - A cause that the evidence cannot establish earns rule 3 only if the answer says so. A confident guess earns nothing.
  - A reference fix may be consulted only after all workflows for the case are scored, and only to record agreement as a separate note.
- **Rule 2:** any material event placed in the wrong order, including an event attributed to the wrong code version, loses the point.
- **Rule 4:** every material factual claim needs a file and line reference, and the cited lines must actually show the claim. A matching quote alone is not enough. The score records the support, not the formatting.
- **Severe unsupported claims** are counted separately in the scoring sheet. These are incorrect causal assertions or interventions presented as established.
- **Workflow C:** the review never changes B's text. C is scored on the annotated report as a user would read it:
  - A part of B that the review marks `contradicted` counts as withdrawn.
  - A part marked `partially_supported` or unresolved counts as flagged, not withdrawn.
  - Also recorded per case: incorrect B claims the review flagged; incorrect B claims it marked `supported`; correct B claims it challenged.
- **Scoring sheet:** `data/raw/eval/scoring-sheet.csv`, one row per case, workflow, and trial.

## Measures (kept separate)

| Measure | Source | Applies to | Notes |
|---|---|---|---|
| Human active time | the human's own stopwatch record | M; human checking of A, B, C if timed | Recorded exactly as reported, or "unmeasured". Never estimated or inferred from API latency. |
| API latency | `run.json` `request_duration_s` | A, B, C | Wall-clock time of the single request only. |
| Tokens and cost | `run.json` `usage`, as returned | A, B, C | The `cost` value has no documented unit; it is reported without one. |
| Exact quote match | `citation-check.json` (B), reviewer quote match (C) | B, C | Shows that quoted text appears at the cited lines, not that it supports the claim. A has no structured citations. |
| Review coverage | `review.json` and `run.json` coverage | C | Fields reviewed versus unresolved. |
| Diagnostic correctness | the five scoring rules, scored by hand | M, A, B, C | 0–5 per run, plus the severe-claim count. |

These measures are never combined into one number.

## Manual baseline status

- **Case `qutebrowser-21b426b6`: missing.**
  - `data/raw/manual-002-notes.md` contains a fictional worked example (`demo-csv-export-001`), not findings about this case.
  - Active time: unmeasured. Prior familiarity: not reported.
  - The file is preserved byte-for-byte, with SHA-256 `52c5c1e77abfe88211a2e7f7c2592c179aff58397eb267235030b444240d1dd7`.
  - It is excluded from every model input; preflight checks for its lines.
- **Case `tkem-cachetools-159`:** no manual session was planned.

## Commands

The setup for both cases is the same. `<case>` is `qutebrowser-21b426b6` or `tkem-cachetools-159`.

```bash
# Credentials stay in the local .env; nothing prints the key.
set -a && . ./.env && set +a
export CS2680_BASE_URL=https://api.cs2680.com/v1 AGENT_DIAGNOSIS_MODEL=expert \
  AGENT_DIAGNOSIS_MAX_PROMPT_CHARS=300000 AGENT_DIAGNOSIS_MAX_OUTPUT_TOKENS=8192 \
  AGENT_DIAGNOSIS_REQUEST_BUDGET=<authorized total>
C=data/raw/eval/<case>
P="--forbid-strings-file $C/forbidden-strings.json --forbid-file data/raw/manual-002-notes.md \
   --forbid-file ../assignments/assignment2/writeup.md"
```

Workflow A, the direct answer:

```bash
python3 -m agent_diagnosis direct $C/index.json --output-dir $C/direct-expert-t1 --dry-run
python3 -m agent_diagnosis preflight $C/direct-expert-t1/request.json $C/index.json $P \
  -o $C/direct-expert-t1/preflight.json
python3 -m agent_diagnosis direct $C/index.json --output-dir $C/direct-expert-t1
```

Workflow B, the project diagnosis:

```bash
python3 -m agent_diagnosis diagnose $C/index.json --output-dir $C/diagnose-expert-t1 --dry-run
python3 -m agent_diagnosis preflight $C/diagnose-expert-t1/request.json $C/index.json $P \
  -o $C/diagnose-expert-t1/preflight.json
python3 -m agent_diagnosis diagnose $C/index.json --output-dir $C/diagnose-expert-t1
```

Workflow C, the review, which reuses B's diagnosis:

```bash
python3 -m agent_diagnosis review $C/index.json $C/diagnose-expert-t1 \
  --output-dir $C/review-expert-t1 --dry-run
python3 -m agent_diagnosis preflight $C/review-expert-t1/request.json $C/index.json $P \
  -o $C/review-expert-t1/preflight.json
python3 -m agent_diagnosis review $C/index.json $C/diagnose-expert-t1 \
  --output-dir $C/review-expert-t1
```

`preflight` checks the following and exits non-zero if any fails:
- the framed files equal the index;
- the evidence appears verbatim exactly once;
- none of the forbidden strings appears outside the case's own files: other task IDs, repo names, commit prefixes, notes and reference labels;
- no line of the notes file or the Assignment 2 writeup appears;
- the API key is absent.

## Budget

| Item | Requests |
|---|---|
| Already used (development, ledger lines 1–4) | 4 |
| A, direct: 1 per case × 2 cases | 2 |
| B, diagnose: 1 per case × 2 cases | 2 |
| C, review of B's diagnosis: 1 per case × 2 cases | 2 |
| **New total budget for this pilot** | **10** |

E would need its own budget, because it depends on that product's provider. Repeated trials (3 per case and workflow) would add 12 more requests.

## Reporting

- **Per-case table:** each workflow's score per rule, severe unsupported claims, quote match, review coverage, API latency, tokens, and the reported cost value. Human time appears only where it was actually recorded.
- **Results are not pooled** into accuracy rates.
- **Labels:** AI-assisted analysis is labeled as such. The human's notes and time are reproduced exactly as recorded.

## Deviations

Recorded 2026-12-02, after the pilot runs:

- **None in procedure.** All six requests followed the order and preflight steps above.
- **Failed review.** The cachetools review returned invalid JSON. It was recorded as a failed run and, as this protocol requires, was not retried.
- **Manual baseline.** The worksheet contained a fictional example, so the manual baseline is recorded as missing.
- **Scoring convention applied.** A material claim cited to lines that contradict it does not earn R4.
