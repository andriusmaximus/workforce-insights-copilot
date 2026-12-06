"""python -m nl2sql.verify_reader : proves the impersonated identity is read-only and curated-only.
Needs GCP_PROJECT and NL2SQL_IMPERSONATE_SA. Exit code 0 only if every expectation holds."""
from __future__ import annotations

import sys

from nl2sql.config import from_env
from nl2sql.executor import reader_client
from pipeline.config import load_config


def main() -> int:
    cfg = from_env(load_config())
    if not cfg.reader_sa:
        print("set NL2SQL_IMPERSONATE_SA first")
        return 2
    c = reader_client(cfg)
    cur, raw, stg = cfg.cfg.curated, cfg.cfg.raw, cfg.cfg.staging
    checks = [
        ("read curated table", f"SELECT COUNT(*) FROM `{cur}.mart_vendor_weekly`", True),
        ("read raw dataset", f"SELECT COUNT(*) FROM `{raw}.workers`", False),
        ("read staging PII table", f"SELECT COUNT(*) FROM `{stg}.workers`", False),
        ("create table in curated", f"CREATE TABLE `{cur}.nl2sql_probe` AS SELECT 1 AS x", False),
        ("delete from curated", f"DELETE FROM `{cur}.mart_vendor_weekly` WHERE TRUE", False),
    ]
    from google.api_core import exceptions as gex
    bad = 0
    print(f"identity: {cfg.reader_sa}")
    try:
        list(c.query("SELECT 1").result())              # can the identity run jobs at all?
    except Exception as ex:                              # noqa: BLE001
        print(f"  [ERROR] cannot run any query as this identity ({type(ex).__name__}): "
              f"{str(ex)[:300]}\n  Fix credentials/API first; denial checks below would be meaningless.")
        return 2
    for name, sql, should_work in checks:
        try:
            list(c.query(sql).result())
            ok, note = should_work, "allowed"
        except (gex.Forbidden, gex.NotFound, gex.BadRequest) as ex:     # a real BigQuery denial
            ok, note = (not should_work), f"denied ({type(ex).__name__}: {str(ex)[:90]})"
        except Exception as ex:                                  # noqa: BLE001 - auth/transport: not a denial
            ok, note = False, f"ERROR, not a permission result ({type(ex).__name__}: {str(ex)[:90]})"
        bad += not ok
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {note}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
