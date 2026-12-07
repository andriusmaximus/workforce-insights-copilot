"""Consistency checks for the semantic layer. `python -m semantic.validate` prints problems."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import sqlglot
from sqlglot import exp

from semantic.compiler import compile_metric
from semantic.model import (KINDS, MASKS, SENSITIVITY_ORDER, SemanticModel, expand_tokens,
                            sens_rank)

ROOT = Path(__file__).resolve().parent.parent
DUMMY = {t: f"p.{t}" for t in ("project", "raw", "staging", "curated", "ops")}
DIALECT = "bigquery"


def _cols(expr_sql: str) -> set[str]:
    return {c.name for c in sqlglot.parse_one(expr_sql, read=DIALECT).find_all(exp.Column)}


def _outputs(select: exp.Select, ctes: dict[str, exp.Select]) -> dict[str, exp.Expression | None]:
    """Output column name -> defining expression, expanding `*` / `t.*` through CTEs."""
    out: dict[str, exp.Expression | None] = {}
    for e in select.expressions:
        star = isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star))
        if star:
            qual = e.table if isinstance(e, exp.Column) else None
            for t in select.find_all(exp.Table):
                if t.name in ctes and (qual is None or qual in (t.alias_or_name, t.name)):
                    out.update(_outputs(ctes[t.name], ctes))
                    break
        else:
            out[e.alias_or_name] = e.this if isinstance(e, exp.Alias) else e
    return out


def ddl_outputs(root: Path, entity: str) -> dict[str, exp.Expression | None] | None:
    """Output columns of an entity written by Python (component 5): the CREATE TABLE column list in sql/ddl/ml.sql."""
    path = root / "sql" / "ddl" / "ml.sql"
    if not path.exists():
        return None
    for stmt in sqlglot.parse(expand_tokens(path.read_text(), DUMMY), read=DIALECT):
        if isinstance(stmt, exp.Create) and stmt.this is not None and getattr(stmt.this.this, "name", None) == entity:
            return {c.name: None for c in stmt.this.expressions if isinstance(c, exp.ColumnDef)}
    return None


def mart_outputs(root: Path, entity: str) -> dict[str, exp.Expression | None]:
    if not (root / "sql" / "marts" / f"{entity}.sql").exists():
        ddl = ddl_outputs(root, entity)
        if ddl is not None:
            return ddl
    sql = expand_tokens((root / "sql" / "marts" / f"{entity}.sql").read_text(), DUMMY)
    stmt = sqlglot.parse_one(sql, read=DIALECT)
    sel = stmt.expression if isinstance(stmt, exp.Create) else stmt
    ctes = {c.alias: c.this for c in sel.ctes}
    return _outputs(sel, ctes)


def _strip(e: exp.Expression) -> str:
    e = e.copy()
    for c in e.find_all(exp.Column):
        c.set("table", None)
    return e.sql(dialect=DIALECT)


def validate(model: SemanticModel, root: Path = ROOT) -> list[str]:
    errs: list[str] = []
    add = errs.append

    # entities / columns
    for en, e in model.entities.items():
        for g in (*e.grain, *e.cluster, *([e.time_column] if e.time_column else [])):
            if g not in e.columns:
                add(f"{en}: grain/cluster/time column {g!r} not in columns")
        for c in e.columns.values():
            if c.sensitivity not in SENSITIVITY_ORDER:
                add(f"{en}.{c.name}: bad sensitivity {c.sensitivity!r}")
            elif c.mask not in MASKS:
                add(f"{en}.{c.name}: bad mask {c.mask!r}")
            elif sens_rank(c.sensitivity) >= sens_rank("confidential") and c.mask == "none":
                add(f"{en}.{c.name}: {c.sensitivity} column needs a mask policy")
            if not c.description:
                add(f"{en}.{c.name}: missing description")
        pii = {n for cols in model.restricted.values() for n in cols}
        for leaked in pii & set(e.columns):
            add(f"{en}: PII column {leaked!r} must not be in curated")
        try:
            outs = mart_outputs(root, en)
        except Exception as ex:                       # noqa: BLE001 - report, don't crash
            add(f"{en}: cannot parse mart SQL: {ex}")
        else:
            if set(outs) != set(e.columns):
                add(f"{en}: columns differ from mart SQL: only-yaml={sorted(set(e.columns) - set(outs))} "
                    f"only-sql={sorted(set(outs) - set(e.columns))}")

    # dimensions
    for dn, d in model.dimensions.items():
        if not d.curated and d.columns:
            add(f"dimension {dn}: non-curated dimension must have no columns")
        for en, col in d.columns.items():
            if en not in model.entities or col not in model.entities[en].columns:
                add(f"dimension {dn}: {en}.{col} does not exist")

    # metrics
    idx = model.term_index()
    for mn, m in model.metrics.items():
        e = model.entities.get(m.entity)
        if e is None:
            add(f"metric {mn}: unknown entity {m.entity}")
            continue
        if m.kind not in KINDS:
            add(f"metric {mn}: bad kind {m.kind}")
            continue
        needs = ["numerator", "denominator"] if m.kind == "ratio" else ["column"]
        for f in needs:
            if not getattr(m, f):
                add(f"metric {mn}: {m.kind} metric needs {f}")
        if m.column and m.column not in e.columns:
            add(f"metric {mn}: column {m.column} not in {m.entity}")
        for f in ("numerator", "denominator"):
            expr = getattr(m, f)
            if expr:
                try:
                    missing = _cols(expr) - set(e.columns)
                except Exception as ex:               # noqa: BLE001
                    add(f"metric {mn}: cannot parse {f}: {ex}")
                    continue
                if missing:
                    add(f"metric {mn}: {f} uses unknown columns {sorted(missing)}")
        if m.variants and m.kind != "ratio":
            add(f"metric {mn}: only ratio metrics can have variants")
        for ven, v in m.variants.items():
            ve = model.entities.get(ven)
            if ve is None or ven == m.entity:
                add(f"metric {mn}: bad variant entity {ven}")
                continue
            for f in ("numerator", "denominator"):
                try:
                    missing = _cols(v[f]) - set(ve.columns)
                except Exception as ex:               # noqa: BLE001
                    add(f"metric {mn}: variant {ven} cannot parse {f}: {ex}")
                    continue
                if missing:
                    add(f"metric {mn}: variant {ven} {f} uses unknown columns {sorted(missing)}")
            if m.default_time_window and not ve.time_column:
                add(f"metric {mn}: variant {ven} has no time column for the default window")
        if m.default_time_window and not e.time_column:
            add(f"metric {mn}: default_time_window on entity without time column")
        if m.valid_range and not m.valid_range[0] < m.valid_range[1]:
            add(f"metric {mn}: bad valid_range")
        if m.kind == "ratio" and m.column and m.check_against_mart:
            expr = mart_outputs(root, m.entity).get(m.column) if (root / "sql" / "marts" / f"{m.entity}.sql").exists() else None
            want = f"SAFE_DIVIDE({m.numerator}, {m.denominator})"
            if expr is None or _strip(expr) != _strip(sqlglot.parse_one(want, read=DIALECT)):
                add(f"metric {mn}: definition drifted from mart column {m.column}: "
                    f"mart={_strip(expr) if expr is not None else None} yaml={want}")
    for term, who in idx.items():
        if len(who) > 1 and term not in model.ambiguous_terms:
            add(f"term {term!r} names several metrics {sorted(who)} and is not declared ambiguous")
    for term, spec in model.ambiguous_terms.items():
        cands = {spec["default"], *spec.get("alternatives", [])}
        if not cands <= set(model.metrics):
            add(f"ambiguous term {term}: unknown metrics {sorted(cands - set(model.metrics))}")

    # joins
    for j in model.joins:
        if j.left not in model.entities or j.right not in model.entities:
            add(f"join {j.name}: unknown entity")
            continue
        L, R = model.entities[j.left], model.entities[j.right]
        cross = False
        for lk, rk in j.keys:
            if lk not in L.columns or rk not in R.columns:
                add(f"join {j.name}: key {lk}={rk} missing")
                continue
            lg = L.time_grain if lk == L.time_column else None
            rg = R.time_grain if rk == R.time_column else None
            cross = cross or (lg != rg)
        if cross:
            if not j.rollup:
                add(f"join {j.name}: cross-grain join needs a rollup")
            else:
                side = L if j.rollup["side"] == "left" else R
                if _cols(j.rollup["expr"]) - set(side.columns):
                    add(f"join {j.name}: rollup uses unknown columns")

    # policies
    for rn, r in model.roles.items():
        if r.max_sensitivity not in SENSITIVITY_ORDER:
            add(f"role {rn}: bad max_sensitivity")
        if r.row_scope_dimension and r.row_scope_dimension not in model.dimensions:
            add(f"role {rn}: unknown row_scope dimension")
        for en in model.entities:
            if any(a == "plain" and model.entities[en].columns[c].sensitivity == "pii"
                   for c, a in model.column_access(rn, en).items()):
                add(f"role {rn}: sees PII in {en}")

    errs += validate_enforcement(model)

    # examples compile
    for x in model.examples:
        try:
            compile_metric(model, x.metric, x.group_by, order=x.order, limit=x.limit)
        except Exception as ex:                       # noqa: BLE001
            add(f"example {x.question!r}: {ex}")
    return errs


def validate_enforcement(model: SemanticModel) -> list[str]:
    """Policy intent must be enforceable: every role has an identity, every sensitive column a tag,
    and every scoped role a row-policy column on each entity it may read."""
    errs: list[str] = []
    seen: dict[str, str] = {}
    for rn, r in model.roles.items():
        if not r.principal:
            errs.append(f"role {rn}: no principal")
            continue
        if bool(r.row_scope_dimension) != ("{scope}" in r.principal):
            errs.append(f"role {rn}: principal must contain {{scope}} exactly when the role is row-scoped")
        if not re.fullmatch(r"[a-z][a-z0-9{}-]{4,29}", r.principal.replace("{scope}", "v001")):
            errs.append(f"role {rn}: principal {r.principal!r} is not a valid service-account id")
        if r.principal in seen:
            errs.append(f"roles {seen[r.principal]} and {rn} share principal {r.principal!r}")
        seen[r.principal] = rn
        if r.row_scope_dimension:
            dim = model.dimensions.get(r.row_scope_dimension)
            for en in model.entities:
                if model.entity_allowed(rn, en) and (dim is None or en not in dim.columns):
                    errs.append(f"role {rn}: may read {en} but it has no {r.row_scope_dimension} column")
        try:
            re.compile(r.scope_pattern)
        except re.error:
            errs.append(f"role {rn}: bad scope pattern")
    tagged = set(model.taxonomy.tags) if model.taxonomy else set()
    for t in tagged - set(SENSITIVITY_ORDER):
        errs.append(f"taxonomy: unknown sensitivity {t!r}")
    for en, e in model.entities.items():
        for c in e.columns.values():
            if c.sensitivity in SENSITIVITY_ORDER and sens_rank(c.sensitivity) >= sens_rank("confidential") \
                    and c.sensitivity not in tagged:
                errs.append(f"{en}.{c.name}: {c.sensitivity} column has no policy tag in the taxonomy")
    return errs


def main() -> int:
    from semantic.loader import load
    model = load()
    errs = validate(model)
    if "--bq" in sys.argv:
        from semantic.validate_bq import validate_bq
        errs += validate_bq(model)
    for e in errs:
        print("ERROR", e)
    print("semantic layer OK" if not errs else f"{len(errs)} problem(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
