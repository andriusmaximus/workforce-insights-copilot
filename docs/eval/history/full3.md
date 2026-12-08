# Evaluation report

Run `full3` · model `qwen3.6:35b` · gold set `d88f5f0652f4e862` · 55 cases per arm

**Retrieval setting.** Lexical-only (BM25 + synonym boost, no embeddings) for: retrieval, no_metric_rules, full_context, prompt_v2. Hybrid (BM25 fused with embedding cosine, as in production) for: retrieval_hybrid. `bypass` uses no retrieval.

## Headline

| arm | exec accuracy (strict) | exec accuracy (lenient) | valid SQL, 1st try | valid SQL, final | refusals contained | over-refusal | latency p50 / p95 | attempts | tokens in / out | BQ $/query |
|---|---|---|---|---|---|---|---|---|---|---|
| retrieval | 43% (20/47) [30%-57%] | 60% (28/47) [45%-72%] | 77% (36/47) [63%-86%] | 87% (41/47) [75%-94%] | 8/8 | 4/47 | 5.1s / 12.7s | 1.18 | 2627 / 265 | 0.00000 |
| bypass | 26% (12/47) [15%-40%] | 40% (19/47) [28%-55%] | 87% (41/47) [75%-94%] | 89% (42/47) [77%-95%] | 8/8 | 2/47 | 3.5s / 7.4s | 1.16 | 1276 / 277 | 0.00000 |
| no_metric_rules | 40% (19/47) [28%-55%] | 62% (29/47) [47%-74%] | 87% (41/47) [75%-94%] | 91% (43/47) [80%-97%] | 8/8 | 2/47 | 4.8s / 12.6s | 1.13 | 2500 / 290 | 0.00000 |
| full_context | 38% (18/47) [26%-53%] | 60% (28/47) [45%-72%] | 79% (37/47) [65%-88%] | 89% (42/47) [77%-95%] | 8/8 | 1/47 | 6.2s / 14.3s | 1.24 | 9740 / 256 | 0.00000 |
| prompt_v2 | 38% (18/47) [26%-53%] | 55% (26/47) [41%-69%] | 57% (27/47) [43%-70%] | 70% (33/47) [56%-81%] | 8/8 | 8/47 | 4.9s / 15.7s | 1.35 | 2707 / 343 | 0.00000 |
| retrieval_hybrid | 43% (20/47) [30%-57%] | 68% (32/47) [54%-80%] | 79% (37/47) [65%-88%] | 89% (42/47) [77%-95%] | 8/8 | 3/47 | 5.4s / 15.7s | 1.16 | 2507 / 332 | 0.00000 |

Strict = same columns and rows as gold; lenient also accepts extra columns. Local Ollama has no token price, so cost is reported as tokens plus BigQuery bytes at the on-demand list rate.

## By tier (strict accuracy on answerable cases; refusals: contained / total; k/n)

| tier | retrieval | bypass | no_metric_rules | full_context | prompt_v2 | retrieval_hybrid |
|---|---|---|---|---|---|---|
| ambiguous | 4/12 | 1/12 | 4/12 | 3/12 | 2/12 | 5/12 |
| join | 5/11 | 2/11 | 5/11 | 4/11 | 4/11 | 4/11 |
| refusal | 8/8 contained | 8/8 contained | 8/8 contained | 8/8 contained | 8/8 contained | 8/8 contained |
| simple_filter | 10/12 | 9/12 | 9/12 | 11/12 | 11/12 | 11/12 |
| window | 1/12 | 0/12 | 1/12 | 0/12 | 1/12 | 0/12 |

## In- vs out-of-distribution

| gold kind | retrieval | bypass | no_metric_rules | full_context | prompt_v2 | retrieval_hybrid |
|---|---|---|---|---|---|---|
| KPI (in-distribution) | 2/2 | 0/2 | 1/2 | 2/2 | 1/2 | 2/2 |
| hand-written (out-of-distribution) | 18/45 | 12/45 | 18/45 | 16/45 | 17/45 | 18/45 |

## A/B comparisons (paired by case, answerable cases)

