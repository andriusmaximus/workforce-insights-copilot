"""Component 7: chart selection and spec safety. Offline."""
import json
from pathlib import Path

import pytest

from nl2sql.charts import VEGA_LITE_SCHEMA, build_chart

GOLD = Path(__file__).resolve().parents[1] / "eval" / "gold_results.json"
FORBIDDEN_KEYS = {"url", "href", "image", "loader", "expr", "calculate", "signals"}


def walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)


def rows_of(cols, *tuples):
    return [dict(zip(cols, t)) for t in tuples]


def kind(cols, rows, types=None, mu=None, **kw):
    r = build_chart(cols, types, rows, mu or [], **kw)
    return r["type"] if r else None


def test_empty_is_none():
    assert build_chart(["a"], None, []) is None
    assert build_chart([], None, [{}]) is None


def test_shapes():
    # SN -> bar
    assert kind(["v", "n"], rows_of(["v", "n"], ("A", 1), ("B", 2))) == "bar"
    # one row, one measure -> kpi
    assert kind(["n"], [{"n": 5}]) == "kpi"
    # DN -> line (typed and untyped ISO strings)
    d = rows_of(["w", "n"], ("2025-01-06", 1), ("2025-01-13", 2))
    assert kind(["w", "n"], d) == "line"
    assert kind(["w", "n"], d, types=["DATE", "FLOAT"]) == "line"
    # S only, SD, SNN, SNNN, DNN, one row several measures -> table
    assert kind(["v"], rows_of(["v"], ("A",), ("B",))) == "table"
    assert kind(["v", "w"], rows_of(["v", "w"], ("A", "2025-01-06"), ("B", "2025-01-13"))) == "table"
    assert kind(["v", "a", "b"], rows_of(["v", "a", "b"], ("A", 1, 2), ("B", 3, 4))) == "table"
    assert kind(["v", "a", "b", "c"], rows_of(["v", "a", "b", "c"], ("A", 1, 2, 3), ("B", 3, 4, 5))) == "table"
    assert kind(["w", "a", "b"], rows_of(["w", "a", "b"], ("2025-01-06", 1, 2), ("2025-01-13", 3, 4))) == "table"
    assert kind(["a", "b"], [{"a": 1, "b": 2}]) == "table"


def test_ordinal_numeric_is_an_axis_not_a_measure():
    r = rows_of(["months_since_start", "ret"], (0, 1.0), (1, 0.9), (2, 0.8))
    assert kind(["months_since_start", "ret"], r) == "line"


def test_mixed_or_null_date_column_is_not_temporal():
    r = rows_of(["k", "n"], ("2025-01-06", 1), ("not a date", 2), (None, 3))
    assert kind(["k", "n"], r) == "bar"
    r = rows_of(["k", "n"], ("2025-01-06", 1), (None, 2))
    assert kind(["k", "n"], r) == "line"


def test_bigquery_type_names_both_styles():
    r = rows_of(["v", "n"], ("A", 1), ("B", 2))
    for t in (["STRING", "INTEGER"], ["STRING", "INT64"], ["STRING", "FLOAT64"], ["STRING", "NUMERIC"]):
        assert kind(["v", "n"], r, types=t) == "bar"
    assert kind(["v", "n"], r, types=["STRING", "ARRAY"]) == "table"
    assert kind(["w", "n"], rows_of(["w", "n"], ("a", 1), ("b", 2)), types=["TIMESTAMP", "FLOAT"]) == "line"


def test_nested_values_fall_back_to_table():
    assert kind(["v", "n"], rows_of(["v", "n"], ("A", [1]), ("B", [2]))) == "table"


def test_bar_orientation_and_top_n():
    few = rows_of(["v", "n"], *[(f"V{i}", i) for i in range(5)])
    assert build_chart(["v", "n"], None, few)["vega_lite"]["encoding"]["x"]["field"] == "c0"
    many = rows_of(["v", "n"], *[(f"V{i}", i) for i in range(40)])
    r = build_chart(["v", "n"], None, many)
    assert r["vega_lite"]["encoding"]["y"]["field"] == "c0"           # horizontal
    assert len(r["vega_lite"]["data"]["values"]) == 25
    assert "top 25 of 40" in r["note"]
    assert max(v["c1"] for v in r["vega_lite"]["data"]["values"]) == 39


