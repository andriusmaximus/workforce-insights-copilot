"""RAW -> STAGING cleaning in Pandas. Pure functions (DataFrame in, DataFrame + stats out) so they
can be unit-tested without BigQuery. Light cleaning only: trim, normalise, de-duplicate, flag.
Business rules (KPIs) belong in the SQL marts, not here."""
from __future__ import annotations

import pandas as pd

# primary key of every staged table
PRIMARY_KEYS = {
    "vendors": "vendor_id", "cost_centers": "cost_center_id", "rate_cards": "rate_card_id",
    "workers": "worker_id", "engagements": "engagement_id", "tasks": "task_id",
    "timesheets": "timesheet_id", "task_logs": "log_id",
}
DIMENSIONS = ["vendors", "cost_centers", "rate_cards", "workers", "engagements", "tasks"]

# columns the raw layer adds that staging does not keep
_RAW_ONLY = ["_source_file"]


def _strip_strings(df: pd.DataFrame) -> pd.DataFrame:
    for col in df.columns:
        if col.startswith("_") or not (pd.api.types.is_string_dtype(df[col]) or df[col].dtype == object):
            continue
        s = df[col]
        if s.map(lambda v: isinstance(v, str) or v is None or pd.isna(v)).all():
            df[col] = s.astype("string").str.strip().str.replace(r"\s+", " ", regex=True).replace("", pd.NA)
    return df


def _finish(df: pd.DataFrame, loaded_at) -> pd.DataFrame:
    df = df.drop(columns=[c for c in _RAW_ONLY if c in df.columns])
    df["_loaded_at"] = loaded_at
    return df.reset_index(drop=True)


def clean_dimension(name: str, df: pd.DataFrame, loaded_at) -> tuple[pd.DataFrame, dict]:
    pk = PRIMARY_KEYS[name]
    stats = {"rows_in": len(df)}
    df = _strip_strings(df.copy())
    if name == "workers":
        df["email"] = df["email"].str.lower()
        # status must agree with end_date (source system sometimes lags)
        df["status"] = pd.Series(
            ["terminated" if pd.notna(e) else "active" for e in df["end_date"]], index=df.index, dtype="string")
    n = len(df)
    df = df[df[pk].notna()]
    stats["rows_dropped_null_key"] = n - len(df)
    n = len(df)
    df = df.drop_duplicates(pk, keep="last")
    stats["duplicates_removed"] = n - len(df)
    df = _finish(df, loaded_at)
    stats["rows_out"] = len(df)
    return df, stats


def clean_timesheets(df: pd.DataFrame, loaded_at) -> tuple[pd.DataFrame, dict]:
    stats = {"rows_in": len(df)}
    df = _strip_strings(df.copy())

    n = len(df)
    df = df[df["timesheet_id"].notna() & df["worker_id"].notna()
            & df["vendor_id"].notna() & df["week_start"].notna()]
    stats["rows_dropped_null_key"] = n - len(df)

    # keep the most recently ingested version of each timesheet
    n = len(df)
    df = df.sort_values("ingested_at", kind="stable").drop_duplicates("timesheet_id", keep="last")
    stats["duplicates_removed"] = n - len(df)

    # productive hours can never exceed billed hours
    over = df["hours_productive"].notna() & (df["hours_productive"] > df["hours_billed"])
    stats["productive_clipped_to_billed"] = int(over.sum())
    df.loc[over, "hours_productive"] = df.loc[over, "hours_billed"]

    df["is_complete"] = df["hours_productive"].notna() & df["hours_billed"].notna()
    stats["incomplete_rows"] = int((~df["is_complete"]).sum())

    df = _finish(df, loaded_at)
    stats["rows_out"] = len(df)
    return df, stats


def clean_task_logs(df: pd.DataFrame, loaded_at) -> tuple[pd.DataFrame, dict]:
    stats = {"rows_in": len(df)}
    df = _strip_strings(df.copy())

    n = len(df)
    df = df[df["log_id"].notna() & df["task_id"].notna() & df["worker_id"].notna() & df["log_date"].notna()]
    stats["rows_dropped_null_key"] = n - len(df)

    n = len(df)
    df = df.drop_duplicates("log_id", keep="last")
    stats["duplicates_removed"] = n - len(df)

    n = len(df)
    df = df[df["duration_minutes"].fillna(0) > 0]
    stats["rows_dropped_nonpositive_duration"] = n - len(df)

    df = _finish(df, loaded_at)
    stats["rows_out"] = len(df)
    return df, stats
