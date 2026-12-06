"""Run the whole pipeline without Airflow (handy for development and CI).

    export GCP_PROJECT=<project-id>
    python -m pipeline.run_local --init                       # create datasets/tables
    python -m pipeline.run_local --date 2024-03-12            # one daily run
    python -m pipeline.run_local --date 2025-12-31 --full-history   # bulk backfill, then marts
"""
from __future__ import annotations

import argparse
from datetime import date, datetime

from . import steps
from .config import load_config


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--init", action="store_true", help="only create datasets and tables, then exit")
    ap.add_argument("--date", type=date.fromisoformat, help="logical date (YYYY-MM-DD)")
    ap.add_argument("--full-history", action="store_true", help="load every day up to --date in one go")
    a = ap.parse_args()

    cfg = load_config()
    steps.init_warehouse(cfg)
    if a.init:
        print("warehouse ready")
        return
    if not a.date:
        ap.error("--date is required (or use --init)")

    run_id = f"local-{datetime.now():%Y%m%dT%H%M%S}"
    d_from, d_to = steps.resolve_window(a.date, a.full_history)
    print(f"run {run_id}: window {d_from}..{d_to}")

    steps.load_raw_dimensions(cfg, run_id, d_to)
    for table in steps.FACTS:
        steps.load_raw_facts(cfg, table, run_id, d_from, d_to)
    steps.run_dq(cfg, "raw", run_id, d_from, d_to)

    steps.stage_dimensions(cfg, run_id, d_to)
    steps.stage_timesheets(cfg, run_id, d_from, d_to)
    steps.stage_task_logs(cfg, run_id, d_from, d_to)
    steps.run_dq(cfg, "staging", run_id, d_from, d_to)

    steps.build_mart(cfg, steps.MARTS_BASE, run_id, d_to)
    for m in steps.MARTS:
        if m != steps.MARTS_BASE:
            steps.build_mart(cfg, m, run_id, d_to)
    steps.publish_semantic(cfg, run_id, d_to)
    steps.enforce_access(cfg, run_id, d_to)      # tags, row policies, grants (marts refresh in place)
    steps.run_dq(cfg, "curated", run_id, d_from, d_to)
    print("done")


if __name__ == "__main__":
    main()
