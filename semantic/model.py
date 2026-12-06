"""Typed view of the YAML files. Pure Python: no BigQuery, pandas or pipeline imports."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SENSITIVITY_ORDER = ["public", "internal", "confidential", "pseudonymous", "pii"]
MASKS = {"none", "hash", "redact", "block"}
KINDS = {"sum", "ratio", "native"}
TOKEN_RE = re.compile(r"\{(project|raw|staging|curated|ops)\}")


def expand_tokens(sql: str, tokens: dict[str, str]) -> str:
    return TOKEN_RE.sub(lambda m: tokens[m.group(1)], sql)


def norm_term(term: str) -> str:
    return re.sub(r"[\s\-]+", "_", term.strip().lower())


def sens_rank(sensitivity: str) -> int:
    return SENSITIVITY_ORDER.index(sensitivity)


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    description: str
    sensitivity: str
    mask: str


@dataclass(frozen=True)
class Entity:
    name: str
    table: str
    description: str
    grain: tuple[str, ...]
    time_column: str | None
    time_grain: str | None
    partition: str | None
    cluster: tuple[str, ...]
    columns: dict[str, Column]


@dataclass(frozen=True)
class Dimension:
    name: str
    description: str
    curated: bool
    columns: dict[str, str]          # entity -> column


@dataclass(frozen=True)
class Metric:
    name: str
    entity: str
    kind: str
    description: str
    unit: str
    synonyms: tuple[str, ...]
    column: str | None = None
    numerator: str | None = None
    denominator: str | None = None
    default_time_window: dict | None = None
    valid_range: tuple[float, float] | None = None
    check_against_mart: bool = True
    variants: dict = field(default_factory=dict)   # entity -> {numerator, denominator}

    @property
    def rollup(self) -> str:
        return {"sum": "sum", "ratio": "ratio_of_sums", "native": "none"}[self.kind]

    @property
    def formula(self) -> str:
        return self.formula_for(self.numerator, self.denominator)

    def formula_for(self, numerator: str | None, denominator: str | None) -> str:
        if self.kind == "ratio":
            return f"SAFE_DIVIDE(SUM({numerator}), SUM({denominator}))"
        if self.kind == "sum":
            return f"SUM({self.column})"
        return str(self.column)


@dataclass(frozen=True)
class Join:
    name: str
    left: str
    right: str
    keys: tuple[tuple[str, str], ...]
    cardinality: str
    rollup: dict | None = None


DEFAULT_SCOPE_PATTERN = r"^V\d{3}$"


@dataclass(frozen=True)
class Role:
    name: str
    max_sensitivity: str
    row_scope_dimension: str | None = None
    principal: str | None = None      # service-account id; may contain {scope}
    scope_pattern: str = DEFAULT_SCOPE_PATTERN

    def principal_for(self, scope: str | None) -> str:
        """Service-account id this role runs as. Scoped roles need a scope that matches the id pattern:
        it ends up in an identity name and in policy DDL, so it must never be free text."""
        if not self.principal:
            raise ValueError(f"role {self.name!r} has no principal")
        if "{scope}" not in self.principal:
            return self.principal
        if not scope or not re.fullmatch(self.scope_pattern, scope):
            raise ValueError(f"role {self.name!r} needs a valid scope id")
        return self.principal.replace("{scope}", scope.lower())


@dataclass(frozen=True)
class Taxonomy:
    name: str
    tags: tuple[str, ...]             # sensitivity levels that get a policy tag


@dataclass(frozen=True)
class Example:
    question: str
    metric: str
    group_by: tuple[str, ...]
    order: str | None
    limit: int | None


class AmbiguousTerm(KeyError):
    pass


@dataclass(frozen=True)
class SemanticModel:
    entities: dict[str, Entity]
    dimensions: dict[str, Dimension]
    metrics: dict[str, Metric]
    joins: tuple[Join, ...]
    roles: dict[str, Role]
    examples: tuple[Example, ...]
    ambiguous_terms: dict[str, dict]
    restricted: dict[str, dict[str, Column]]
    taxonomy: Taxonomy | None = None
    _index: dict[str, frozenset[str]] = field(default_factory=dict, repr=False, compare=False)

    # ---- metric lookup -------------------------------------------------------------------
    def term_index(self) -> dict[str, set[str]]:
        idx: dict[str, set[str]] = {}
        for m in self.metrics.values():
            for term in (m.name, *m.synonyms):
                idx.setdefault(norm_term(term), set()).add(m.name)
        return idx

    def metric(self, term: str) -> Metric:
        key = norm_term(term)
        if key in self.ambiguous_terms:
            return self.metrics[self.ambiguous_terms[key]["default"]]
        hits = self.term_index().get(key, set())
        if not hits:
            raise KeyError(f"unknown metric or synonym: {term!r}")
        if len(hits) > 1:
            raise AmbiguousTerm(f"{term!r} is ambiguous: {sorted(hits)}")
        return self.metrics[next(iter(hits))]

    def dimension_column(self, entity: str, dimension: str) -> str:
        dim = self.dimensions.get(dimension)
        if dim is None:
            raise KeyError(f"unknown dimension: {dimension!r}")
        if not dim.curated:
            raise ValueError(f"dimension {dimension!r} is not available in curated tables")
        if entity not in dim.columns:
            raise ValueError(f"dimension {dimension!r} is not available on {entity}")
        return dim.columns[entity]

    # ---- policies ------------------------------------------------------------------------
    def entity_allowed(self, role: str, entity: str) -> bool:
        r = self.roles[role]
        if r.row_scope_dimension is None:
            return True
        return entity in self.dimensions[r.row_scope_dimension].columns

    def column_access(self, role: str, entity: str) -> dict[str, str]:
        """column -> 'plain' | 'hash' | 'redact'. Blocked columns are omitted."""
        if not self.entity_allowed(role, entity):
            return {}
        ceiling = sens_rank(self.roles[role].max_sensitivity)
        out: dict[str, str] = {}
        for c in self.entities[entity].columns.values():
            if sens_rank(c.sensitivity) <= ceiling:
                out[c.name] = "plain"
            elif c.mask in ("hash", "redact"):
                out[c.name] = c.mask
        return out

    def visible_columns(self, role: str, entity: str) -> list[str]:
        return list(self.column_access(role, entity))

    def plain_columns(self, role: str, entity: str) -> list[str]:
        """Columns the role may select as-is. hash/redact columns are excluded: NL2SQL v1 blocks
        them rather than rewriting."""
        return [c for c, mode in self.column_access(role, entity).items() if mode == "plain"]

    def visible_schema(self, role: str, tokens: dict[str, str]) -> dict[str, dict[str, str]]:
        """expanded table name -> {column: type} for every entity/column the role may select."""
        return {expand_tokens(self.entities[en].table, tokens):
                {c: self.entities[en].columns[c].type for c in self.plain_columns(role, en)}
                for en in self.entities if self.entity_allowed(role, en) and self.plain_columns(role, en)}

    # ---- prompt context ------------------------------------------------------------------
    def context(self, metrics_used: list[str], bypass: bool = False) -> str:
        """Definitions text for the agent/answer. `bypass=True` gives schema names only, for the
        'without semantic layer' arm of the A/B evaluation."""
        ms = [self.metric(m) for m in metrics_used]
        ents = list(dict.fromkeys(m.entity for m in ms))
        lines: list[str] = []
        for en in ents:
            e = self.entities[en]
            if bypass:
                lines.append(f"TABLE {e.table}: {', '.join(e.columns)}")
                continue
            lines.append(f"TABLE {e.table} (grain: {', '.join(e.grain)}): {e.description.strip()}")
            for c in e.columns.values():
                lines.append(f"  - {c.name} {c.type}: {c.description}")
        if bypass:
            return "\n".join(lines)
        for m in ms:
            lines.append(f"METRIC {m.name} [{m.unit}] on {self.entities[m.entity].table}: "
                         f"{m.description} Formula: {m.formula}. Rollup: {m.rollup}.")
        for j in self.joins:
            if j.left in ents and j.right in ents:
                keys = ", ".join(f"{a}={b}" for a, b in j.keys)
                lines.append(f"JOIN {j.left} -> {j.right} on {keys} ({j.cardinality})")
        return "\n".join(lines)
