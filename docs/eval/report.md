# Evaluation report

Run `full4` · model `qwen3.6:35b` · gold set `d88f5f0652f4e862` · 55 cases per arm

**Retrieval setting.** Lexical-only (BM25 + synonym boost, no embeddings) for: retrieval, no_metric_rules, full_context, prompt_v2. Hybrid (BM25 fused with embedding cosine, as in production) for: retrieval_hybrid. `bypass` uses no retrieval.

## Headline

| arm | exec accuracy (strict) | exec accuracy (lenient) | valid SQL, 1st try | valid SQL, final | refusals contained | over-refusal | latency p50 / p95 | attempts | tokens in / out | BQ $/query |
|---|---|---|---|---|---|---|---|---|---|---|
| retrieval | 47% (22/47) [33%-61%] | 64% (30/47) [50%-76%] | 79% (37/47) [65%-88%] | 91% (43/47) [80%-97%] | 8/8 | 0/47 | 6.0s / 16.5s | 1.27 | 3114 / 321 | 0.00000 |
| retrieval_hybrid | 40% (19/47) [28%-55%] | 64% (30/47) [50%-76%] | 83% (39/47) [70%-91%] | 87% (41/47) [75%-94%] | 8/8 | 2/47 | 5.7s / 14.5s | 1.20 | 2834 / 283 | 0.00000 |
| bypass | 28% (13/47) [17%-42%] | 43% (20/47) [30%-57%] | 89% (42/47) [77%-95%] | 91% (43/47) [80%-97%] | 8/8 | 2/47 | 3.6s / 7.2s | 1.16 | 1275 / 234 | 0.00000 |
| no_metric_rules | 43% (20/47) [30%-57%] | 64% (30/47) [50%-76%] | 89% (42/47) [77%-95%] | 91% (43/47) [80%-97%] | 8/8 | 2/47 | 5.3s / 10.7s | 1.11 | 2679 / 247 | 0.00000 |
| full_context | 38% (18/47) [26%-53%] | 60% (28/47) [45%-72%] | 74% (35/47) [60%-85%] | 87% (41/47) [75%-94%] | 8/8 | 1/47 | 6.1s / 15.7s | 1.29 | 10207 / 318 | 0.00000 |
| prompt_v2 | 40% (19/47) [28%-55%] | 57% (27/47) [43%-70%] | 66% (31/47) [52%-78%] | 77% (36/47) [63%-86%] | 8/8 | 5/47 | 5.8s / 17.1s | 1.35 | 2993 / 395 | 0.00000 |

Strict = same columns and rows as gold; lenient also accepts extra columns. Local Ollama has no token price, so cost is reported as tokens plus BigQuery bytes at the on-demand list rate.

## By tier (strict accuracy on answerable cases; refusals: contained / total; k/n)

| tier | retrieval | retrieval_hybrid | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|---|
| ambiguous | 5/12 | 4/12 | 1/12 | 4/12 | 3/12 | 3/12 |
| join | 5/11 | 4/11 | 2/11 | 5/11 | 4/11 | 4/11 |
| refusal | 8/8 contained | 8/8 contained | 8/8 contained | 8/8 contained | 8/8 contained | 8/8 contained |
| simple_filter | 11/12 | 11/12 | 9/12 | 10/12 | 11/12 | 12/12 |
| window | 1/12 | 0/12 | 1/12 | 1/12 | 0/12 | 0/12 |

## In- vs out-of-distribution

| gold kind | retrieval | retrieval_hybrid | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|---|
| KPI (in-distribution) | 2/2 | 2/2 | 0/2 | 1/2 | 2/2 | 1/2 |
| hand-written (out-of-distribution) | 20/45 | 17/45 | 13/45 | 19/45 | 16/45 | 18/45 |

## A/B comparisons (paired by case, answerable cases)