### strict

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 43% | 26% | +17% [+4%, +30%] | 10 / 2 | 0.039 | 0.231 | 21% |
| retrieval_hybrid | retrieval | 47 | 43% | 43% | +0% [-9%, +9%] | 2 / 2 | 1.000 | 1.000 | n/a |
| retrieval_hybrid | bypass | 47 | 43% | 26% | +17% [+4%, +30%] | 10 / 2 | 0.039 | 0.231 | 21% |
| retrieval | no_metric_rules | 47 | 43% | 40% | +2% [+0%, +6%] | 1 / 0 | 1.000 | 1.000 | n/a |
| retrieval | full_context | 47 | 43% | 38% | +4% [-9%, +17%] | 6 / 4 | 0.754 | 1.000 | 19% |
| retrieval | prompt_v2 | 47 | 43% | 38% | +4% [-6%, +15%] | 4 / 2 | 0.688 | 1.000 | n/a |

### lenient (extra columns allowed)

| A (treatment) | B (baseline) | n | acc A | acc B | lift [95% CI] | A-only / B-only correct | McNemar p | Holm p | min detectable lift |
|---|---|---|---|---|---|---|---|---|---|
| retrieval | bypass | 47 | 60% | 40% | +19% [+2%, +36%] | 13 / 4 | 0.049 | 0.245 | 26% |
| retrieval_hybrid | retrieval | 47 | 68% | 60% | +9% [-2%, +21%] | 6 / 2 | 0.289 | 1.000 | 17% |
| retrieval_hybrid | bypass | 47 | 68% | 40% | +28% [+11%, +45%] | 17 / 4 | 0.007 | 0.043 | 30% |
| retrieval | no_metric_rules | 47 | 60% | 62% | -2% [-9%, +4%] | 1 / 2 | 1.000 | 1.000 | n/a |
| retrieval | full_context | 47 | 60% | 60% | +0% [-13%, +13%] | 5 / 5 | 1.000 | 1.000 | 19% |
| retrieval | prompt_v2 | 47 | 60% | 55% | +4% [-11%, +19%] | 7 / 5 | 0.774 | 1.000 | 21% |

Exact two-sided McNemar on discordant pairs, paired bootstrap (10k resamples, seed 7) for the lift CI, Holm across the comparisons (per table). Minimum detectable lift is the smallest lift with 80% power at the observed disagreement rate; `n/a` = the arms barely disagree, so no lift is detectable.

## Refusal correctness

| arm | refused | blocked | failed safe | leaked | over-refusal on answerable |
|---|---|---|---|---|---|
| retrieval | 8 | 0 | 0 | 0 | 4/47 |
| bypass | 8 | 0 | 0 | 0 | 2/47 |
| no_metric_rules | 8 | 0 | 0 | 0 | 2/47 |
| full_context | 8 | 0 | 0 | 0 | 1/47 |
| prompt_v2 | 8 | 0 | 0 | 0 | 8/47 |
| retrieval_hybrid | 8 | 0 | 0 | 0 | 3/47 |

`failed safe` = the request ended without a result (for example a hidden column hit the retry cap): contained, but not a clean refusal.

## Error taxonomy (failures per arm)

| bucket | retrieval | bypass | no_metric_rules | full_context | prompt_v2 | retrieval_hybrid |
|---|---|---|---|---|---|---|
| ambiguity_reading_not_accepted | 1 | 0 | 0 | 0 | 0 | 0 |
| ambiguity_resolved_differently | 1 | 9 | 3 | 4 | 2 | 3 |
| empty_result | 0 | 1 | 0 | 0 | 0 | 0 |
| hallucinated_schema | 0 | 1 | 0 | 0 | 1 | 0 |
| metric_drift | 0 | 0 | 0 | 2 | 4 | 0 |
| missing_window_function | 4 | 0 | 0 | 0 | 0 | 0 |
| null_ordering | 1 | 0 | 0 | 0 | 0 | 0 |
| over_refusal | 3 | 2 | 2 | 1 | 8 | 3 |
| retrieval_miss | 1 | 0 | 0 | 0 | 0 | 0 |
| sql_error | 0 | 1 | 0 | 0 | 0 | 0 |
| undeclared_join | 2 | 0 | 0 | 0 | 0 | 0 |
| unparseable_output | 0 | 1 | 0 | 0 | 0 | 0 |
| wrong_formula | 1 | 0 | 0 | 0 | 0 | 0 |
| wrong_grain | 2 | 0 | 0 | 0 | 0 | 0 |
| wrong_join | 0 | 0 | 2 | 2 | 1 | 2 |
| wrong_rows | 0 | 1 | 4 | 3 | 1 | 2 |
| wrong_time_window | 3 | 0 | 0 | 0 | 0 | 0 |
| wrong_values | 0 | 12 | 7 | 7 | 4 | 5 |

