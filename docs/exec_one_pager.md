# Workforce Insights Copilot: leadership brief

> **Synthetic data, modelled estimates.** Every figure here comes from generated data and stated assumptions. None is measured, and none predicts real savings.

## Problem
Leadership questions about contractors and vendors wait on analysts hand-writing SQL. This tool answers from one metric dictionary, shows its SQL, enforces role-based access and audits every request.

## Findings
- **Accuracy is not ready for unattended use.** On 47 answerable test questions the production setting matched the reference answer 40% of the time (strict). Variants scored 38% to 47%; without the metric dictionary, 28%. The gain from the dictionary is likely but not significant after correction (p = 0.070). Between runs 15% to 24% of answers changed, so small gaps are noise.
- **Standard KPIs are barely tested.** Only 2 of the 47 are standard KPIs; the author wrote the rest.
- **Trend and ranking questions fail.** Window-style questions scored 0 or 1 of 12 in every variant.
- **Safety controls held.** All 8 out-of-scope requests were refused and the 20-case attack suite leaked no data. Indirect injection and side channels are untested.

## Estimated savings (scenario range)
- **Automation: about $616k/month**, range $183k to $1.47M, about 24,400 hours/month. It assumes 50% of candidate-task time is automatable and 75% of freed hours become cost cuts. Three roles hold most of it (Data Entry Clerk, Customer Support Agent, Admin Assistant); for them payback is under a month against an assumed $40k each. Total programme cost was not computed.
- **Rate-card drift: about $2.5M billed above rate cards over 13 weeks**, at 3 vendors. This is overbilling, not collectible savings. The $10M annualised figure is an upper bound.
- The two overlap on the same vendors and are **not additive**.

## Risks
| Risk | Mitigation |
|---|---|
| Plausible but wrong answers | SQL and definitions shown; shadow mode before decisions rely on it |
| Small groups identify individuals | No small-cell suppression yet; add it before wider rollout |
| Freed hours do not become cash | Fixed-term contracts; plan on the low case |

## Recommendations
1. Approve a shadow-mode pilot, not unattended use, and set the accuracy gate.
2. Audit invoices of the 3 flagged vendors. The detector reliably finds drift of 3% or more.
3. Validate automation on real task data for the top three roles first.

## Adoption plan
1. **Shadow mode:** analysts compare answers with hand-written SQL. Proposed gate: 80% strict match.
2. **Executive read-only** on a KPI whitelist. **Vendor managers** only after end-user identity passthrough.

<!-- sources -->
Sources: `docs/` ml_savings, ml_results, eval, security_results. Eval Run `full4`, model `qwen3.6:35b`, seed 42; figures predate the later guardrail fix and the 2026-12-08 generator change. Strict scoring; the looser 64% rule was chosen after seeing results.
