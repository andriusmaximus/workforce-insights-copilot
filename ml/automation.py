"""Task clustering -> automation candidates, and role-level candidate share.

Inputs are curated-mart shaped frames (mart_task_features, mart_role_task_share), so the same code runs
on BigQuery output and on local parquet. Volume features (log_count, total_hours) are deliberately NOT
clustered on: task popularity is not repetitiveness."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler

FEATURES = ["structured_input_pct", "judgement_score", "systems_touched", "duration_cv",
            "rework_rate", "avg_handoffs", "avg_duration_minutes"]
K = 4
# Single definition of "automation candidate": structured input, low judgement, few handoffs.
CAND_STRUCTURED, CAND_JUDGEMENT, CAND_HANDOFFS = 0.80, 2.5, 0.75


def meets_rule(structured, judgement, handoffs) -> bool | np.ndarray:
    return (structured >= CAND_STRUCTURED) & (judgement <= CAND_JUDGEMENT) & (handoffs <= CAND_HANDOFFS)


def automation_score(df: pd.DataFrame) -> pd.Series:
    """0..1, higher = easier to automate. Absolute (not relative) so it does not always flag something."""
    return (0.40 * df.structured_input_pct.clip(0, 1)
            + 0.30 * (1 - (df.judgement_score.clip(1, 5) - 1) / 4)
            + 0.15 * (1 - (df.avg_handoffs / 3).clip(0, 1))
            + 0.15 * (1 - df.duration_cv.fillna(1).clip(0, 1)))


def _matrix(df: pd.DataFrame) -> np.ndarray:
    x = df[FEATURES].astype(float).copy()
    x["avg_duration_minutes"] = np.log1p(x["avg_duration_minutes"])
    return StandardScaler().fit_transform(x.fillna(x.median()))


def _label(c: pd.Series, candidate: bool) -> str:
    if candidate:
        return "repetitive-structured"
    if c.judgement_score >= 3.5:
        return "complex-judgement"
    if c.avg_handoffs >= 2.0:
        return "coordination-heavy"
    return "semi-structured"


def cluster_tasks(features: pd.DataFrame, k: int = K, seed: int = 0, min_logs: int = 5):
    """Return (tasks_df, info). Labels come from cluster centroids, never from archetype names."""
    f = features[features.log_count.fillna(0) >= min_logs].reset_index(drop=True)
    if len(f) < k * 2:
        raise ValueError(f"need at least {k * 2} tasks with >= {min_logs} logs to cluster, got {len(f)}")
    x = _matrix(f)
    km = KMeans(n_clusters=k, n_init=10, random_state=seed).fit(x)
    f = f.assign(cluster_id=km.labels_, automation_score=automation_score(f).round(4))
    cent = f.groupby("cluster_id")[FEATURES].mean()
    cand_cluster = {int(c): bool(meets_rule(r.structured_input_pct, r.judgement_score, r.avg_handoffs))
                    for c, r in cent.iterrows()}
    labels = {int(c): _label(r, cand_cluster[int(c)]) for c, r in cent.iterrows()}
    f["cluster_label"] = f.cluster_id.map(labels)
    f["is_candidate"] = f.cluster_id.map(cand_cluster)
    baseline = meets_rule(f.structured_input_pct, f.judgement_score, f.avg_handoffs)

    sil = {}
    for kk in range(2, min(9, len(f))):
        lab = KMeans(n_clusters=kk, n_init=10, random_state=seed).fit_predict(x)
        sil[kk] = round(float(silhouette_score(x, lab)), 4)
    seeds = [KMeans(n_clusters=k, n_init=10, random_state=s).fit_predict(x) for s in (1, 2, 3, 4)]
    stability = float(np.mean([adjusted_rand_score(km.labels_, s) for s in seeds]))
    info = {"k": k, "n_tasks": len(f), "silhouette_by_k": sil, "seed_stability_ari": round(stability, 4),
            "n_candidates": int(f.is_candidate.sum()),
            "kmeans_vs_rule_agreement": round(float((f.is_candidate.values == baseline.values).mean()), 4)}
    return f, info


def role_automation(role_share: pd.DataFrame, flags: pd.DataFrame) -> pd.DataFrame:
    """role_share: worker_role, seniority, task_id, logged_hours. flags: task_id, is_candidate."""
    m = role_share.merge(flags[["task_id", "is_candidate"]], on="task_id", how="inner")
    g = m.assign(cand_hours=m.logged_hours.where(m.is_candidate, 0.0)).groupby(["worker_role", "seniority"],
                                                                              as_index=False)
    out = g.agg(logged_hours=("logged_hours", "sum"), cand_hours=("cand_hours", "sum"))
    out["candidate_share"] = (out.cand_hours / out.logged_hours).round(4)
    return out.drop(columns="cand_hours")
