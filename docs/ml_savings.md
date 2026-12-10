# ML for savings (component 5)

**All figures come from synthetic data and stated assumptions. They are estimates, not measured savings.**
Numbers below are from the default generator run (seed 42, 6,000 workers, 24 vendors) through
`python -m ml.run --local`; `docs/ml_results.md` holds the validation against the planted ground truth.

## Headline

- **Automation:** about **24,400 hours/month** could be freed by automating the candidate task cluster
  (repetitive, structured, low judgement). Valued at billed rates that is roughly **$616k/month**
  (range **$183k to $1.47M** across low/base/high assumptions). Three roles hold most of it:
  Data Entry Clerk, Customer Support Agent, Admin Assistant (25 to 35% of their logged task time is on
  candidate tasks; typical payback under one month against the assumed $40k per role/seniority).
- **Rate-card drift:** 3 vendors bill 12 to 20% above their rate card, about **$2.5M over the last 13 weeks**
  (about $10M annualised if it continues; the data's drift plateaus, so treat the projection as an upper bound).
- **Not additive:** automation savings and drift recovery overlap on the same vendors. Do not add them.

## How the number is built

`candidate_share x trailing-13-week billed cost x automatable_fraction x realization_factor`, per role and
seniority, scaled to a month.

| Assumption (`ml/assumptions.yaml`) | Low | Base | High |
|---|---|---|---|
| Automatable fraction of candidate-task time | 30% | 50% | 70% |
| Realization (freed hours that become real cost cuts) | 60% | 75% | 90% |
| Implementation cost per role/seniority | $40k | $40k | $40k |

Low and high also use the 10th and 90th percentile of a bootstrap of `candidate_share` (200 resamples over task
rows), so the range reflects sampling noise as well as the assumptions.

- **Volume comes from timesheets, not task logs.** Task logs are a sample (about 1% of timesheet hours), so they
  only supply each role's *share* of time on candidate tasks, weighted by logged hours.
- **Valued at the billed rate** (what is actually paid), so it is consistent with the drift numbers.
- The savings dollars derive from `billed_rate`, so those columns are `confidential` (visible to `exec` and `analyst`, not `vendor_manager`).

## Models

| Piece | Method | Output table |
|---|---|---|
| Task clustering | KMeans (k=4) on structured input, judgement, systems, variability, rework, handoffs, duration. Candidate = centroid with structured >= 0.8, judgement <= 2.5, handoffs <= 0.75 | `ml_task_clusters`, `ml_role_automation` |
| Rate-card drift | CUSUM on hours-weighted `rate_variance_pct` against target 0; vendor-weeks under 5 workers are not scored | `ml_vendor_drift`, `ml_drift_recovery` |
| Forecast | Per-vendor deseasonalised level (last 8 weeks) x pooled monthly index; spend at trailing billed cost/hour; rolling-origin backtest for intervals | `ml_spend_forecast` |
| Savings | See above | `ml_automation_savings` |
| Row anomalies | Per-worker hours ratio vs worker median x month index; no worker id in the output | `ml_anomalies` |

## Limits

- Synthetic data with large planted effects: clustering and drift recovery are near-trivial here. The 1 to 5%
  injected-drift test is the more informative one (1% is not detected; 2% sometimes; 3%+ reliably).
- The forecast is a flat level with seasonality, no trend, and runs about 1 to 11% low in backtest; intervals are
  widened to bracket the point forecast. There are no 2026 rate cards, so spend uses the latest billed cost/hour.
- The automatable fraction and realization factor are assumptions, not measurements. Cutting hours does not
  always cut cost for contractors on fixed terms.
- The Airflow DAG runs the models as task `ml`, after the marts and before `publish_semantic` / `enforce_access`
  (both read every entity's table). Outside Airflow: `python -m ml.run`, then, on the first run only,
  `python -m semantic.enforce --apply`.
