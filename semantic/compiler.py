"""metric + dimensions + filters -> BigQuery SQL. The only place metric SQL is produced."""
from __future__ import annotations

from dataclasses import dataclass, field

from semantic.model import SemanticModel, expand_tokens

_UNITS = {"DAY", "WEEK", "MONTH", "QUARTER"}


@dataclass(frozen=True)
class Compiled:
    sql: str
    params: dict = field(default_factory=dict)   # named query parameters (@name)


def _choose_entity(model: SemanticModel, m, dims, force: str | None = None):
    """Primary entity if it carries every requested dimension, else the first variant that does
    (same definition, row-level source). Raises the primary entity's error if none fits."""
    options = [(m.entity, m.numerator, m.denominator)]
    options += [(en, v["numerator"], v["denominator"]) for en, v in m.variants.items()]
    if force:
        options = [o for o in options if o[0] == force]
        if not options:
            raise ValueError(f"{m.name} has no source entity {force!r}")
    first_err: Exception | None = None
    for en, num, den in options:
        try:
            for d in dims:
                model.dimension_column(en, d)
        except ValueError as ex:
            first_err = first_err or ex
            continue
        return model.entities[en], num, den
    raise first_err  # type: ignore[misc]


def compile_metric(model: SemanticModel, metric: str, group_by=(), filters: dict | None = None,
                   time_window: dict | str | None = None, order: str | None = None,
                   limit: int | None = None, tokens: dict[str, str] | None = None,
                   entity: str | None = None) -> Compiled:
    """`time_window`: None -> metric default; "all" -> none; {"periods": n, "unit": "WEEK"} -> last
    n periods ending at the latest data; {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"} (either)."""
    m = model.metric(metric)
    wanted = [*group_by, *(filters or {})]
    e, num, den = _choose_entity(model, m, wanted, entity)
    table = f"`{e.table}`"
    gcols = [model.dimension_column(e.name, d) for d in group_by]

    if m.kind == "native":
        missing = [g for g in e.grain if g not in gcols]
        if missing:
            raise ValueError(f"{m.name} is a window/rank metric, only valid at its native grain; "
                             f"group_by must include {list(e.grain)} (missing {missing})")
        select = [*gcols, f"{m.column} AS {m.name}"]
        group_sql = ""
    else:
        formula = m.formula_for(num, den) if m.kind == "ratio" else m.formula
        select = [*gcols, f"{formula} AS {m.name}"]
        group_sql = f"\nGROUP BY {', '.join(gcols)}" if gcols else ""

    where: list[str] = []
    params: dict = {}
    for i, (dim, val) in enumerate((filters or {}).items()):
        col = model.dimension_column(e.name, dim)
        key = f"f{i}"
        if isinstance(val, (list, tuple)):
            where.append(f"{col} IN UNNEST(@{key})")
            params[key] = list(val)
        else:
            where.append(f"{col} = @{key}")
            params[key] = val

    tw = m.default_time_window if time_window is None else time_window
    if tw and tw != "all":
        tc = e.time_column
        if tc is None:
            if time_window is not None:
                raise ValueError(f"{e.name} has no time column; cannot apply a time window")
        elif "periods" in tw:
            n, unit = int(tw["periods"]), str(tw["unit"]).upper()
            if n < 1 or unit not in _UNITS:
                raise ValueError(f"bad time window: {tw}")
            where.append(f"{tc} >= DATE_SUB((SELECT MAX({tc}) FROM {table}), INTERVAL {n - 1} {unit})")
        else:
            if tw.get("start"):
                where.append(f"{tc} >= @tw_start")
                params["tw_start"] = tw["start"]
            if tw.get("end"):
                where.append(f"{tc} <= @tw_end")
                params["tw_end"] = tw["end"]

    sql = f"SELECT {', '.join(select)}\nFROM {table}"
    if where:
        sql += "\nWHERE " + "\n  AND ".join(where)
    sql += group_sql
    if order:
        if order.lower() not in ("asc", "desc"):
            raise ValueError("order must be 'asc' or 'desc'")
        sql += f"\nORDER BY {m.name} {order.upper()} NULLS LAST"
    if limit is not None:
        sql += f"\nLIMIT {int(limit)}"
    if tokens:
        sql = expand_tokens(sql, tokens)
    return Compiled(sql=sql, params=params)
