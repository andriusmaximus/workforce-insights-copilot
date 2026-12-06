from __future__ import annotations

import os
from pathlib import Path

import yaml

from semantic.model import (DEFAULT_SCOPE_PATTERN, Column, Dimension, Entity, Example, Join, Metric,
                            Role, SemanticModel, Taxonomy)

DEFAULT_DIR = Path(__file__).resolve().parent


def default_path() -> Path:
    return Path(os.environ.get("WF_SEMANTIC_PATH") or DEFAULT_DIR)


def _yaml(path: Path, name: str) -> dict:
    with open(path / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _column(name: str, spec: dict) -> Column:
    return Column(name=name, type=spec.get("type", ""), description=str(spec.get("description", "")),
                  sensitivity=spec["sensitivity"], mask=spec["mask"])


def load(path: str | Path | None = None) -> SemanticModel:
    p = Path(path) if path else default_path()
    raw_e, raw_d, raw_m = _yaml(p, "entities.yaml"), _yaml(p, "dimensions.yaml"), _yaml(p, "metrics.yaml")
    raw_j, raw_p, raw_x = _yaml(p, "joins.yaml"), _yaml(p, "policies.yaml"), _yaml(p, "examples.yaml")

    entities = {
        n: Entity(name=n, table=s["table"], description=str(s.get("description", "")),
                  grain=tuple(s["grain"]), time_column=s.get("time_column"),
                  time_grain=s.get("time_grain"), partition=s.get("partition"),
                  cluster=tuple(s.get("cluster") or ()),
                  columns={c: _column(c, cs) for c, cs in s["columns"].items()})
        for n, s in raw_e["entities"].items()}
    restricted = {t: {c: _column(c, cs) for c, cs in cols.items()}
                  for t, cols in (raw_e.get("restricted") or {}).items()}
    dimensions = {n: Dimension(name=n, description=s.get("description", ""),
                               curated=s.get("curated", True), columns=dict(s.get("columns") or {}))
                  for n, s in raw_d["dimensions"].items()}
    metrics = {}
    for n, s in raw_m["metrics"].items():
        vr = s.get("valid_range")
        metrics[n] = Metric(
            name=n, entity=s["entity"], kind=s["kind"], description=s.get("description", ""),
            unit=s.get("unit", ""), synonyms=tuple(s.get("synonyms") or ()), column=s.get("column"),
            numerator=s.get("numerator"), denominator=s.get("denominator"),
            default_time_window=s.get("default_time_window"),
            valid_range=tuple(vr) if vr else None,
            check_against_mart=s.get("check_against_mart", True),
            variants=dict(s.get("variants") or {}))
    joins = tuple(Join(name=j["name"], left=j["left"], right=j["right"],
                       keys=tuple((k["left"], k["right"]) for k in j["keys"]),
                       cardinality=j["cardinality"], rollup=j.get("rollup"))
                  for j in raw_j["joins"])
    pat = raw_p.get("scope_id_pattern") or DEFAULT_SCOPE_PATTERN
    roles = {n: Role(name=n, max_sensitivity=s["max_sensitivity"],
                     row_scope_dimension=(s.get("row_scope") or {}).get("dimension"),
                     principal=s.get("principal"), scope_pattern=pat)
             for n, s in raw_p["roles"].items()}
    tx = raw_p.get("taxonomy")
    taxonomy = Taxonomy(name=tx["name"], tags=tuple(tx["tags"])) if tx else None
    examples = tuple(Example(question=x["question"], metric=x["metric"],
                             group_by=tuple(x.get("group_by") or ()), order=x.get("order"),
                             limit=x.get("limit"))
                     for x in raw_x["examples"])
    return SemanticModel(entities=entities, dimensions=dimensions, metrics=metrics, joins=joins,
                         roles=roles, examples=examples,
                         ambiguous_terms=dict(raw_m.get("ambiguous_terms") or {}),
                         restricted=restricted, taxonomy=taxonomy)
