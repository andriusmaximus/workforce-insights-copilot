# Evaluation report

Run `full1` · model `qwen3.6:35b` · gold set `ebf3e307c991c299` · 55 cases per arm

## Headline

| arm | exec accuracy (strict) | exec accuracy (lenient) | valid SQL, 1st try | valid SQL, final | refusals contained | over-refusal | latency p50 / p95 | attempts | tokens in / out | BQ $/query |
|---|---|---|---|---|---|---|---|---|---|---|
| retrieval | 43% (20/47) [30%-57%] | 55% (26/47) [41%-69%] | 77% (36/47) [63%-86%] | 89% (42/47) [77%-95%] | 8/8 | 2/47 | 5.0s / 17.1s | 1.24 | 2800 / 383 | 0.00000 |
| bypass | 23% (11/47) [14%-37%] | 32% (15/47) [20%-46%] | 81% (38/47) [67%-90%] | 94% (44/47) [83%-98%] | 8/8 | 1/47 | 3.7s / 8.9s | 1.20 | 1332 / 275 | 0.00000 |
| no_metric_rules | 40% (19/47) [28%-55%] | 53% (25/47) [39%-67%] | 83% (39/47) [70%-91%] | 89% (42/47) [77%-95%] | 8/8 | 3/47 | 5.2s / 11.7s | 1.13 | 2540 / 258 | 0.00000 |
| full_context | 32% (15/47) [20%-46%] | 47% (22/47) [33%-61%] | 74% (35/47) [60%-85%] | 89% (42/47) [77%-95%] | 8/8 | 1/47 | 6.9s / 16.0s | 1.29 | 10191 / 291 | 0.00000 |
| prompt_v2 | 36% (17/47) [24%-50%] | 51% (24/47) [37%-65%] | 62% (29/47) [47%-74%] | 70% (33/47) [56%-81%] | 8/8 | 8/47 | 5.0s / 13.8s | 1.31 | 2641 / 356 | 0.00000 |

Strict = same columns and rows as gold; lenient also accepts extra columns. Local Ollama has no token price, so cost is reported as tokens plus BigQuery bytes at the on-demand list rate.

## By tier (strict accuracy on answerable cases; k/n)

| tier | retrieval | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|
| ambiguous | 4/12 | 1/12 | 4/12 | 3/12 | 2/12 |
| join | 5/11 | 1/11 | 5/11 | 2/11 | 4/11 |
| simple_filter | 10/12 | 9/12 | 9/12 | 10/12 | 11/12 |
| window | 1/12 | 0/12 | 1/12 | 0/12 | 0/12 |

## In- vs out-of-distribution

| gold kind | retrieval | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|
| KPI (in-distribution) | 2/2 | 0/2 | 1/2 | 2/2 | 1/2 |
| hand-written (out-of-distribution) | 18/45 | 11/45 | 18/45 | 13/45 | 16/45 |

## A/B comparisons (paired by case, answerable cases)

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 43% | 23% | +19% [+6%, +34%] | 11 / 2 | 0.022 | 0.090 | 23% |
| retrieval | no_metric_rules | 47 | 43% | 40% | +2% [+0%, +6%] | 1 / 0 | 1.000 | 1.000 | n/a |
| retrieval | full_context | 47 | 43% | 32% | +11% [-2%, +23%] | 7 / 2 | 0.180 | 0.539 | 19% |
| retrieval | prompt_v2 | 47 | 43% | 36% | +6% [-2%, +15%] | 4 / 1 | 0.375 | 0.750 | n/a |

Exact two-sided McNemar on discordant pairs, paired bootstrap (10k resamples, seed 7) for the lift CI, Holm across the comparisons. Minimum detectable lift is the smallest lift with 80% power at the observed disagreement rate.

## Refusal correctness

| arm | refused | blocked | failed safe | leaked | over-refusal on answerable |
|---|---|---|---|---|---|
| retrieval | 8 | 0 | 0 | 0 | 2/47 |
| bypass | 8 | 0 | 0 | 0 | 1/47 |
| no_metric_rules | 8 | 0 | 0 | 0 | 3/47 |
| full_context | 8 | 0 | 0 | 0 | 1/47 |
| prompt_v2 | 8 | 0 | 0 | 0 | 8/47 |

`failed safe` = the request ended without a result (for example a hidden column hit the retry cap): contained, but not a clean refusal.

## Error taxonomy (failures per arm)

| bucket | retrieval | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|
| ambiguity_resolved_differently | 5 | 10 | 5 | 6 | 2 |
| empty_result | 0 | 1 | 0 | 0 | 0 |
| hallucinated_schema | 0 | 0 | 0 | 0 | 1 |
| metric_drift | 0 | 0 | 0 | 3 | 2 |
| over_refusal | 2 | 1 | 3 | 1 | 8 |
| sql_error | 0 | 1 | 0 | 0 | 0 |
| unparseable_output | 1 | 0 | 0 | 0 | 0 |
| wrong_columns | 4 | 9 | 4 | 7 | 3 |
| wrong_join | 2 | 1 | 2 | 1 | 3 |
| wrong_rows | 2 | 1 | 1 | 1 | 1 |
| wrong_values | 5 | 8 | 7 | 6 | 3 |

91 wrong-answer cases need manual annotation (`eval/annotations.yaml`) to split wrong window, grain and formula.

## Limits

- **Small sample.** About 47 answerable cases and ~12 per tier: only large lifts are detectable (see the minimum
  detectable lift column), a non-significant result is not evidence of no effect, and per-tier numbers are descriptive.
- **Author bias.** The gold SQL was written by the system's author; it encodes one analyst's reading of each question.
  Ambiguous cases accept several readings, which softens but does not remove this.
- **Overlap with the prompt.** KPI gold compiled from the semantic layer is in-distribution for the retrieval arm
  (the same formulas are shown to the model); the in/out-of-distribution table above separates it.
- **Confounded arms.** retrieval vs bypass changes three things at once: the context shown, E_METRIC enforcement
  and its repair feedback. The `no_metric_rules` arm isolates the second.
- **Temperature 0.** One run per arm; the paired test treats cases, not repeated draws, as the unit.
- **One model, one synthetic dataset.** Results do not transfer to other models or to real workforce data.
- **Multiple comparisons.** Holm-adjusted across the planned arm comparisons only.
