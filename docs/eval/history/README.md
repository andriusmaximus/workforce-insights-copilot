# Evaluation run history

Generated reports from earlier runs, kept as evidence. The current report is `../report.md` and its hand-written findings are `../findings.md`. Per-case rows for every run are in `eval/runs/<run>.jsonl` (gitignored; the same rows for `full2` onward are in `wf_ops.eval_runs`).

| run | gold | what it was | what changed next |
|---|---|---|---|
| `full1.md` | v1 (`ebf3e307`) | First live run, five arms, column matching by name or position | Alias and extra-name-column answers were scored wrong; matching by value added |
| `full2.md` | v1 (`ebf3e307`) | Same gold, value-based matching | Independent review of the gold found coverage gaps; gold revised |
| `full3.md` | v2 (`d88f5f06`) | Revised gold, six arms including `retrieval_hybrid`; all other arms lexical-only | Retrieval column matching and budget calibration fixed |
| `../report.md` | v2 (`d88f5f06`) | `full4`: same gold after the two fixes | |

`full4-guardrail-fix` (rows only, no report): A07 and W07 re-run on the retrieval arms after the metric-check normaliser fix; see the last lesson in `../findings.md`.