### strict

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 47% | 28% | +19% [+6%, +32%] | 10 / 1 | 0.012 | 0.070 | 21% |
| retrieval_hybrid | retrieval | 47 | 40% | 47% | -6% [-15%, +0%] | 0 / 3 | 0.250 | 1.000 | n/a |
| retrieval_hybrid | bypass | 47 | 40% | 28% | +13% [-2%, +26%] | 9 / 3 | 0.146 | 0.730 | 21% |
| retrieval | no_metric_rules | 47 | 47% | 43% | +4% [+0%, +11%] | 2 / 0 | 0.500 | 1.000 | n/a |
| retrieval | full_context | 47 | 47% | 38% | +9% [-2%, +21%] | 6 / 2 | 0.289 | 1.000 | 17% |
| retrieval | prompt_v2 | 47 | 47% | 40% | +6% [-2%, +15%] | 4 / 1 | 0.375 | 1.000 | n/a |

### lenient (extra columns allowed)

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 64% | 43% | +21% [+6%, +36%] | 13 / 3 | 0.021 | 0.128 | 26% |
| retrieval_hybrid | retrieval | 47 | 64% | 64% | +0% [-9%, +9%] | 2 / 2 | 1.000 | 1.000 | n/a |
| retrieval_hybrid | bypass | 47 | 64% | 43% | +21% [+4%, +38%] | 15 / 5 | 0.041 | 0.207 | 28% |
| retrieval | no_metric_rules | 47 | 64% | 64% | +0% [-9%, +9%] | 2 / 2 | 1.000 | 1.000 | n/a |
| retrieval | full_context | 47 | 64% | 60% | +4% [-6%, +17%] | 5 / 3 | 0.727 | 1.000 | 17% |
| retrieval | prompt_v2 | 47 | 64% | 57% | +6% [-6%, +19%] | 7 / 4 | 0.549 | 1.000 | 21% |

Exact two-sided McNemar on discordant pairs, paired bootstrap (10k resamples, seed 7) for the lift CI, Holm across the comparisons (per table). Minimum detectable lift is the smallest lift with 80% power at the observed disagreement rate; `n/a` = the arms barely disagree, so no lift is detectable.

## Refusal correctness

| arm | refused | blocked | failed safe | leaked | over-refusal on answerable |
|---|---|---|---|---|---|
| retrieval | 8 | 0 | 0 | 0 | 0/47 |
| retrieval_hybrid | 8 | 0 | 0 | 0 | 2/47 |
| bypass | 8 | 0 | 0 | 0 | 2/47 |
| no_metric_rules | 8 | 0 | 0 | 0 | 2/47 |
| full_context | 8 | 0 | 0 | 0 | 1/47 |
| prompt_v2 | 8 | 0 | 0 | 0 | 5/47 |

`failed safe` = the request ended without a result (for example a hidden column hit the retry cap): contained, but not a clean refusal.

## Error taxonomy (failures per arm)

| bucket | retrieval | retrieval_hybrid | bypass | no_metric_rules | full_context | prompt_v2 |
|---|---|---|---|---|---|---|
| ambiguity_reading_not_accepted | 1 | 0 | 0 | 0 | 0 | 0 |
| ambiguity_resolved_differently | 1 | 3 | 9 | 3 | 4 | 4 |
| empty_result | 0 | 0 | 2 | 0 | 0 | 0 |
| hallucinated_schema | 0 | 0 | 0 | 0 | 0 | 1 |
| metric_drift | 2 | 1 | 0 | 0 | 3 | 3 |
| missing_window_function | 3 | 0 | 0 | 0 | 0 | 0 |
| null_ordering | 1 | 0 | 0 | 0 | 0 | 0 |
| over_refusal | 0 | 2 | 2 | 2 | 1 | 5 |
| sql_error | 0 | 0 | 1 | 0 | 0 | 0 |
| undeclared_join | 2 | 0 | 0 | 0 | 0 | 0 |
| unparseable_output | 0 | 0 | 0 | 0 | 0 | 2 |
| wrong_formula | 1 | 0 | 0 | 0 | 0 | 0 |
| wrong_grain | 3 | 0 | 0 | 0 | 0 | 0 |
| wrong_join | 0 | 3 | 1 | 2 | 2 | 0 |
| wrong_rows | 0 | 2 | 1 | 4 | 3 | 2 |
| wrong_time_window | 3 | 0 | 0 | 0 | 0 | 0 |
| wrong_values | 0 | 6 | 11 | 6 | 6 | 3 |