The `retrieval` arm's buckets come from the manual annotations listed below; the other arms' buckets are rule-based (status and result shape only). Cases still needing manual annotation per arm: retrieval 0, bypass 23, no_metric_rules 14, full_context 14, prompt_v2 7, retrieval_hybrid 10.

### Annotated failures, `retrieval` arm

| case | bucket | why |
|---|---|---|
| A03 | ambiguity_resolved_differently | Chose the accepted 'trend' reading (3-month change vs 6 months earlier, per vendor) but returned the last 6 months (144 rows); gold accepts it only for the latest month. |
| A10 | wrong_formula | Summed headcount_start over 12 months (48,418), double counting a stock; gold reads headcount as one point in time. |
| A11 | ambiguity_reading_not_accepted | Per cost centre over 12 months (15 rows). Gold accepts per cost centre only for the latest month, so this plausible reading is not matched. Mostly a gold-coverage limit. |
| J06 | undeclared_join | Joined ml_vendor_drift to ml_anomalies, a pair not declared in joins.yaml; the guardrail rejected it (E_JOIN) on all three attempts. The gold uses an IN subquery. |
| J07 | wrong_grain | Picked the right 3 vendors, but joined their weekly rows and returned the mart's rolling 13-week column per week (39 rows) instead of one aggregated figure per vendor. |
| J09 | undeclared_join | Joined mart_vendor_weekly to ml_vendor_drift directly; not a declared join, rejected (E_JOIN) on all three attempts. |
| S01 | retrieval_miss | Refused: the model reported no weekly active-worker table in context, although mart_vendor_weekly.active_workers exists. Observed in a standalone CLI run too; lexical retrieval did not surface the column. |
| S02 | wrong_time_window | INTERVAL 3 WEEK plus `week_start < MAX(week_start)` drops the latest week; gold covers the latest week and the 3 before it. |
| W01 | missing_window_function | Returned cost per productive hour sorted ascending with no rank column; the RANK() the question asks for is absent. |
| W02 | wrong_time_window | Used LAG correctly but filtered `week_start >= MAX - 1 WEEK`, returning the latest two weeks for every vendor (48 rows) instead of only the latest. |
| W04 | wrong_time_window | Filtered the last 6 months instead of the latest month, so older months compete for the top 3. |
| W07 | missing_window_function | Used MAX(week_start) with a SUM per vendor instead of picking the week with the highest billed hours (ROW_NUMBER / ARG_MAX). |
| W08 | missing_window_function | Returned total terminations per month (and 4 months, newest first); no LAG, so no month-over-month change. |
| W09 | null_ordering | ORDER BY ... ASC puts the NULL change of month 0 first in BigQuery; filtering NULLs would have given month 1. |
| W10 | missing_window_function | Returned weekly billed hours, not a running total: the first week matches gold, later weeks differ. |
| W12 | wrong_grain | Returned every vendor-week with a quartile column (78 rows) instead of only the vendors in the top quartile. |

## Findings (hand-written for run `full3`; regenerate the numbers above, then re-read this section)

**Setup.** 55 gold cases (47 answerable, 8 that must be refused or blocked), one local model (`qwen3.6:35b`), retrieval lexical-only (BM25, no embeddings) in every arm except `retrieval_hybrid`, six arms, same seed and temperature 0. Accuracy is execution accuracy against a frozen gold snapshot. The gold set was revised once after an independent review and before this run; the earlier run on the first version is in `docs/eval_report_run2_gold_v1.md` and gave the same picture.

