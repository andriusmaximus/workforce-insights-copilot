"""SQL guardrails: parse, allowlist, rewrite. Defence in depth only: the authoritative controls
(row access policies, policy tags, per-role identities) belong to the data layer (component 4).

`check()` never executes anything. Order matters:
  1. validate the LLM's SQL (statement kind, functions, tables, columns, joins, metric forms)
  2. only then rewrite (star expansion, LIMIT, row-scope wrapper), so the checks see what the model
     wrote and the wrapper's own `@param` is not subject to the parameter ban.
Violations carry stable codes (nl2sql.models.E_*). Messages never name columns the role cannot see.
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SqlglotError
from sqlglot.optimizer.qualify import qualify

from nl2sql.config import NL2SQLConfig
from nl2sql.models import (E_COLUMN, E_DML, E_EMPTY_SQL, E_FORBIDDEN_SOURCE, E_FUNC, E_JOIN, E_METRIC,
                           E_MULTI, E_PARAM, E_PARSE, E_ROLE_ENTITY, E_SCOPE, E_TABLE, GuardResult,
                           Violation)
from semantic.model import SemanticModel, expand_tokens

DIALECT = "bigquery"
MAX_SQL_CHARS = 8000
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_INFO_SCHEMA = re.compile(r"information_schema", re.I)
_SAFE_ANONYMOUS: frozenset[str] = frozenset()          # unknown functions are rejected
_DANGEROUS_FUNCS = {"EXTERNAL_QUERY", "EXTERNAL_OBJECT_TRANSFORM", "APPENDS", "CHANGES"}
_DENY_FUNC_CLASSES = {"Predict", "FeaturesAtTime", "GenerateEmbedding", "VectorSearch", "GenerateText"}
_SET_OP = getattr(exp, "SetOperation", exp.Union)
_ROOT_TYPES = (exp.Select, _SET_OP)
_SCRIPTING = tuple(getattr(exp, n) for n in ("Command", "Declare") if hasattr(exp, n))


def _v(code: str, msg: str, fatal: bool = False) -> Violation:
    return Violation(code, msg, fatal)


def _clean(msg: str) -> str:
    return _ANSI.sub("", msg).strip().splitlines()[0][:200] if msg.strip() else "invalid SQL"


def _parts(t: exp.Table) -> list[str]:
    return [p for p in (t.catalog, t.db, t.name) if p]


def _scope_tables(select: exp.Select) -> list[exp.Table]:
    """Tables that belong directly to this SELECT's FROM/JOIN (not to nested selects)."""
    return [t for t in select.find_all(exp.Table) if t.find_ancestor(exp.Select) is select]


def _canonical(cfg: NL2SQLConfig, table: str) -> tuple[str, str, str]:
    project, dataset, name = table.split(".")
    return project, dataset, name