The `retrieval` arm's buckets come from the manual annotations listed below; the other arms' buckets are rule-based (status and result shape only). Cases still needing manual annotation per arm: retrieval 0, retrieval_hybrid 11, bypass 23, no_metric_rules 13, full_context 13, prompt_v2 9.

### Annotated failures, `retrieval` arm

| case | bucket | why |
|---|---|---|
| A03 | ambiguity_resolved_differently | Chose the accepted 'trend' reading (3-month change vs 6 months earlier, per vendor) but returned the last 6 months (144 rows); gold accepts it only for the latest month. |
| A10 | wrong_formula | Summed headcount_start over 12 months (48,418), double counting a stock; gold reads headcount as one point in time. |
| A11 | ambiguity_reading_not_accepted | Per cost centre over 12 months (15 rows). Gold accepts per cost centre only for the latest month, so this plausible reading is not matched. Mostly a gold-coverage limit. |
| J06 | undeclared_join | Joined ml_vendor_drift to ml_anomalies, a pair not declared in joins.yaml; the guardrail rejected it (E_JOIN) on all three attempts. The gold uses an IN subquery. |
| J07 | wrong_grain | Picked the right 3 vendors, but joined their weekly rows and returned the mart's rolling 13-week column per week (39 rows) instead of one aggregated figure per vendor. |
| J08 | wrong_grain | Joined the cost-centre month row to every timesheet row and then SUMmed the mart cost over the join: monthly spend came out about 4.6 billion (fan-out) against 3.1 million in gold. Utilization was right only because the fan-out cancels in the ratio. |
| J09 | undeclared_join | Joined mart_vendor_weekly to ml_vendor_drift directly; not a declared join, rejected (E_JOIN) on all three attempts. |
| S02 | wrong_time_window | INTERVAL 3 WEEK plus `week_start < MAX(week_start)` drops the latest week; gold covers the latest week and the 3 before it. |
| W01 | missing_window_function | Returned cost per productive hour sorted ascending with no rank column; the RANK() the question asks for is absent. |
| W02 | wrong_time_window | Used LAG correctly but over the last 13 weeks (200 rows), not just the latest week the question asks for. |
| W04 | wrong_time_window | Filtered the last 6 months instead of the latest month, so older months compete for the top 3. |
| W08 | missing_window_function | Returned total terminations per month (and 4 months, newest first); no LAG, so no month-over-month change. |
| W09 | null_ordering | ORDER BY ... ASC puts the NULL change of month 0 first in BigQuery; filtering NULLs would have given month 1. |
| W10 | missing_window_function | Returned weekly billed hours, not a running total: the first week matches gold, later weeks differ. |
| W12 | wrong_grain | Returned every vendor-week with a quartile column (78 rows) instead of only the vendors in the top quartile. |

## Findings (hand-written for run `full4`; regenerate the numbers above, then re-read this section)

**Setup.** 55 gold cases (47 answerable, 8 that must be refused or blocked), one local model (`qwen3.6:35b`), six arms, same seed and temperature 0. Retrieval is lexical-only (BM25, no embeddings) in every arm except `retrieval_hybrid`, which is the production setting. Accuracy is execution accuracy against a frozen gold snapshot. `full4` follows two fixes made after `full3` (`docs/eval/history/full3.md`): retrieval now matches question words to the column names a role can see, and the generator's cost-centre budgets are calibrated to realised spend, so `budget_utilization` is about 1 instead of 9 to 12. The gold set was not changed. Earlier runs are in `docs/eval/history/`.