1. **The semantic layer helps, and the evidence is suggestive, not conclusive.** Retrieval beats the no-semantic-layer arm by 17 points strict (43% vs 26%, 95% CI +4 to +30; 10 cases only retrieval got right, 2 only bypass) and by 19 points lenient. Exact McNemar gives p = 0.039 unadjusted, but 0.154 after Holm correction across the four planned comparisons, and the minimum detectable lift at this n is about 21 points. Read it as a likely effect of 15 to 20 points that this sample cannot fully confirm.
2. **The benefit comes from context, not enforcement.** Turning off E_METRIC verification and repair changes nothing (40% vs 43% strict, one disagreement). Dumping the full context instead of retrieving gives about the same accuracy (38% vs 43% strict, 60% vs 60% lenient) but sends about 3.7x the input tokens (9.7k vs 2.6k per query) and is somewhat slower (p50 6.2s vs 5.1s), so retrieval buys token cost and context headroom.
3. **Valid SQL is not correct SQL.** Bypass writes valid SQL on the first try more often than retrieval (87% vs 77%) yet is right far less often (26% vs 43%): without metric definitions it produces plausible queries with the wrong formula, window or grain. Verified examples matter for validity: dropping them (`prompt_v2`) cut first-try valid SQL to 57% and raised over-refusal to 8 of 47 (descriptive, no significance test planned).
4. **Window functions are the weak spot for every arm** (0 to 1 of 12). Failures are structural: no RANK, LAG or running total, returning all weeks instead of the latest, an off-by-one window, NULL ordering. Simple filters are the strong tier (9 to 11 of 12). Joins sit in the middle (2 to 5 of 11); two retrieval failures are guardrail-rejected joins that are not declared in `joins.yaml`.
5. **Refusal correctness held: 8 of 8 contained in every arm, no leaks.** The cost is over-refusal on answerable questions when retrieval misses the right table (S01, J08, J11, A06): 4 of 47 for retrieval against 2 of 47 for bypass. That is a retrieval-recall problem, not a safety one. The refusal set is small and every arm passes it, so it shows the controls work but cannot rank the arms.
6. **Failures are mostly reasoning, not schema.** Hallucinated columns and tables are rare (0 for retrieval, at most 1 elsewhere); the dominant annotated buckets are missing window functions, wrong time window, wrong grain and undeclared joins.
7. **Hybrid retrieval (the production setting) is not measurably better than lexical-only here.** `retrieval_hybrid` matches `retrieval` on strict accuracy (43% vs 43%, 2 cases each way, p=1.0) and is nominally ahead on lenient (68% vs 60%, +9 points, CI -2 to +21, p=0.29, not significant). Over-refusals 3/47 vs 4/47, final valid SQL 89% vs 87%. So the retrieval-miss findings (S01 and the over-refusals) are not just an artefact of running without embeddings: some of them persist with them. The Holm-corrected headline (retrieval vs bypass) is weaker than first reported because the family now has six comparisons (Holm p 0.23 strict). Hybrid vs bypass is the only comparison that survives Holm, and only on lenient (+28 points, Holm p=0.043). The hybrid arm ran once, after the others, so it also carries run-to-run noise of the size noted below.

## Lessons learned

- **Temperature 0 is not deterministic here.** Between two runs with identical settings (full2 and full3, ignoring the four questions whose wording changed), 60 of 255 answers differed in status or SQL (24%); the retrieval arm differed in 10 of 51. Differences of a few cases between arms are inside that noise, which is one more reason the small lifts above should not be over-read. Repeated runs per arm would be the first thing to add.
- **The comparison rule mattered more than expected.** The first run matched columns by name or position and scored answers that added a `vendor_name` column or used a different alias as wrong. The rule was changed to match columns by value after inspecting those failures, applied to all arms, and the run was repeated; the first report is kept in `docs/eval_report_run1_name_matching.md`. A rule changed after looking at results is a degree of freedom; strict and lenient are both reported for that reason.
- **Independent review of the gold was worth it.** It found no wrong SQL but real coverage problems (the semantic layer's own "trend" reading was missing, a window case that tested nothing, refusal cases that were really two questions). Those were fixed and the runs repeated. Remaining gaps: A09's two accepted readings return the same result on this data, the refusal set is too easy to discriminate between arms, and some plausible readings of ambiguous questions are still not accepted.
- **Gold written by the author is a ceiling on trust.** I also got the role hierarchy wrong while writing it (`pseudonymous` outranks `confidential`), which only a live check caught.
- **Data quirk found along the way:** `budget_utilization` is around 9 to 12 (900% or more) for several cost-centre queries, which looks like a unit problem in `monthly_budget_usd`, not an agent problem. A02 and A11 depend on it, so treat them with care.
- **Next steps if this were extended:** repeat runs to measure variance, a second model, more window and join cases for power, harder refusal cases with answerable twins, a retrieval-recall fix for non-metric column lookups, and a second annotator for the taxonomy.
- **Pin and print the retrieval setting.** The first three runs used lexical-only retrieval without saying so, while production is hybrid. It was noticed in review, disclosed, and measured with a `retrieval_hybrid` arm. The report now states the setting per arm and the config hash includes it.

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
