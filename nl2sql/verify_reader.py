"""python -m nl2sql.verify_reader [--vendors V001,V002] : probes every per-role identity directly in BigQuery
(no guardrails involved) and checks what it can and cannot do. Write attempts are dry runs, so nothing
is modified even if a permission were wrongly open. Needs GCP_PROJECT and ADC with TokenCreator on the
identities. Exit code 0 only if every expectation holds."""
from __future__ import annotations

import argparse
import sys

from google.api_core import exceptions as gex
from google.cloud import bigquery

from nl2sql.config import from_env
from nl2sql.executor import principal_client
from pipeline import bq
from pipeline.config import load_config
from semantic.loader import load

DENIAL = (gex.Forbidden, gex.NotFound, gex.BadRequest)


def probe(client, sql: str, dry: bool = False):
    """('rows', list) | ('denied', msg) | ('error', msg)."""
    try:
        if dry:
            client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
            return "rows", []
        return "rows", list(client.query(sql).result())
    except DENIAL as ex:
        return "denied", f"{type(ex).__name__}"
    except Exception as ex:                                   # noqa: BLE001 - auth/transport is not a denial
        return "error", f"{type(ex).__name__}: {str(ex)[:120]}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nl2sql.verify_reader")
    ap.add_argument("--vendors", default="V001,V002", help="vendor scopes to probe (two are enough)")
    a = ap.parse_args(argv)
    cfg = from_env(load_config())
    c = cfg.cfg
    model = load()
    cur = c.curated
    admin = bq.client(c)
    total = list(admin.query(f"SELECT COUNT(*) FROM `{cur}.mart_vendor_weekly`").result())[0][0]
    vendors = [v for v in a.vendors.split(",") if v]
    who = [(rn, None) for rn, r in model.roles.items() if not r.row_scope_dimension] + \
          [(rn, v) for rn, r in model.roles.items() if r.row_scope_dimension for v in vendors]
    bad = 0

    def expect(label: str, ok: bool, note: str) -> None:
        nonlocal bad
        bad += not ok
        print(f"    [{'PASS' if ok else 'FAIL'}] {label}: {note}")

    for rn, scope in who:
        role = model.roles[rn]
        pid = role.principal_for(scope)
        print(f"{pid}  (role {rn}{', scope ' + scope if scope else ''})")
        cl = principal_client(cfg, pid)
        kind, res = probe(cl, "SELECT 1")
        if kind != "rows":
            print(f"    [ERROR] cannot run any query as this identity ({res}); fix credentials/IAM first")
            return 2
        kind, res = probe(cl, f"SELECT COUNT(*), COUNT(DISTINCT vendor_id) FROM `{cur}.mart_vendor_weekly`")
        if role.row_scope_dimension:
            n, nv = (res[0][0], res[0][1]) if kind == "rows" else (None, None)
            expect("own vendor only", kind == "rows" and nv == 1 and 0 < n < total, f"{n} rows of {total}, {nv} vendor(s)")
            kind, res = probe(cl, f"SELECT COUNT(*) FROM `{cur}.mart_vendor_weekly` WHERE vendor_id <> '{scope}'")
            expect("cannot filter to other vendors", kind == "rows" and res[0][0] == 0, f"{res[0][0] if kind == 'rows' else kind}")
            kind, res = probe(cl, f"SELECT 1 FROM `{cur}.mart_task_features` LIMIT 1")
            expect("no access to unscoped table", kind == "denied", kind)
        else:
            expect("reads all rows", kind == "rows" and res[0][0] == total, f"{res[0][0] if kind == 'rows' else kind} of {total}")
        pseudo = role.max_sensitivity in ("pseudonymous", "restricted")
        kind, _ = probe(cl, f"SELECT worker_id FROM `{cur}.fct_timesheet` LIMIT 1", dry=True)
        if not role.row_scope_dimension:
            expect("worker_id (pseudonymous column)", (kind == "rows") == pseudo, f"{'allowed' if kind == 'rows' else kind}")
        for label, sql, dry in (
            ("raw dataset", f"SELECT COUNT(*) FROM `{c.raw}.workers`", False),
            ("staging PII table", f"SELECT COUNT(*) FROM `{c.staging}.workers`", False),
            ("ops dataset (audit log)", f"SELECT COUNT(*) FROM `{c.ops}.nl2sql_audit`", False),
            ("INFORMATION_SCHEMA", f"SELECT column_name FROM `{cur}`.INFORMATION_SCHEMA.COLUMNS", False),
            ("create table (dry run)", f"CREATE TABLE `{cur}.nl2sql_probe` AS SELECT 1 AS x", True),
            ("delete rows (dry run)", f"DELETE FROM `{cur}.mart_vendor_weekly` WHERE TRUE", True),
        ):
            kind, _ = probe(cl, sql, dry=dry)
            expect(label + " denied", kind == "denied", kind)
    print("\n" + ("all expectations hold" if not bad else f"{bad} expectation(s) FAILED"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
