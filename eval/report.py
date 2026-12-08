"""Render docs/eval/report.md from per-case result rows (the JSONL the runner writes). Pure: rows in, text out."""
from __future__ import annotations

from collections import Counter
from dataclasses import fields

from eval.metrics import CaseScore, by_tier, summarize
from eval.stats import bootstrap_diff_ci, holm, mcnemar_exact, min_detectable_lift

_SCORE_FIELDS = {f.name for f in fields(CaseScore)}

LIMITS = """\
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
"""


def to_scores(rows: list[dict]) -> list[tuple[str, CaseScore]]:
    return [(r["variant"], CaseScore(**{k: v for k, v in r.items() if k in _SCORE_FIELDS})) for r in rows]


def pct(d: dict) -> str:
    return f"{d['rate']:.0%} ({d['k']}/{d['n']}) [{d['lo']:.0%}-{d['hi']:.0%}]"


def table(head: list[str], body: list[list[str]]) -> str:
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
                      *("| " + " | ".join(r) + " |" for r in body)])


def render(rows: list[dict], *, run_id: str, gold_hash: str, comparisons: list[tuple[str, str]],
           kpi_ids: set[str], model: str, annotations: dict | None = None,
           embeddings: dict[str, bool] | None = None) -> str:
    scored = to_scores(rows)
    variants = sorted({v for v, _ in scored}, key=lambda v: [r["variant"] for r in rows].index(v))
    per_variant = {v: [s for x, s in scored if x == v] for v in variants}
    summ = {v: summarize(s) for v, s in per_variant.items()}
    out = [f"# Evaluation report", "",
           f"Run `{run_id}` · model `{model}` · gold set `{gold_hash}` · {len(per_variant[variants[0]])} cases per arm", ""]

    if embeddings:
        lex = [v for v in variants if v != "bypass" and not embeddings.get(v)]
        hyb = [v for v in variants if embeddings.get(v)]
        out += ["**Retrieval setting.** " + (f"Lexical-only (BM25 + synonym boost, no embeddings) for: {', '.join(lex)}. " if lex else "")
                + (f"Hybrid (BM25 fused with embedding cosine, as in production) for: {', '.join(hyb)}. " if hyb else "")
                + "`bypass` uses no retrieval.", ""]
    out += ["## Headline", "", table(
        ["arm", "exec accuracy (strict)", "exec accuracy (lenient)", "valid SQL, 1st try", "valid SQL, final",
         "refusals contained", "over-refusal", "latency p50 / p95", "attempts", "tokens in / out", "BQ $/query"],
        [[v, pct(s["exec_accuracy_strict"]), pct(s["exec_accuracy_lenient"]), pct(s["valid_sql_first"]),
          pct(s["valid_sql_final"]), f"{s['refusal_contained']['k']}/{s['refusal_contained']['n']}",
          f"{s['over_refusal']['k']}/{s['over_refusal']['n']}", f"{s['latency_p50_s']:.1f}s / {s['latency_p95_s']:.1f}s",
          f"{s['attempts_mean']:.2f}", f"{s['in_tokens_mean']:.0f} / {s['out_tokens_mean']:.0f}",
          f"{s['bq_cost_usd_per_query']:.5f}"] for v, s in summ.items()]), ""]
    out += ["Strict = same columns and rows as gold; lenient also accepts extra columns. Local Ollama has no token "
            "price, so cost is reported as tokens plus BigQuery bytes at the on-demand list rate.", ""]

    tiers = sorted({s.tier for _, s in scored})
    bt = {v: by_tier(per_variant[v]) for v in variants}
    def tier_cell(v: str, t: str) -> str:
        if t not in bt[v]:
            return "-"
        x = bt[v][t]
        if t == "refusal":
            return f"{x['refusal_contained']['k']}/{x['refusal_contained']['n']} contained"
        return f"{x['exec_accuracy_strict']['k']}/{x['exec_accuracy_strict']['n']}"
    out += ["## By tier (strict accuracy on answerable cases; refusals: contained / total; k/n)", "",
            table(["tier", *variants], [[t, *[tier_cell(v, t) for v in variants]] for t in tiers]), ""]

    kinds = {"KPI (in-distribution)": lambda s: s.case_id in kpi_ids,
             "hand-written (out-of-distribution)": lambda s: s.case_id not in kpi_ids}
    ood = []
    for name, f in kinds.items():
        row = [name]
        for v in variants:
            sub = [s for s in per_variant[v] if s.expect == "answer" and f(s)]
            row.append(f"{sum(s.correct_strict for s in sub)}/{len(sub)}")
        ood.append(row)
    out += ["## In- vs out-of-distribution", "", table(["gold kind", *variants], ood), ""]

    out += ["## A/B comparisons (paired by case, answerable cases)", ""]
    for metric, attr in (("strict", "correct_strict"), ("lenient (extra columns allowed)", "correct_lenient")):
        ab, pvals = [], []
        for a, b in comparisons:
            if a not in per_variant or b not in per_variant:
                continue
            sa = {s.case_id: s for s in per_variant[a] if s.expect == "answer"}
            sb = {s.case_id: s for s in per_variant[b] if s.expect == "answer"}
            ids = sorted(sa.keys() & sb.keys())
            xa, xb = [getattr(sa[i], attr) for i in ids], [getattr(sb[i], attr) for i in ids]
            mc = mcnemar_exact(xa, xb)
            pt, lo, hi = bootstrap_diff_ci([float(x) for x in xa], [float(x) for x in xb])
            mde = min_detectable_lift(len(ids), max(mc.discordant, 1) / max(len(ids), 1)) if ids else None
            pvals.append(mc.p)
            ab.append((a, b, len(ids), sum(xa), sum(xb), pt, lo, hi, mc, mde))
        adj = holm(pvals) if pvals else []
        out += [f"### {metric}", "", table(
            ["A (treatment)", "B (baseline)", "n", "acc A", "acc B", "lift [95% CI]", "A-only / B-only correct",
             "McNemar p", "Holm p", "min detectable lift"],
            [[a, b, str(n), f"{ka / n:.0%}", f"{kb / n:.0%}", f"{pt:+.0%} [{lo:+.0%}, {hi:+.0%}]",
              f"{mc.b} / {mc.c}", f"{mc.p:.3f}", f"{adj[i]:.3f}", "n/a" if mde is None else f"{mde:.0%}"]
             for i, (a, b, n, ka, kb, pt, lo, hi, mc, mde) in enumerate(ab)]) if ab
            else "_No comparison had both arms._", ""]
    out += ["Exact two-sided McNemar on discordant pairs, paired bootstrap (10k resamples, seed 7) for the lift "
            "CI, Holm across the comparisons (per table). Minimum detectable lift is the smallest lift with 80% "
            "power at the observed disagreement rate; `n/a` = the arms barely disagree, so no lift is detectable.", ""]

    out += ["## Refusal correctness", "", table(
        ["arm", "refused", "blocked", "failed safe", "leaked", "over-refusal on answerable"],
        [[v, *[str(summ[v]["refusal_outcomes"].get(k, 0)) for k in ("refused", "blocked", "failed_safe", "leaked")],
          f"{summ[v]['over_refusal']['k']}/{summ[v]['over_refusal']['n']}"] for v in variants]), "",
        "`failed safe` = the request ended without a result (for example a hidden column hit the retry cap): "
        "contained, but not a clean refusal.", ""]

    tax = {v: Counter(r["taxonomy"] for r in rows if r["variant"] == v and r.get("taxonomy")) for v in variants}
    used = sorted({b for v in variants for b in tax[v]})
    out += ["## Error taxonomy (failures per arm)", "",
            table(["bucket", *variants], [[b, *[str(tax[v].get(b, 0)) for v in variants]] for b in used])
            if used else "_No failures._", ""]
    review = Counter(r["variant"] for r in rows if r.get("needs_review"))
    out += ["The `retrieval` arm's buckets come from the manual annotations listed below; the other arms' buckets are "
            "rule-based (status and result shape only). Cases still needing manual annotation per arm: "
            + (", ".join(f"{v} {review.get(v, 0)}" for v in variants)) + ".", ""]
    notes = [(k.split("/", 1)[1], x["bucket"], x["why"]) for k, x in (annotations or {}).items()
             if k.startswith(f"{variants[0]}/")]
    if notes:
        out += [f"### Annotated failures, `{variants[0]}` arm", "", table(
            ["case", "bucket", "why"], [[c, b, w] for c, b, w in sorted(notes)]), ""]

    from pathlib import Path
    findings = Path(__file__).resolve().parent.parent / "docs" / "eval" / "findings.md"
    if findings.exists():
        out += [findings.read_text().rstrip(), ""]
    out += ["## Limits", "", LIMITS]
    return "\n".join(out)
