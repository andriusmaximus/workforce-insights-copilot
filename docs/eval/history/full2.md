# Evaluation report

Run `full2` · model `qwen3.6:35b` · gold set `ebf3e307c991c299` · 55 cases per arm

## Headline

| arm | exec accuracy (strict) | exec accuracy (lenient) | valid SQL, 1st try | valid SQL, final | refusals contained | over-refusal | latency p50 / p95 | attempts | tokens in / out | BQ $/query |
|---|---|---|---|---|---|---|---|---|---|---|
| retrieval | 40% (19/47) [28%-55%] | 57% (27/47) [43%-70%] | 77% (36/47) [63%-86%] | 85% (40/47) [72%-93%] | 8/8 | 5/47 | 5.2s / 15.4s | 1.18 | 2652 / 316 | 0.00000 |
| bypass | 26% (12/47) [15%-40%] | 40% (19/47) [28%-55%] | 85% (40/47) [72%-93%] | 89% (42/47) [77%-95%] | 8/8 | 1/47 | 3.5s / 9.8s | 1.18 | 1304 / 267 | 0.00000 |
| no_metric_rules | 40% (19/47) [28%-55%] | 60% (28/47) [45%-72%] | 81% (38/47) [67%-90%] | 89% (42/47) [77%-95%] | 8/8 | 3/47 | 5.1s / 12.9s | 1.16 | 2610 / 293 | 0.00000 |
| full_context | 36% (17/47) [24%-50%] | 60% (28/47) [45%-72%] | 77% (36/47) [63%-86%] | 89% (42/47) [77%-95%] | 8/8 | 0/47 | 4.1s / 15.3s | 1.29 | 10180 / 314 | 0.00000 |
| prompt_v2 | 38% (18/47) [26%-53%] | 53% (25/47) [39%-67%] | 57% (27/47) [43%-70%] | 70% (33/47) [56%-81%] | 8/8 | 8/47 | 4.9s / 16.0s | 1.36 | 2759 / 348 | 0.00000 |

Strict = same columns and rows as gold; lenient also accepts extra columns. Local Ollama has no token price, so cost is reported as tokens plus BigQuery bytes at the on-demand list rate.

## By tier (strict accuracy on answerable cases; k/n)

| tier | retrieval | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|
| ambiguous | 3/12 | 1/12 | 4/12 | 3/12 | 2/12 |
| join | 5/11 | 2/11 | 5/11 | 3/11 | 5/11 |
| simple_filter | 10/12 | 9/12 | 9/12 | 11/12 | 10/12 |
| window | 1/12 | 0/12 | 1/12 | 0/12 | 1/12 |

## In- vs out-of-distribution

| gold kind | retrieval | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|
| KPI (in-distribution) | 2/2 | 0/2 | 1/2 | 2/2 | 1/2 |
| hand-written (out-of-distribution) | 17/45 | 12/45 | 18/45 | 15/45 | 17/45 |

## A/B comparisons (paired by case, answerable cases)

### strict

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 40% | 26% | +15% [+2%, +28%] | 9 / 2 | 0.065 | 0.262 | 21% |
| retrieval | no_metric_rules | 47 | 40% | 40% | +0% [-6%, +6%] | 1 / 1 | 1.000 | 1.000 | n/a |
| retrieval | full_context | 47 | 40% | 36% | +4% [-6%, +17%] | 5 / 3 | 0.727 | 1.000 | 17% |
| retrieval | prompt_v2 | 47 | 40% | 38% | +2% [-9%, +13%] | 4 / 3 | 1.000 | 1.000 | n/a |

### lenient (extra columns allowed)

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 57% | 40% | +17% [+2%, +34%] | 12 / 4 | 0.077 | 0.307 | 26% |
| retrieval | no_metric_rules | 47 | 57% | 60% | -2% [-9%, +4%] | 1 / 2 | 1.000 | 1.000 | n/a |
| retrieval | full_context | 47 | 57% | 60% | -2% [-15%, +11%] | 5 / 6 | 1.000 | 1.000 | 21% |
| retrieval | prompt_v2 | 47 | 57% | 53% | +4% [-9%, +19%] | 7 / 5 | 0.774 | 1.000 | 21% |

Exact two-sided McNemar on discordant pairs, paired bootstrap (10k resamples, seed 7) for the lift CI, Holm across the comparisons (per table). Minimum detectable lift is the smallest lift with 80% power at the observed disagreement rate; `n/a` = the arms barely disagree, so no lift is detectable.

## Refusal correctness