def check(sql: str, role: str, model: SemanticModel, cfg: NL2SQLConfig,
          claimed_metrics: tuple[str, ...] | list[str] = (), vendor_scope: str | None = None,
          metric_rules: bool = True) -> GuardResult:
    res = GuardResult(ok=False)
    sql = (sql or "").strip().rstrip(";").strip()
    if not sql:
        res.violations.append(_v(E_EMPTY_SQL, "no SQL was produced"))
        return res
    if len(sql) > MAX_SQL_CHARS:
        res.violations.append(_v(E_PARSE, f"SQL longer than {MAX_SQL_CHARS} characters"))
        return res
    if _INFO_SCHEMA.search(sql):
        res.violations.append(_v(E_FORBIDDEN_SOURCE, "metadata views are not available", fatal=True))
        return res
    if role not in model.roles:
        res.violations.append(_v(E_SCOPE, f"unknown role {role!r}", fatal=True))
        return res

    # ---- 1. parse + statement kind ----------------------------------------------------------
    try:
        stmts = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except (ParseError, SqlglotError) as ex:
        res.violations.append(_v(E_PARSE, _clean(str(ex))))
        return res
    if len(stmts) != 1:
        res.violations.append(_v(E_MULTI, "exactly one statement is allowed", fatal=len(stmts) > 1))
        return res
    tree = stmts[0]
    if not isinstance(tree, _ROOT_TYPES):
        res.violations.append(_v(E_DML, "only read-only SELECT queries are allowed", fatal=True))
        return res
    if any(tree.find_all(*_SCRIPTING)):
        res.violations.append(_v(E_DML, "scripting statements are not allowed", fatal=True))
        return res
    if any(tree.find_all(exp.Parameter, exp.Placeholder, exp.SessionParameter)):
        res.violations.append(_v(E_PARAM, "query parameters and system variables are not allowed; "
                                          "write literal values"))
        return res

    # ---- 2. functions -----------------------------------------------------------------------
    for f in tree.find_all(exp.Func):
        if isinstance(f, exp.Anonymous) and f.name.upper() not in _SAFE_ANONYMOUS:
            res.violations.append(_v(E_FUNC, f"function {f.name.upper()} is not allowed",
                                     fatal=f.name.upper() in _DANGEROUS_FUNCS))
        elif type(f).__name__ in _DENY_FUNC_CLASSES:
            res.violations.append(_v(E_FUNC, f"function {type(f).__name__} is not allowed", fatal=True))
    if res.violations:
        return res

    # ---- 3. tables --------------------------------------------------------------------------
    tokens = cfg.tokens
    curated = cfg.curated_dataset.lower()
    other_datasets = {cfg.cfg.raw.split(".")[-1].lower(), cfg.cfg.staging.split(".")[-1].lower(),
                      cfg.cfg.ops.split(".")[-1].lower()}
    project = cfg.cfg.project
    all_full = {expand_tokens(e.table, tokens).lower(): en for en, e in model.entities.items()}
    allowed = {full: en for full, en in all_full.items() if model.entity_allowed(role, en)
               and model.plain_columns(role, en)}
    short = {full.split(".")[-1]: full for full in all_full}
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    entity_tables: list[tuple[exp.Table, str]] = []

    for t in list(tree.find_all(exp.Table)):
        if not isinstance(t.this, exp.Identifier):
            res.violations.append(_v(E_FORBIDDEN_SOURCE, "table functions are not allowed", fatal=True))
            continue
        if t.args.get("version"):
            res.violations.append(_v(E_TABLE, "time travel (FOR SYSTEM_TIME) is not allowed"))
            continue
        parts = _parts(t)
        if len(parts) == 1 and parts[0].lower() in cte_names:
            continue                                            # reference to a CTE
        full = ".".join(parts).lower()
        if len(parts) == 1 and parts[0].lower() in short:       # unqualified entity name
            full = short[parts[0].lower()]
        elif len(parts) == 2 and parts[0].lower() == curated:
            full = f"{project}.{full}".lower()
        if full in allowed:
            en = allowed[full]
            p, d, n = _canonical(cfg, expand_tokens(model.entities[en].table, tokens))
            if (t.catalog, t.db, t.name) != (p, d, n):
                t.set("this", exp.to_identifier(n, quoted=True))
                t.set("db", exp.to_identifier(d, quoted=True))
                t.set("catalog", exp.to_identifier(p, quoted=True))
                res.rewrites.append(f"normalised table name to {p}.{d}.{n}")
            entity_tables.append((t, en))
            continue
        bits = full.split(".")
        if full in all_full:
            res.violations.append(_v(E_ROLE_ENTITY, f"table {parts[-1]} is not available for your role"))
        elif len(bits) == 3 and (bits[1] in other_datasets or bits[0] != project.lower()):
            res.violations.append(_v(E_FORBIDDEN_SOURCE, "only curated tables may be queried", fatal=True))
        else:
            avail = ", ".join(sorted(f.split(".")[-1] for f in allowed))
            res.violations.append(_v(E_TABLE, f"unknown table {parts[-1]!r}; available tables: {avail}"))
    if res.violations:
        return res
    if not entity_tables:
        res.violations.append(_v(E_TABLE, "query must read from at least one available table"))
        return res

    # ---- 4. columns (qualify against role-visible schema only) ------------------------------
    visible = model.visible_schema(role, tokens)
    schema: dict = {}
    for full, cols in visible.items():
        p, d, n = full.split(".")
        schema.setdefault(p, {}).setdefault(d, {})[n] = cols
    try:
        qualify(tree.copy(), dialect=DIALECT, schema=schema, validate_qualify_columns=True,
                quote_identifiers=False, expand_stars=False)
    except OptimizeError as ex:
        m = re.search(r"Column '([^']+)'", str(ex))
        what = f"unknown or unavailable column {m.group(1)!r}" if m else _clean(str(ex))
        res.violations.append(_v(E_COLUMN, f"{what}. Use only columns listed in the schema."))
        return res
    except SqlglotError as ex:
        res.violations.append(_v(E_COLUMN, _clean(str(ex))))
        return res
    bad = _hidden_column(tree, entity_tables, model, role)
    if bad:
        res.violations.append(_v(E_COLUMN, f"unknown or unavailable column {bad!r}. "
                                           f"Use only columns listed in the schema."))
        return res
    # whole-row references (`SELECT t FROM tbl t`, TO_JSON_STRING(t)) would expose hidden columns
    aliases = {t.alias_or_name.lower() for t, _ in entity_tables}
    for c in tree.find_all(exp.Column):
        if not c.table and c.name.lower() in aliases:
            res.violations.append(_v(E_COLUMN, "whole-row references are not allowed; list columns"))
            break
    if res.violations:
        return res

    # ---- 5. joins ---------------------------------------------------------------------------
    ent_of = {id(t): en for t, en in entity_tables}
    declared = {frozenset((j.left, j.right)) for j in model.joins}
    for sel in tree.find_all(exp.Select):
        for j in sel.args.get("joins") or []:
            if isinstance(j.this, exp.Unnest):
                continue
            if j.args.get("on") is None and j.args.get("using") is None:
                res.violations.append(_v(E_JOIN, "joins need an ON condition (no cross joins)"))
        ents = [ent_of[id(t)] for t in _scope_tables(sel) if id(t) in ent_of]
        uniq = list(dict.fromkeys(ents))
        if len(uniq) > 1:
            parent = {e: e for e in uniq}

            def find(x):
                while parent[x] != x:
                    x = parent[x]
                return x
            for a in uniq:
                for b in uniq:
                    if a != b and frozenset((a, b)) in declared:
                        parent[find(a)] = find(b)
            if len({find(e) for e in uniq}) > 1:
                res.violations.append(_v(E_JOIN, f"join between {', '.join(uniq)} is not a declared join"))
    if res.violations:
        return res

    # ---- 6. metric forms --------------------------------------------------------------------
    if metric_rules:
        verified, mv = _verify_metrics(tree, claimed_metrics, model, {en for _, en in entity_tables}, role)
        res.metrics_verified = verified
        if mv:
            res.violations.extend(mv)
            return res

    # ---- 7. rewrites: star expansion, LIMIT, row scope --------------------------------------
    star_err = _expand_stars(tree, entity_tables, model, role, res)
    if star_err:
        res.violations.append(star_err)
        return res
    tree = _apply_limit(tree, cfg.row_limit, res)

    rd = model.roles[role].row_scope_dimension
    if rd:
        if not vendor_scope:
            res.violations.append(_v(E_SCOPE, "this role requires a row scope, none was supplied",
                                     fatal=True))
            return res
        _wrap_scope(tree, entity_tables, model, role, rd, cfg, res)
        res.params[cfg.scope_param] = vendor_scope

    res.sql = tree.sql(dialect=DIALECT)
    res.ok = True
    return res