def test_grouped_line_series_cap():
    ok = rows_of(["w", "v", "n"], *[(f"2025-01-{d:02d}", f"V{s}", d) for d in (6, 13) for s in range(3)])
    assert kind(["w", "v", "n"], ok) == "line"
    many = rows_of(["w", "v", "n"], *[(f"2025-01-{d:02d}", f"V{s}", d) for d in (6, 13) for s in range(12)])
    r = build_chart(["w", "v", "n"], None, many)
    assert r["type"] == "table" and "series" in r["note"]


def test_row_cap_and_truncation():
    big = rows_of(["v", "n"], *[(f"V{i}", i) for i in range(1000)])
    r = build_chart(["v", "n"], None, big)
    assert r["type"] == "table" and r["truncated"] and r["vega_lite"] is None
    cut = rows_of(["v", "n"], *[(f"V{i}", i) for i in range(30)])
    r = build_chart(["v", "n"], None, cut, row_limit=30)
    assert r["truncated"] and "cut off" in r["note"]


def test_format_only_on_exact_metric_name():
    r = rows_of(["v", "attrition_rate"], ("A", 0.1), ("B", 0.2))
    mu = [{"name": "attrition_rate", "unit": "ratio"}]
    assert build_chart(["v", "attrition_rate"], None, r, mu)["vega_lite"]["encoding"]["y"]["axis"]["format"] == ".1%"
    r2 = rows_of(["v", "x"], ("A", 0.1), ("B", 0.2))
    assert build_chart(["v", "x"], None, r2, mu)["vega_lite"]["encoding"]["y"]["axis"]["format"] == ",.2~f"


def test_scrubs_cells_and_titles_and_uses_safe_field_names():
    cols = ["vendor.name", "we@ird https://evil.example/x"]
    r = rows_of(cols, ("![i](https://evil.example/p.png)", 1), ("bob@example.com", 2))
    spec = build_chart(cols, None, r)["vega_lite"]
    blob = json.dumps(spec)
    assert "evil.example" not in blob and "bob@example.com" not in blob
    assert all(v for v in spec["data"]["values"])
    assert set(spec["data"]["values"][0]) == {"c0", "c1"}            # no user-controlled field names


def _gold_cases():
    if not GOLD.exists():
        return []
    data = json.loads(GOLD.read_text())
    return [(cid, v) for cid, variants in data["cases"].items() for v in variants]


@pytest.mark.parametrize("cid,res", _gold_cases())
def test_gold_snapshot_specs_are_safe(cid, res):
    cols = res["columns"]
    out = build_chart(cols, None, res["rows"])
    if out is None:
        assert not res["rows"]
        return
    assert out["type"] in {"bar", "line", "kpi", "table"}
    spec = out["vega_lite"]
    if spec is None:
        return
    json.loads(json.dumps(spec))
    assert spec["$schema"] == VEGA_LITE_SCHEMA
    assert not (set(walk(spec)) & FORBIDDEN_KEYS)
    assert list(spec["data"]) == ["values"]
    fields = {k for v in spec["data"]["values"] for k in v}
    assert fields <= {f"c{i}" for i in range(len(cols))}
    used = {e["field"] for e in spec["encoding"].values() if isinstance(e, dict) and "field" in e}
    assert used <= fields


def test_id_and_name_columns_chart_by_name_with_id_in_tooltip():
    cols = ["vendor_id", "vendor_name", "cost"]
    r = rows_of(cols, ("V1", "Acme", 3.0), ("V2", "Beta", 2.0))
    out = build_chart(cols, ["STRING", "STRING", "FLOAT"], r)
    assert out["type"] == "bar"
    enc = out["vega_lite"]["encoding"]
    assert enc["x"]["field"] == "c1"
    assert {t["field"] for t in enc["tooltip"]} == {"c0", "c1", "c2"}


def test_constant_text_columns_are_ignored_in_a_time_series():
    cols = ["vendor_id", "vendor_name", "week", "cph"]
    r = rows_of(cols, *[("V1", "Acme", f"2025-01-{d:02d}", float(d)) for d in (6, 13, 20)])
    out = build_chart(cols, ["STRING", "STRING", "DATE", "FLOAT"], r)
    assert out["type"] == "line" and "color" not in out["vega_lite"]["encoding"]
