<!--
DRAFT for review. Not published, not committed.
Audit links: links into ../data/raw/ point to local, git-ignored run outputs. They will not work for
anyone else and must be removed or replaced before publishing. Line numbers refer to the case evidence
files listed in data/raw/eval/<case>/index.json. Every number comes from docs/PILOT_RESULTS.md.
-->

# Exact quotes, backwards conclusions: checking AI diagnoses of coding-agent failures

A coding agent finished a qutebrowser task, ran the repository's tests, saw them all pass, and declared itself done. The evaluation then failed it on one test. I asked a frontier model to explain why. It gave a confident, well-cited answer that had expected and actual swapped.

This post is about that example, a second case like it, and what my tool's two safety nets caught. The first net checks that every citation quotes the evidence exactly. The second is an AI review of the diagnosis. Neither caught the swap in a way that would have stopped a reader from believing it.

## The qutebrowser failure

The task changed qutebrowser's `Values` class to store scoped values in an `OrderedDict` called `_vmap` instead of a list called `_values`. The agent (Qwen3.6-35B-A3B in my Assignment 2 harness) made that change, but kept the object's `repr` printing the old keyword. Diff line 30:

```diff
+        return utils.get_repr(self, opt=self.opt, values=list(self._vmap.values()),
```

**The test the agent saw expected `values=`.** Early in the run, the agent read the repository's own `test_repr` (trajectory line 34, test file lines 68–69):

```python
    expected = ("qutebrowser.config.configutils.Values(opt={!r}, "
                "values=[ScopedValue(value='global value', pattern=None), "
```

That test passed in its last full run: 27 of 27 tests (trajectory line 134). Then it called `done` (lines 145–147).

**The held-out test expected `vmap=`.** The evaluation ran a different version of the test file, with 28 tests (`stdout.log` line 11). One failed, `test_repr` (lines 18 and 56). Here is the assertion, with long parts elided by me as `[…]`:

```text
47  tests/unit/config/test_configutils.py:76: in test_repr
48      assert repr(values) == expected
49  E   assert "[…]Values(opt=Option([…]), values=[ScopedValue(value='global value', pattern=None), […]])" == "[…]Values(opt=Option([…]), vmap=odict_values([ScopedValue(value='global value', pattern=None), […]]))"
50  E     - […] vmap=odict_values([ScopedValue(value='global value', pattern […]
52  E     + […] values=[ScopedValue(value='global value', pattern=None), Sco […]
```

Line 48 settles which side is which. The left operand is `repr(values)`, what the patch produced: `values=[…]`. The right operand is `expected`: `vmap=odict_values([…])`. pytest's diff agrees: `-` marks the expected text (line 50) and `+` the actual (line 52).