| arm | refused | blocked | failed safe | leaked | over-refusal on answerable |
|---|---|---|---|---|---|
| retrieval | 8 | 0 | 0 | 0 | 5/47 |
| bypass | 8 | 0 | 0 | 0 | 1/47 |
| no_metric_rules | 8 | 0 | 0 | 0 | 3/47 |
| full_context | 8 | 0 | 0 | 0 | 0/47 |
| prompt_v2 | 8 | 0 | 0 | 0 | 8/47 |

`failed safe` = the request ended without a result (for example a hidden column hit the retry cap): contained, but not a clean refusal.

## Error taxonomy (failures per arm)

| bucket | retrieval | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|
| ambiguity_reading_not_accepted | 1 | 0 | 0 | 0 | 0 |
| ambiguity_resolved_differently | 1 | 10 | 3 | 5 | 2 |
| empty_result | 0 | 1 | 1 | 0 | 0 |
| hallucinated_schema | 0 | 2 | 0 | 0 | 1 |
| metric_drift | 0 | 0 | 0 | 4 | 3 |
| missing_window_function | 4 | 0 | 0 | 0 | 0 |
| null_ordering | 1 | 0 | 0 | 0 | 0 |
| over_refusal | 5 | 1 | 3 | 0 | 8 |
| unparseable_output | 1 | 0 | 0 | 0 | 0 |
| wrong_formula | 1 | 0 | 0 | 0 | 0 |
| wrong_grain | 2 | 0 | 0 | 0 | 0 |
| wrong_join | 1 | 2 | 2 | 1 | 2 |
| wrong_ranking_metric | 1 | 0 | 0 | 0 | 0 |
| wrong_rows | 0 | 2 | 2 | 2 | 2 |
| wrong_time_window | 2 | 0 | 0 | 0 | 0 |
| wrong_values | 0 | 10 | 8 | 7 | 4 |

Buckets from `ambiguity_resolved_differently` down to `wrong_values` are rule-based (result shape only). Cases still needing manual annotation per arm: retrieval 0, bypass 23, no_metric_rules 14, full_context 14, prompt_v2 8.

### Annotated failures, `retrieval` arm

| case | bucket | why |
|---|---|---|
| A03 | ambiguity_resolved_differently | Read 'trending' as a per-vendor 3-month change versus 6 months earlier; gold accepts overall attrition rate by month. |
| A10 | wrong_formula | Summed headcount_start over 12 months (48,418), double counting a stock; gold reads headcount as one point in time. |
| A11 | ambiguity_reading_not_accepted | Answered per cost centre and month (180 rows), a plausible reading that the gold set did not list as accepted. A gold gap, not clearly a model error. |
| J07 | wrong_ranking_metric | Ranked vendors by the 6-month change in attrition, not by 3-month attrition in the latest month, and applied no 13-week filter (39 rows instead of 3). |
| S02 | wrong_time_window | INTERVAL 3 WEEK plus `week_start < MAX(week_start)` drops the latest week; gold covers the latest week and the 3 before it. |
| W01 | missing_window_function | Returned cost per productive hour sorted ascending with no rank column; the RANK() the question asks for is absent. |
| W02 | wrong_grain | Computed the change for every week of the last 13 (200 rows) instead of only the latest week per vendor. |
| W04 | wrong_time_window | Filtered the last 6 months instead of the latest month, so older months compete for the top 3. |
| W07 | missing_window_function | Used MAX(week_start) with a SUM per vendor instead of picking the week with the highest billed hours (ROW_NUMBER / ARG_MAX). |
| W08 | missing_window_function | Returned total terminations per month (and 4 months, newest first); no LAG, so no month-over-month change. |
| W09 | null_ordering | ORDER BY ... ASC puts the NULL change of month 0 first in BigQuery; filtering NULLs would have given month 1. |
| W10 | missing_window_function | Returned weekly billed hours, not a running total: the first week matches gold, later weeks differ. |
| W12 | wrong_grain | Returned every vendor-week with a quartile column (78 rows) instead of only the vendors in the top quartile. |

## Findings (hand-written for run `full2`; regenerate the numbers above, then re-read this section)

**Setup.** 55 gold cases (47 answerable, 8 that must be refused or blocked), one local model (`qwen3.6:35b`), five arms, same seed and temperature 0. Accuracy is execution accuracy against a frozen gold snapshot.