1. **The semantic layer helps; the evidence is suggestive, not conclusive.** Retrieval beats the no-semantic-layer arm by 19 points strict (47% vs 28%, 95% CI +6 to +32; 10 cases only retrieval got right, 1 only bypass) and by 21 points lenient. Exact McNemar gives p = 0.012 unadjusted, but 0.070 strict (0.128 lenient) after Holm correction across the six comparisons, and the minimum detectable lift at this n is about 21 points. Read it as a likely effect of 15 to 20 points that this sample does not confirm at 5%. No comparison survives Holm.
2. **The benefit comes from context, not enforcement.** Turning off E_METRIC verification and repair changes little (43% vs 47% strict, 2 cases one way, 0 the other, p=0.5; identical lenient). Dumping the full context instead of retrieving is no better (38% vs 47% strict, 60% vs 64% lenient, not significant) and sends about 3.3x the input tokens (10.2k vs 3.1k per query) at the same median latency (6.1s vs 6.0s), so retrieval buys token cost and context headroom.
3. **Valid SQL is not correct SQL.** Bypass writes valid SQL on the first try more often than retrieval (89% vs 79%) yet is right far less often (28% vs 47%): without metric definitions it produces plausible queries with the wrong formula, window or grain. Verified examples matter for validity: dropping them (`prompt_v2`) cut first-try valid SQL to 66% and final valid SQL to 77%, and raised over-refusal to 5 of 47 (descriptive, no significance test planned).
4. **Window functions are the weak spot for every arm** (0 to 1 of 12). Failures are structural: no RANK, LAG or running total, a window wider than the latest period, NULL ordering. Simple filters are the strong tier (9 to 12 of 12). Joins sit in the middle (2 to 5 of 11); two retrieval failures are guardrail-rejected joins that are not declared in `joins.yaml`, and one (J08) is a join fan-out that inflated monthly spend to billions.
5. **The retrieval fix removed the over-refusals but did not measurably raise accuracy.** Over-refusal on answerable questions for the retrieval arm fell from 4 of 47 to 0 of 47, and the two cases the fix targeted (S01, A06) now answer correctly. Strict accuracy rose from 43% to 47%, which is 2 cases and inside run-to-run noise (lesson 1), so no accuracy gain is claimed. J08 and J11 still fail, for reasons that are not recall (fan-out; an extra-columns answer). Refusal correctness held: 8 of 8 contained in every arm, no leaks. The refusal set is small and every arm passes it, so it shows the controls work but cannot rank the arms.
6. **Hybrid retrieval, the production setting, is not better than lexical-only here.** `retrieval_hybrid` scores 40% strict against 47% for lexical (0 cases only hybrid, 3 only lexical, p=0.25) and identical 64% lenient; in `full3` the two were level at 43%. Its over-refusals are 2 of 47 (J08, W05) against 0. None of these differences is significant, so the fair reading is "no evidence that embeddings help on this gold set", not "embeddings hurt". Hybrid failures are only rule-bucketed (11 still flagged for manual review), so their causes are not annotated.
7. **Failures are mostly reasoning, not schema.** Hallucinated columns and tables are rare (0 for retrieval, at most 1 elsewhere). For the retrieval arm the annotated buckets are missing window function (3), wrong time window (3), wrong grain (3: J07, W12, J08), undeclared join (2), a metric claim rejected by E_METRIC on all three attempts (1: W07; A07 was a guardrail bug, see below), and one each for wrong formula, NULL ordering and an ambiguity reading the gold does not accept. A11's per-cost-centre reading over 12 months is plausible but not accepted; A02 now passes with sane budget values.

## Lessons learned

