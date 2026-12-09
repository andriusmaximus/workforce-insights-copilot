"""Component 7: deterministic chart selection and Vega-Lite spec building.

Pure functions, no I/O. The model never writes a spec: the shape of the result (column kinds, row
count) picks one of a few fixed templates, and the spec carries only inline data. Everything that
comes from the result (column names, string cells) is untrusted and scrubbed first.

Call this after `NL2SQLAgent.answer()` returns, on the returned `Answer`: an audit failure has then
already withheld columns and rows, so there is nothing left to chart.
"""
from __future__ import annotations

import re
from typing import Any

from nl2sql.agent import scrub_narration

VEGA_LITE_SCHEMA = "https://vega.github.io/schema/vega-lite/v5.json"
MAX_POINTS = 500              # above this, a table is more honest than a chart
MAX_BARS = 25
HORIZONTAL_ABOVE = 8
MAX_SERIES = 8

# BigQuery returns legacy names from the client library (INTEGER, FLOAT, BOOLEAN) and standard ones
# (INT64, FLOAT64, BOOL) in DDL, so accept both.
_MEASURE = {"INTEGER", "INT64", "FLOAT", "FLOAT64", "NUMERIC", "BIGNUMERIC", "DECIMAL", "BIGDECIMAL"}
_TEMPORAL = {"DATE", "DATETIME", "TIMESTAMP"}
_CATEGORY = {"STRING", "BOOLEAN", "BOOL"}
_NESTED = {"RECORD", "STRUCT", "ARRAY", "JSON"}

# Numeric columns that are positions on an axis, not quantities to sum or compare.
ORDINAL_NAMES = {"months_since_start", "weeks_since_start", "week_number", "month_number", "year", "quarter"}

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ][\d:.]+(Z|[+-]\d{2}:?\d{2})?)?$")

# Number formats by metric unit (d3-format). Only used on an exact column == metric name match.
_UNIT_FORMAT = {
    "ratio": ".1%", "ratio_points": ",.2~f", "usd": "$,.0f", "usd_per_hour": "$,.2f",
    "hours": ",.1f", "count": ",.0f", "workers": ",.0f", "rank": "d",
}
_NEUTRAL_FORMAT = ",.2~f"


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _kind(name: str, declared: str | None, values: list[Any]) -> str:
    """measure | temporal | ordinal | category | nested"""
    present = [v for v in values if v is not None]
    if any(isinstance(v, (list, dict)) for v in present):
        return "nested"
    t = (declared or "").upper()
    if t in _NESTED:
        return "nested"
    if t in _TEMPORAL:
        return "temporal"
    if t in _CATEGORY:
        return "category"
    numeric = t in _MEASURE or (not t and present and all(_is_num(v) for v in present))
    if numeric:
        return "ordinal" if name.lower() in ORDINAL_NAMES else "measure"
    # Untyped strings: temporal only if every non-null value is an ISO date.
    if not t and present and all(isinstance(v, str) and _ISO_DATE.match(v) for v in present):
        return "temporal"
    return "category"


def _clean(v: Any) -> Any:
    return scrub_narration(v) if isinstance(v, str) else v


def _title(name: str) -> str:
    return scrub_narration(name).replace("_", " ")[:60]


def _formats(columns: list[str], metrics_used: list[dict]) -> dict[str, str]:
    by_name = {m.get("name"): m.get("unit") for m in metrics_used or []}
    return {c: _UNIT_FORMAT[by_name[c]] for c in columns if by_name.get(c) in _UNIT_FORMAT}


def _result(kind: str, spec: dict | None, note: str = "", truncated: bool = False) -> dict:
    return {"type": kind, "vega_lite": spec, "note": note, "truncated": truncated}