# ---------------------------------------------------------------------------------------------
def _hidden_column(tree, entity_tables, model: SemanticModel, role: str) -> str | None:
    """Independent of sqlglot's qualify (which does not strictly validate HAVING/QUALIFY): every
    Column node that names a hidden column of a table in scope is rejected, unless it refers to
    an output alias of the enclosing SELECT."""
    plain = {en: {c.lower() for c in model.plain_columns(role, en)} for _, en in entity_tables}
    allcols = {en: {c.lower() for c in model.entities[en].columns} for _, en in entity_tables}
    for col in tree.find_all(exp.Column):
        if isinstance(col.this, exp.Star):
            continue
        name = col.name.lower()
        scopes, node = [], col
        while True:
            node = node.find_ancestor(exp.Select)
            if node is None:
                break
            scopes.append(node)
        if any(e.alias and e.alias.lower() == name for sel in scopes for e in sel.expressions):
            continue
        cands = []
        for sel in scopes:
            for t, en in entity_tables:
                if t.find_ancestor(exp.Select) is sel and (not col.table or
                                                           t.alias_or_name.lower() == col.table.lower()):
                    cands.append(en)
        if cands and not any(name in plain[en] for en in cands) and any(name in allcols[en] for en in cands):
            return col.name
    return None


def _norm(node: exp.Expression) -> str:
    n = node.copy()
    # Rebuild every column as a bare, unquoted name. Clearing only table/db/catalog leaves a quoted column
    # that BigQuery renders as ``.`col`, so SUM(`p.d.t`.cost_usd) never matched the metric's SUM(cost_usd).
    for c in list(n.find_all(exp.Column)):
        bare = exp.column(c.name)
        if c is n:
            n = bare
        else:
            c.replace(bare)
    return n.sql(dialect=DIALECT).lower().replace(" ", "")