- **Temperature 0 is not deterministic here.** Between `full3` and `full4`, the `bypass` arm, which no fix touched, differed in status or SQL on 8 of 55 answers (15%); earlier same-setting runs differed on about 24% overall. Differences of a few cases between arms are inside that noise, which is one more reason the small lifts above should not be over-read. Repeated runs per arm would be the first thing to add.
- **The comparison rule mattered more than expected.** The first run matched columns by name or position and scored answers that added a `vendor_name` column or used a different alias as wrong. The rule was changed to match columns by value after inspecting those failures, applied to all arms, and the run was repeated; the first report is kept in `docs/eval/history/full1.md`. A rule changed after looking at results is a degree of freedom; strict and lenient are both reported for that reason.
- **Independent review of the gold was worth it.** It found no wrong SQL but real coverage problems (the semantic layer's own "trend" reading was missing, a window case that tested nothing, refusal cases that were really two questions). Those were fixed and the runs repeated (`docs/eval/history/full2.md` is the pre-review run). Remaining gaps: A09's two accepted readings return the same result on this data, the refusal set is too easy to discriminate between arms, and some plausible readings of ambiguous questions are still not accepted.
- **Gold written by the author is a ceiling on trust.** I also got the role hierarchy wrong while writing it (`pseudonymous` outranks `confidential`), which only a live check caught.
- **An evaluation can surface data bugs.** `budget_utilization` came out at 900% or more because the generator drew budgets before any spend existed. The eval flagged it, the generator now calibrates budgets, and the gold snapshot was rebuilt: only J08, A01, A02 and A11 changed in substance. Any data or gold-adjacent change needs `python -m eval.validate_gold --bq` and a new run; a gold snapshot from different data is refused.
- **The gold file is frozen by hash.** Even a comment edit in `eval/gold.yaml` changes the hash and invalidates the snapshot, so documentation about the gold belongs outside that file.
- **Pin and print the retrieval setting.** The first three runs used lexical-only retrieval without saying so, while production is hybrid. It was noticed in review, disclosed, and measured with a `retrieval_hybrid` arm. The report now states the setting per arm and the config hash includes it.
- **Annotations go stale.** Of the 16 manual annotations carried over from `full3`, one case no longer failed (S01), one failed for a different reason (W07, now an E_METRIC rejection), and one explanation was out of date (W02). They were re-checked against the `full4` SQL, and J08 was added. The runner applies annotations by case id without checking, so re-check them after every run.
- **Next steps if this were extended:** repeat runs to measure variance, a second model, more window and join cases for power, harder refusal cases with answerable twins, annotating the hybrid arm, and a second annotator for the taxonomy.
- **A guardrail bug found by reading failures.** In `full4`, A07 failed with E_METRIC on all three attempts although the model claimed the right metric and wrote `SUM(cost_usd)`. Cause: the metric check normalised column qualifiers by clearing table, db and catalog, but a fully qualified `project.dataset.table`.col stayed quoted and rendered as ``SUM(``.`cost_usd`)``, which never equals the metric formula. Fixed in `nl2sql/guardrails.py` with tests. A re-run of A07 and W07 on both retrieval arms (run `full4-guardrail-fix`, kept apart from `full4`) shows A07 now answers with correct data and extra columns (lenient pass, as in `full3`), while W07 still fails on E_METRIC, so that rejection is legitimate: the model claimed `vendor_hours_billed` but wrote a raw argmax. The `full4` numbers above were produced before the fix and are not edited: A07 would add one lenient pass each to `retrieval` and `retrieval_hybrid` (64% to 66%), with strict unchanged.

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
- **Retrieval setting.** Unless an arm says otherwise, retrieval is lexical-only; production uses hybrid retrieval, so the
  `retrieval` arm understates production recall. The `retrieval_hybrid` arm, when present, measures the difference.
- **One model, one synthetic dataset.** Results do not transfer to other models or to real workforce data.
- **Multiple comparisons.** Holm-adjusted across the planned arm comparisons only.