def build_chart(columns: list[str], types: list[str] | None, rows: list[dict],
                metrics_used: list[dict] | None = None, row_limit: int = 1000) -> dict | None:
    """Return {type, vega_lite, note, truncated}. `type` is bar|line|kpi|table; `vega_lite` is None
    for kpi and table (the UI renders those as text). None when there is nothing to show."""
    if not columns or not rows:
        return None
    types = types if types and len(types) == len(columns) else [None] * len(columns)
    truncated = len(rows) >= row_limit
    cut = f"Results may be cut off at {row_limit} rows." if truncated else ""

    kinds = [_kind(c, t, [r.get(c) for r in rows]) for c, t in zip(columns, types)]
    idx = {k: [i for i, kk in enumerate(kinds) if kk == k] for k in ("measure", "temporal", "ordinal", "category", "nested")}
    axis = idx["temporal"] + idx["ordinal"]
    # Live results usually carry an id and a name for the same entity, and often a column that is the
    # same on every row (a single-vendor filter). Constant columns are dropped; of the varying text
    # columns the *_name one labels the mark and the others go to the tooltip.
    varying = [i for i in idx["category"] if len({r.get(columns[i]) for r in rows}) > 1]
    label = next((i for i in varying if columns[i].lower().endswith("name")), varying[0] if varying else None)
    extras = [i for i in varying if i != label][:2]

    if idx["nested"]:
        return _result("table", None, cut, truncated)
    if len(rows) == 1:
        if len(columns) == 1 and len(idx["measure"]) == 1:
            return _result("kpi", None, cut, truncated)
        return _result("table", None, cut, truncated)
    if len(rows) > MAX_POINTS:
        return _result("table", None, f"{len(rows)} rows: shown as a table. {cut}".strip(), truncated)
    if len(idx["measure"]) != 1:
        return _result("table", None, cut, truncated)

    m = idx["measure"][0]
    fmt = _formats(columns, metrics_used or []).get(columns[m], _NEUTRAL_FORMAT)

    def data(sel: list[int]) -> list[dict]:
        return [{f"c{i}": _clean(r.get(columns[i])) for i in sel} for r in rows]

    def mfield(i: int) -> dict:
        return {"field": f"c{i}", "type": "quantitative", "title": _title(columns[i]), "axis": {"format": fmt}}

    base = {"$schema": VEGA_LITE_SCHEMA, "width": "container", "height": 300, "config": {"view": {"stroke": None}}}

    if len(axis) == 1:
        x = axis[0]
        enc = {"x": {"field": f"c{x}", "type": "temporal" if kinds[x] == "temporal" else "ordinal",
                     "title": _title(columns[x])},
               "y": mfield(m),
               "tooltip": [{"field": f"c{x}", "title": _title(columns[x])},
                           {"field": f"c{m}", "title": _title(columns[m]), "format": fmt}]}
        sel = [x, m]
        if label is not None:
            c = label
            if len({r.get(columns[c]) for r in rows}) > MAX_SERIES:
                return _result("table", None, f"More than {MAX_SERIES} series: shown as a table. {cut}".strip(), truncated)
            enc["color"] = {"field": f"c{c}", "type": "nominal", "title": _title(columns[c])}
            enc["tooltip"].insert(1, {"field": f"c{c}", "title": _title(columns[c])})
            for e in extras:
                enc["tooltip"].insert(2, {"field": f"c{e}", "title": _title(columns[e])})
            sel = [x, c, m] + extras
        spec = {**base, "data": {"values": data(sel)}, "mark": {"type": "line", "point": True}, "encoding": enc}
        return _result("line", spec, cut, truncated)

    if not axis and label is not None:
        c = label
        shown, note = rows, cut
        if len(rows) > MAX_BARS:
            shown = sorted((r for r in rows if _is_num(r.get(columns[m]))),
                           key=lambda r: r[columns[m]], reverse=True)[:MAX_BARS]
            note = f"Showing top {MAX_BARS} of {len(rows)}. {cut}".strip()
        horizontal = len(shown) > HORIZONTAL_ABOVE
        cat = {"field": f"c{c}", "type": "nominal", "title": _title(columns[c]),
               "sort": "-x" if horizontal else "-y"}
        enc = {"y": cat, "x": mfield(m)} if horizontal else {"x": cat, "y": mfield(m)}
        enc["tooltip"] = ([{"field": f"c{c}", "title": _title(columns[c])}]
                          + [{"field": f"c{e}", "title": _title(columns[e])} for e in extras]
                          + [{"field": f"c{m}", "title": _title(columns[m]), "format": fmt}])
        values = [{f"c{i}": _clean(r.get(columns[i])) for i in [c, m] + extras} for r in shown]
        spec = {**base, "data": {"values": values}, "mark": "bar", "encoding": enc}
        return _result("bar", spec, note, truncated)

    return _result("table", None, cut, truncated)