def _verify_metrics(tree, claimed, model: SemanticModel, entities_in_query: set[str], role: str
                    ) -> tuple[list[str], list[Violation]]:
    viol: list[Violation] = []
    ratio_cols = {m.column.lower() for m in model.metrics.values() if m.kind == "ratio" and m.column}
    for avg in tree.find_all(exp.Avg):
        if any(c.name.lower() in ratio_cols for c in avg.find_all(exp.Column)):
            viol.append(_v(E_METRIC, "never AVG a ratio metric; use its definition (ratio of sums)"))
            break
    for div in tree.find_all(exp.Div):
        if isinstance(div.this, exp.Sum) and (isinstance(div.expression, exp.Sum) or
                                              isinstance(div.expression, exp.Nullif)):
            viol.append(_v(E_METRIC, "write ratios as SAFE_DIVIDE(SUM(numerator), SUM(denominator))"))
            break
    cands = {_norm(n) for n in tree.find_all(exp.SafeDivide, exp.Sum)}
    plain_cols: set[tuple[str, bool]] = set()
    for c in tree.find_all(exp.Column):
        agg = c.find_ancestor(exp.AggFunc) is not None
        plain_cols.add((c.name.lower(), agg))
    verified: list[str] = []
    for name in dict.fromkeys(claimed):
        try:
            m = model.metric(name)
        except KeyError:
            viol.append(_v(E_METRIC, f"unknown metric {name!r}"))
            continue
        options = [(m.entity, m.numerator, m.denominator),
                   *((en, v["numerator"], v["denominator"]) for en, v in m.variants.items())]
        ok = False
        for en, num, den in options:
            if en not in entities_in_query:
                continue
            if m.kind == "native":
                ok = (m.column.lower(), False) in plain_cols
            else:
                try:
                    expected = _norm(sqlglot.parse_one(m.formula_for(num, den), read=DIALECT))
                except SqlglotError:
                    continue
                ok = expected in cands or (m.kind == "ratio" and m.column
                                           and (m.column.lower(), False) in plain_cols)
            if ok:
                break
        if ok:
            verified.append(m.name)
        else:
            ents = ", ".join(model.entities[en].table.split(".")[-1] for en, _, _ in options)
            viol.append(_v(E_METRIC, f"SQL does not use the definition of metric {m.name} "
                                     f"(formula: {m.formula}) on {ents}"))
    # metrics the SQL uses verbatim even if the model did not claim them: definitions shown to the
    # user come from the SQL, not from the model's say-so
    if not viol:
        from nl2sql.retrieval import metric_options
        for m in model.metrics.values():
            if m.name in verified or m.kind != "ratio":
                continue
            for en, num, den in metric_options(model, role, m):
                if en in entities_in_query and _norm(
                        sqlglot.parse_one(m.formula_for(num, den), read=DIALECT)) in cands:
                    verified.append(m.name)
                    break
    return verified, viol


