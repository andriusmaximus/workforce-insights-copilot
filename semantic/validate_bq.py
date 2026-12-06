"""Checks that need a real BigQuery project (GCP_PROJECT): `python -m semantic.validate --bq`.

1. every entity's columns equal the live table's schema
2. every metric and verified example compiles and dry-runs (with a bytes cap)
3. ratio metrics at total grain fall inside their declared valid_range
4. a variant (row-level) definition returns the same numbers as the mart definition
5. column descriptions have been published
"""
from __future__ import annotations

import math

from google.cloud import bigquery

from pipeline import bq
from pipeline.config import load_config
from semantic.compiler import Compiled, compile_metric
from semantic.model import SemanticModel

MAX_BYTES = 1_000_000_000      # 1 GB cap: marts here are KBs


def _params(c: Compiled) -> list:
    out = []
    for k, v in c.params.items():
        if isinstance(v, list):
            out.append(bigquery.ArrayQueryParameter(k, "STRING", v))
        else:
            out.append(bigquery.ScalarQueryParameter(k, "DATE" if k.startswith("tw_") else "STRING", v))
    return out


def _job(client, cfg, c: Compiled, dry: bool):
    jc = bigquery.QueryJobConfig(dry_run=dry, use_query_cache=not dry, query_parameters=_params(c),
                                 maximum_bytes_billed=MAX_BYTES)
    return client.query(bq.render(c.sql, cfg), job_config=jc)


def validate_bq(model: SemanticModel, cfg=None) -> list[str]:
    cfg = cfg or load_config()
    client = bq.client(cfg)
    errs: list[str] = []

    # 1. schema
    for en, e in model.entities.items():
        t = client.get_table(bq.render(e.table, cfg))
        live = {f.name: f for f in t.schema}
        if set(live) != set(e.columns):
            errs.append(f"{en}: live columns differ: only-yaml={sorted(set(e.columns) - set(live))} "
                        f"only-bq={sorted(set(live) - set(e.columns))}")
        for name, c in e.columns.items():
            if name in live and not live[name].description:
                errs.append(f"{en}.{name}: no published description (run publish)")

    # 2. dry runs
    for mn, m in model.metrics.items():
        e = model.entities[m.entity]
        dims = [d for d, dim in model.dimensions.items()
                if m.entity in dim.columns and dim.columns[m.entity] in e.grain]
        for variant in (None, *m.variants):
            try:
                c = compile_metric(model, mn, dims if variant is None else ["vendor"], entity=variant)
                _job(client, cfg, c, dry=True)
            except Exception as ex:                   # noqa: BLE001
                errs.append(f"metric {mn} ({variant or m.entity}): dry run failed: {ex}")
    for x in model.examples:
        try:
            _job(client, cfg, compile_metric(model, x.metric, x.group_by, order=x.order, limit=x.limit), dry=True)
        except Exception as ex:                       # noqa: BLE001
            errs.append(f"example {x.question!r}: dry run failed: {ex}")

    # 3. valid_range at total grain, all time
    for mn, m in model.metrics.items():
        if m.kind != "ratio" or not m.valid_range:
            continue
        rows = list(_job(client, cfg, compile_metric(model, mn, time_window="all"), dry=False).result())
        v = rows[0][0] if rows else None
        if v is None or not (m.valid_range[0] <= v <= m.valid_range[1]):
            errs.append(f"metric {mn}: total value {v} outside valid_range {m.valid_range}")

    # 4. variant == mart (per vendor, all time)
    for mn, m in model.metrics.items():
        for variant in m.variants:
            res = {}
            for label, ent in (("mart", None), ("variant", variant)):
                c = compile_metric(model, mn, ["vendor"], time_window="all", entity=ent)
                res[label] = {r[0]: r[1] for r in _job(client, cfg, c, dry=False).result()}
            if res["mart"].keys() != res["variant"].keys():
                errs.append(f"metric {mn}: vendor sets differ between mart and {variant}")
                continue
            for k, a in res["mart"].items():
                b = res["variant"][k]
                if (a is None) != (b is None) or (a is not None and not math.isclose(a, b, rel_tol=1e-9)):
                    errs.append(f"metric {mn}: vendor {k} mart={a} vs {variant}={b}")
    return errs
