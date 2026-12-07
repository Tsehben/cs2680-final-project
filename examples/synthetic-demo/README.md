# Synthetic demo (not real data)

Everything in this folder was invented to demonstrate the quote checker. No file here comes from a real agent run or evaluation.

```sh
python3 -m agent_diagnosis demo
```

The command indexes `incident/` in memory, checks the three citations in `citations.json`, and prints each result. It runs offline, makes no API request, and writes no files.

- `c1` quotes line 5 exactly: **match**.
- `c2` states the same fact but abbreviates lines 6–7 with `...`: **rejected** (`quote_not_found`). The pilot's citation failures looked like this.
- `c3` quotes line 5 exactly but attaches a claim that the line contradicts: **match**. Quote match checks the quote, not the claim; catching this needs a reader.