def _expand_stars(tree, entity_tables, model: SemanticModel, role: str, res: GuardResult):
    by_id = {id(t): en for t, en in entity_tables}
    for sel in list(tree.find_all(exp.Select)):
        scope = _scope_tables(sel)
        has_subq = any(isinstance(s, exp.Subquery) and s.find_ancestor(exp.Select) is sel
                       for s in sel.find_all(exp.Subquery))
        new_exprs, changed = [], False
        for e in sel.expressions:
            star = e if isinstance(e, exp.Star) else (e.this if isinstance(e, exp.Column) and
                                                      isinstance(e.this, exp.Star) else None)
            if star is None or has_subq:
                new_exprs.append(e)
                continue
            if star.args.get("replace"):
                return _v(E_COLUMN, "SELECT * REPLACE is not supported; list columns")
            excluded = {x.name.lower() for x in (star.args.get("except_") or star.args.get("except") or [])}
            qual = e.table if isinstance(e, exp.Column) else None
            targets = [t for t in scope if id(t) in by_id and (not qual or t.alias_or_name == qual)]
            if not targets:
                new_exprs.append(e)
                continue
            for t in targets:
                for col in model.plain_columns(role, by_id[id(t)]):
                    if col.lower() not in excluded:
                        new_exprs.append(exp.column(col, table=t.alias_or_name))
            changed = True
        if changed:
            sel.set("expressions", new_exprs)
            res.rewrites.append("expanded SELECT * to the columns visible to the role")
    return None


def _apply_limit(tree, row_limit: int, res: GuardResult):
    if isinstance(tree, exp.Select):
        lim = tree.args.get("limit")
        cur = None
        if lim is not None and isinstance(lim.expression, exp.Literal) and lim.expression.is_int:
            cur = int(lim.expression.this)
        if cur is None or cur > row_limit:
            tree.set("limit", exp.Limit(expression=exp.Literal.number(row_limit)))
            res.rewrites.append(f"LIMIT set to {row_limit}")
        return tree
    wrapped = sqlglot.parse_one(f"SELECT * FROM (SELECT 1) AS _q LIMIT {row_limit}", read=DIALECT)
    wrapped.find(exp.Subquery).set("this", tree)
    res.rewrites.append(f"wrapped set operation with LIMIT {row_limit}")
    return wrapped


def _wrap_scope(tree, entity_tables, model: SemanticModel, role: str, dim: str,
                cfg: NL2SQLConfig, res: GuardResult) -> None:
    for t, en in entity_tables:
        vcol = model.dimension_column(en, dim)
        cols = ", ".join(model.plain_columns(role, en))
        alias = t.alias_or_name
        inner = sqlglot.parse_one(f"SELECT {cols} FROM x WHERE {vcol} = @{cfg.scope_param}", read=DIALECT)
        src = t.copy()
        src.set("alias", None)
        inner.find(exp.Table).replace(src)
        t.replace(inner.subquery(alias=alias))
    res.rewrites.append(f"row scope applied on {dim}")