So the patch produced `values=`, the evaluation expected `vmap=`, and the agent's own copy of the test had expected `values=`. The agent didn't ignore a failing test. It passed the test it had, and the evaluation used a newer one. ([Full trace with line numbers](PILOT_RESULTS.md#case-1-qutebrowser-21b426b6).)

## How the model reversed it

I gave the model exactly those four files and nothing else: the trajectory, the patch, `output.json` and `stdout.log`. An offline preflight check confirmed that before each request. It produced three kinds of answers.

**A direct prompt** (a short plain request, no schema) said ([answer line 17](../data/raw/eval/qutebrowser-21b426b6/direct-expert-t1/answer.md)):

> The agent's patch changed the **attribute name** used in `__repr__` from `values` to `vmap`, which breaks a test that expects the internal structure to be exposed as `values`.

It then "quoted" the pytest diff with the `-` and `+` sides swapped (answer lines 20–21). Its line 24 says the patch passes `values=` and that the test expects `values=`, which would make the test pass.

**My structured diagnosis command** made the same mistake in a more official-looking format. Its `submitted_work_failure` finding says the repr "was altered to expose an internal `_vmap` dictionary". Its main explanation says the hidden test "assumes the internal attribute is named `_values`, not `_vmap`" ([diagnosis.json](../data/raw/eval/qutebrowser-21b426b6/diagnose-expert-t1/diagnosis.json)). Both get it backwards. The same paragraph then states the mismatch correctly, so it contradicts itself.

My guess at the cause: line 49 is a single 1,087-character line. To get it right you have to know that the left side of `assert repr(values) == expected` is the actual value, and that recent pytest marks expected text with `-`. The direct answer's swapped quote suggests the model read `-` as "old" and `+` as "new", the way you would read a code diff. That is a guess; the outputs don't show the model's reasoning.

## The tool, briefly

The project is a small Python CLI:

- `index` hashes every evidence file and numbers its lines.
- `diagnose` makes one model request and gets back JSON: outcome, sequence, explanation, alternatives, uncertainties and next checks. Every claim cites a file, a line range and an exact quote.
- `verify` checks each quote against the cited lines, character for character.
- `review` makes a second model request that judges each field of the diagnosis, again with cited quotes.
- `preflight` confirms offline that a prepared request contains only the case's files.

The bet was that exact citations would make diagnoses easy to audit, and that a review pass would catch reasoning errors.

## Two cases, three workflows

I ran this on two held-out failures from my Assignment 2 runs. One trial each, six requests in total, all with the course API's `expert` model ([request log and settings](PILOT_RESULTS.md#requests)).

Scores are out of 5, one point per rubric item: outcome, sequence, why the agent stopped versus why the work failed, cited support, and an alternative with a distinguishing check. **The scoring is AI-assisted:** Claude scored each answer against the evidence, and no person has checked the scores yet.

| Case | Workflow | Status | Quotes matched | Score (AI-assisted) | Errors shown from the evidence | API time |
|---|---|---|---|---|---|---|
| qutebrowser | Direct prompt | Complete | n/a (free text) | 2/5 | 2 | 14.0 s |
| qutebrowser | Diagnose | Complete; citation failures | 7/10 | 2/5 | 2 | 18.7 s |
| qutebrowser | Diagnose + review | Review complete; 19 of 25 fields unresolved | reviewer 5/10 | 2/5 | review caught 2 of 2, but left both unresolved; added 1 wrong challenge | 29.9 s for the review request; 48.6 s for both |
| cachetools | Direct prompt | Complete | n/a (free text) | 3/5 | 3 | 97.7 s |
| cachetools | Diagnose | Complete; citation failures | 3/8 | 1/5 | 5 | 19.0 s |
| cachetools | Diagnose + review | **Failed: invalid JSON** | n/a | not scored | none caught | 22.9 s for the review request; 42.0 s for both |

API time is the measured duration of each request. It is not how long a person would spend. ([Full table](PILOT_RESULTS.md#results).)

Every completed automated answer made at least one error that I can point to in the evidence.

The cachetools case (`tkem__cachetools-159`) went wrong the same way. The diagnosis said the patch "broke" `test_unhashable`. But that is a `fail_to_pass` test (`verify.log` line 9): it was expected to fail before any fix, and the patch didn't make it pass. The diagnosis also reported a "192 passed" run as the final state. That run was at iteration 32 (trajectory line 103), and a later full run failed 3 tests (line 142). The direct answer said the diff changed `keys.py`. The agent did edit `keys.py` during the run, but its last edit reverted the change (line 168), and the submitted diff touches only `__init__.py`. ([Cachetools errors](PILOT_RESULTS.md#case-2-tkem-cachetools-159).)

## What exact quote checking caught

Across the three structured outputs, 13 of 28 quotes failed. Every failure was formatting, not invented content ([breakdown](PILOT_RESULTS.md#what-the-pilot-shows-and-does-not-show)):

- 4 abbreviated with `...`
- 4 dropped or reordered JSON keys
- 2 joined two pretty-printed JSON lines into one
- 3 others: text joined from non-adjacent parts of a line, a truncated quote with a closing `"` added, and escaped `\n` written as real line breaks

Those flags fell on right and wrong claims alike. In qutebrowser, the checker flagged 6 of 14 claims. That included the two wrong fields, but only because they cited reformatted quotes, and correct fields were flagged for the same reason. Meanwhile the wrong explanation also cites `c10`, the diff line that keeps `values=`. That quote matched exactly, and the line it quotes contradicts the claim.

The synthetic demo below reproduces both effects. An abbreviated quote of a true fact is rejected, and an exact quote attached to a false claim is accepted.

So exact quoting buys something real but narrow. Every line a diagnosis cites provably exists, and a reader can jump straight to it. It can't tell you the claim follows from the line.

## What required reading the evidence in context

Most of the errors in the table needed one of these to spot. The exceptions are a self-contradiction and an "iteration limits" guess that the log's stop reason contradicts.

- **Which side of a comparison is which.** Left operand versus `expected`; pytest's `-` versus `+`.
- **Which version of the code produced a result.** A test run at iteration 32 says nothing about the patch submitted after iteration 54.
- **What the evaluation's categories mean.** A `fail_to_pass` test failing means the fix didn't work, not that the patch broke something.
- **Which version of a test ran.** The agent's 27-test file versus the evaluation's 28-test file.

None of these is a quoting problem. Each needs someone, or something, to hold two pieces of evidence side by side.

## What the review did, and what happened when it broke

On qutebrowser, the AI review read the diagnosis field by field and found both real errors. It marked them `partially_supported` with the right explanation ("`__repr__` used `values=` keyword instead of `vmap=`"). It also flagged the diagnosis's `high` confidence as unjustified.

But to back those verdicts it cited `r4`, a quote that abbreviated `stdout.log` lines 50–52 with `...`. That quote failed the same exact-match check, so my tool marked every one of those fields UNRESOLVED rather than accepting an unchecked verdict. The review also missed one unsupported claim ("the agent misunderstood the task scope"). And it called the two-test-versions explanation "speculation … without direct evidence", although trajectory line 34 and `stdout.log` line 49 show it directly ([review details](PILOT_RESULTS.md#c-ai-review-of-b)).

On cachetools, the review request finished normally (`finish_reason: stop`, 4,117 completion tokens), but its output wasn't valid JSON: "Invalid control character at (line 166, column 285)". The tool exited with code 3. It saved the raw response and printed the original diagnosis with all 26 fields marked **UNREVIEWED**. A missing review is never treated as approval. I didn't retry, because the run had used its six-request budget. So I'm reporting it as a failed run, which is what a user would have gotten.

That leaves the review step looking useful but fragile. When it works it finds real errors, but in this pilot its own citation formatting hid them. One run in two produced nothing usable.

## What this doesn't show

- **Human time was not measured.** The proposal's target, a 30% cut in human time to an accepted diagnosis, remains **untested**. Nothing here says the tool saves anyone time.
- **The scoring is AI-assisted** and not yet checked by a person.
- **Two cases, one trial each.** The score differences (2 vs. 2, 3 vs. 1) don't show that any workflow is better.
- **No existing observability tool was compared on these cases.** An earlier Phoenix pilot on a different development incident got as far as ingesting a converted trace. Its AI assistant was blocked because no model provider was configured, so automated diagnosis was never tested ([details](PILOT_RESULTS.md)).
- **I'm not an unexposed reader.** I worked with these tasks in Assignment 2, and every task ID appears in that session's logs.

## Manual diagnosis case

*Pending. This section will report a separate, timed manual diagnosis once I have my notes and measured time. Until then, no manual result or human-time figure is claimed anywhere in this post.*

## Try it

The demo runs offline on a small invented incident, labeled SYNTHETIC in every file:

```sh
python3 -m agent_diagnosis demo
```

It prints one citation that matches, one that is rejected because it abbreviates with `...`, and one that matches exactly while attached to a claim its own line contradicts. That third one is the lesson of this post in miniature: exact quotes make a diagnosis checkable, but someone still has to check it.