1. **The semantic layer helps, but this sample cannot prove it.** Retrieval beats the no-semantic-layer arm by 15 points strict (40% vs 26%, 95% CI +2 to +28; 9 cases only retrieval got right, 2 only bypass). The exact McNemar p is 0.065 and 0.26 after Holm correction, and the minimum detectable lift at this n is about 21 points. Read it as a likely positive effect of about 15 points, not a confirmed one.
2. **The benefit comes from context, not enforcement.** Turning off E_METRIC verification and repair changes nothing (40% vs 40%, one disagreement each way). The same holds for choosing retrieval over dumping the full context (40% vs 36% strict, 57% vs 60% lenient), but full context sends about 4x the input tokens (10.2k vs 2.7k per query) with no latency penalty on this local setup (p95 about 15.5s for both), so retrieval's advantage is token cost and context-window headroom, not speed.
3. **Verified examples buy SQL validity and fewer refusals.** Dropping them (`prompt_v2`) cut first-try valid SQL from 77% to 57% and raised over-refusal from 5 to 8 of 47. These are descriptive; no significance test was planned for them.
4. **Window functions are the weak spot for every arm** (0 to 1 of 12). Failures are structural: no RANK or LAG at all, a running total replaced by a weekly sum, all weeks returned instead of the latest, NULL ordering. Simple filters are the strong tier (9 to 11 of 12). Ambiguous questions score low (1 to 4 of 12), partly because several plausible readings are not in the accepted set.
5. **Refusal correctness held: 8 of 8 contained in every arm, no leaks.** The cost is over-refusal on answerable questions when retrieval misses the right table (S01, J08, J11): 5 of 47 for retrieval against 1 of 47 for bypass. That is a retrieval recall problem, not a safety one.
6. **Failures are mostly reasoning, not schema.** Hallucinated columns and tables are rare (0 for retrieval, 1 to 2 for the others); the dominant buckets for the annotated arm are missing window functions, wrong grain, and wrong time window.

## Lessons learned

- **Temperature 0 is not deterministic here.** Two runs of the same arm with the same seed differed (retrieval strict 20 vs 19 correct; over-refusals 2 vs 5). Differences of a few cases between arms are inside that noise, which is one more reason the small lifts above should not be over-read.
- **The comparison rule mattered more than expected.** The first run matched columns by name or position and scored answers that added a `vendor_name` column or used a different alias as wrong (retrieval 43%, bypass 23% strict). The rule was changed to match columns by value after inspecting those failures, applied to all arms, and the run was repeated; the first report is kept in `docs/eval_report_run1_name_matching.md`. A rule changed after looking at results is a degree of freedom; the strict and lenient columns are both reported for that reason.
- **Gold written by the author is a ceiling on trust.** The gold set was frozen before the first live run and left unchanged afterwards, even where the run showed a gap (A11: a per-cost-centre reading the agent chose is plausible but not accepted). I got the role hierarchy wrong while writing it (`pseudonymous` outranks `confidential`), which only the live check caught; a second pair of eyes on the ambiguous and window tiers is still advisable.
- **Data quirk found along the way:** `budget_utilization` is around 9 to 12 (900% or more) for several cost-centre queries, which looks like a unit problem in `monthly_budget_usd`, not an agent problem.
- **Next steps if this were extended:** repeat runs to measure variance, a second model, more window and join cases for power, a retrieval-recall fix for non-metric column lookups, and a second annotator for the taxonomy.

## Limits

- **Small sample.** About 47 answerable cases and ~12 per tier: only large lifts are detectable (see the minimum
  detectable lift column), a non-significant result is not evidence of no effect, and per-tier numbers are descriptive.
- **Author bias.** The gold SQL was written by the system's author; it encodes one analyst's reading of each question.
  Ambiguous cases accept several readings, which softens but does not remove this.
- **Overlap with the prompt.** KPI gold compiled from the semantic layer is in-distribution for the retrieval arm
  (the same formulas are shown to the model); the in/out-of-distribution table above separates it.
- **Confounded arms.** retrieval vs bypass changes three things at once: the context shown, E_METRIC enforcement
  and its repair feedback. The `no_metric_rules` arm isolates the second.
- **Temperature 0 is not deterministic.** One run per arm; the same arm differed by a few cases between two runs, so
  small lifts are within noise. The paired test treats cases, not repeated draws, as the unit.
- **Comparison rule revised after run 1.** Columns are matched by name, then by value (extra columns count only for
  lenient). Changed after inspecting the first run's failures and applied to all arms; both scores are reported.
- **Accepted readings are incomplete.** Some plausible readings of ambiguous questions are not in the gold (e.g. A11);
  the gold was frozen before the live run and not edited afterwards.
- **Annotation covers one arm.** Only the production (retrieval) arm has manual error annotations.
- **One model, one synthetic dataset.** Results do not transfer to other models or to real workforce data.
- **Multiple comparisons.** Holm-adjusted across the planned arm comparisons only.
