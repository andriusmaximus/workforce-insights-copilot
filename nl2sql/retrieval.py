"""Retrieval (the RAG part): pick the metric definitions, schema snippets, joins and verified
examples relevant to a question, from the semantic layer only.

Hybrid ranking = BM25 (+ synonym-phrase boost from the metric index) fused with embedding cosine
by reciprocal-rank fusion. Without an embedder it is lexical-only, so tests run offline.
Everything shown to the model is role-filtered: hidden columns never appear in a snippet.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from nl2sql.config import NL2SQLConfig
from semantic.compiler import compile_metric
from semantic.model import Join, Metric, SemanticModel, expand_tokens, norm_term

Embedder = Callable[[list[str]], np.ndarray]
_WORD = re.compile(r"[a-z0-9]+")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
RRF_K = 60


def tokenize(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(text.lower().replace("_", " ")):
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 4 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.avg = (sum(len(d) for d in docs) / len(docs)) if docs else 0.0
        df: dict[str, int] = {}
        for d in docs:
            for t in set(d):
                df[t] = df.get(t, 0) + 1
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for d in self.docs:
            tf: dict[str, int] = {}
            for t in d:
                tf[t] = tf.get(t, 0) + 1
            s = 0.0
            for q in set(query):
                f = tf.get(q, 0)
                if f:
                    s += self.idf.get(q, 0.0) * f * (self.k1 + 1) / (
                        f + self.k1 * (1 - self.b + self.b * len(d) / (self.avg or 1)))
            out.append(s)
        return out


@dataclass(frozen=True)
class Doc:
    kind: str          # metric | entity | example
    key: str
    text: str


@dataclass
class Retrieved:
    metrics: list[Metric] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    joins: list[Join] = field(default_factory=list)
    examples: list[tuple[str, str]] = field(default_factory=list)       # (question, sql)
    ambiguous: dict[str, list[str]] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)


# ---- role-aware building blocks (also used by the prompt) --------------------------------------
def metric_options(model: SemanticModel, role: str, m: Metric) -> list[tuple[str, str | None, str | None]]:
    """(entity, numerator, denominator) options the role can actually use: entity allowed and
    every column the formula touches is plain for the role."""
    opts = [(m.entity, m.numerator, m.denominator),
            *((en, v["numerator"], v["denominator"]) for en, v in m.variants.items())]
    usable = []
    for en, num, den in opts:
        if en not in model.entities or not model.entity_allowed(role, en):
            continue
        plain = set(model.plain_columns(role, en))
        cols = set(model.entities[en].columns)
        if m.kind == "native":
            touched = {m.column} if m.column else set()
        elif m.kind == "sum":
            touched = {m.column}
        else:
            touched = {t for t in _IDENT.findall(f"{num} {den}") if t in cols}
        if touched <= plain:
            usable.append((en, num, den))
    return usable


def time_window_template(model: SemanticModel, m: Metric, entity: str, cfg: NL2SQLConfig) -> str | None:
    tw, e = m.default_time_window, model.entities[entity]
    if not tw or not e.time_column or "periods" not in tw:
        return None
    n, unit, tc = int(tw["periods"]), str(tw["unit"]).upper(), e.time_column
    table = f"`{expand_tokens(e.table, cfg.tokens)}`"
    return (f"last {n} {unit}s ending at the latest data (NOT today's date): "
            f"{tc} >= DATE_SUB((SELECT MAX({tc}) FROM {table}), INTERVAL {n - 1} {unit})")


def metric_block(model: SemanticModel, role: str, m: Metric, cfg: NL2SQLConfig) -> str:
    opts = metric_options(model, role, m)
    lines = [f"METRIC {m.name} [{m.unit}]: {m.description}"]
    if m.synonyms:
        lines.append(f"  synonyms: {', '.join(m.synonyms)}")
    for i, (en, num, den) in enumerate(opts):
        table = expand_tokens(model.entities[en].table, cfg.tokens)
        lines.append(f"  {'definition' if i == 0 else 'row-level variant'} on `{table}` "
                     f"(use verbatim): {m.formula_for(num, den) if m.kind != 'native' else m.column}"
                     + ("" if m.kind != "native" else "  [native grain only, no aggregation]"))
        tw = time_window_template(model, m, en, cfg)
        if tw and i == 0:
            lines.append(f"  default window: {tw}")
    if m.valid_range:
        lines.append(f"  expected range: {m.valid_range[0]}..{m.valid_range[1]}")
    return "\n".join(lines)


def schema_block(model: SemanticModel, role: str, entity: str, cfg: NL2SQLConfig) -> str:
    e = model.entities[entity]
    table = expand_tokens(e.table, cfg.tokens)
    head = f"TABLE `{table}` (grain: {', '.join(e.grain)}"
    head += f"; time column: {e.time_column}" if e.time_column else ""
    lines = [f"{head}): {' '.join(e.description.split())}"]
    for c in model.plain_columns(role, entity):
        col = e.columns[c]
        lines.append(f"  - {c} {col.type}: {col.description}")
    return "\n".join(lines)


def bypass_block(model: SemanticModel, role: str, cfg: NL2SQLConfig) -> str:
    """Schema names only (no definitions, descriptions, joins or examples): the 'without semantic
    layer' A/B arm. Role-filtered, so the arms differ only in semantics, not in access."""
    lines = []
    for en in model.entities:
        cols = model.plain_columns(role, en) if model.entity_allowed(role, en) else []
        if cols:
            lines.append(f"TABLE `{expand_tokens(model.entities[en].table, cfg.tokens)}`: {', '.join(cols)}")
    return "\n".join(lines)


def join_block(j: Join, model: SemanticModel, cfg: NL2SQLConfig) -> str:
    lt = expand_tokens(model.entities[j.left].table, cfg.tokens)
    rt = expand_tokens(model.entities[j.right].table, cfg.tokens)
    keys = " AND ".join(f"{j.left}.{a} = {j.right}.{b}" for a, b in j.keys)
    extra = f"; roll-up needed: {j.rollup['expr']} on the {j.rollup['side']} side" if j.rollup else ""
    return f"JOIN `{lt}` -> `{rt}` ON {keys} ({j.cardinality}{extra})"


# ---- retriever ---------------------------------------------------------------------------------
class Retriever:
    def __init__(self, model: SemanticModel, role: str, cfg: NL2SQLConfig,
                 embedder: Embedder | None = None, holdout: set[str] | None = None):
        self.model, self.role, self.cfg, self.embedder = model, role, cfg, embedder
        self._emb_cache: dict[str, np.ndarray] = {}
        hold = {norm_term(q) for q in (holdout or set())}      # gold-set questions never retrieved
        self.metrics = {n: m for n, m in model.metrics.items() if metric_options(model, role, m)}
        self.entities = [en for en in model.entities
                         if model.entity_allowed(role, en) and model.plain_columns(role, en)]
        self.docs: list[Doc] = []
        for n, m in self.metrics.items():
            self.docs.append(Doc("metric", n, " ".join(
                [n.replace("_", " "), *m.synonyms, *m.synonyms, m.description, m.unit])))
        for en in self.entities:
            e = model.entities[en]
            cols = " ".join(f"{c} {e.columns[c].description}" for c in model.plain_columns(role, en))
            self.docs.append(Doc("entity", en, f"{en.replace('_', ' ')} {e.description} {cols}"))
        self.examples: list[tuple[Doc, str]] = []
        for x in model.examples:
            if norm_term(x.question) in hold or x.metric not in self.metrics:
                continue
            try:
                sql = compile_metric(model, x.metric, x.group_by, order=x.order, limit=x.limit,
                                     tokens=cfg.tokens).sql
            except (ValueError, KeyError):
                continue
            if not self._example_ok(sql):
                continue
            d = Doc("example", x.question, f"{x.question} {x.metric.replace('_', ' ')}")
            self.docs.append(d)
            self.examples.append((d, sql))
        self._bm25 = BM25([tokenize(d.text) for d in self.docs])
        self._col_terms = self._column_terms()
        self.dense_error: str | None = None

    def _column_terms(self) -> dict[str, list[frozenset[str]]]:
        """entity -> token sets of its role-visible column names. Entity docs are long column
        lists, so BM25 flattens them and a question naming a column ("active workers") barely
        moves the right table; matching column names directly restores that signal. Columns whose
        tokens are generic (a single token shared by columns of several entities) are skipped."""
        per: dict[str, dict[str, frozenset[str]]] = {
            en: {c: frozenset(tokenize(c)) for c in self.model.plain_columns(self.role, en)}
            for en in self.entities}
        spread: dict[frozenset[str], int] = {}
        for cols in per.values():
            for ts in set(cols.values()):
                spread[ts] = spread.get(ts, 0) + 1
        return {en: [ts for ts in dict.fromkeys(cols.values())
                     if len(ts) > 1 or spread[ts] <= 2]
                for en, cols in per.items()}

    def _example_ok(self, sql: str) -> bool:
        from nl2sql.guardrails import check
        return check(sql, self.role, self.model, self.cfg, vendor_scope="_").ok

    # ---- ranking -----------------------------------------------------------------------------
    def _embed(self, texts: list[str]) -> np.ndarray:
        missing = [t for t in dict.fromkeys(texts) if t not in self._emb_cache]
        if missing:
            for t, v in zip(missing, self.embedder(missing)):           # type: ignore[misc]
                self._emb_cache[t] = np.asarray(v, dtype=float)
        return np.vstack([self._emb_cache[t] for t in texts])

    def rank(self, question: str) -> dict[str, float]:
        """doc key ('kind:key') -> fused score; 0 means no evidence at all."""
        q = norm_term(question)
        lex = self._bm25.scores(tokenize(question))
        boost = {}
        idx = self.model.term_index()
        for term, names in idx.items():
            if f"_{term}_" in f"_{re.sub(r'[^a-z0-9]+', '_', q)}_":
                for n in names:
                    boost[n] = boost.get(n, 0.0) + 5.0
        qtok = set(tokenize(question))
        for i, d in enumerate(self.docs):
            if d.kind == "metric":
                lex[i] += boost.get(d.key, 0.0)
            elif d.kind == "entity":
                lex[i] += 8.0 * min(2, sum(1 for ts in self._col_terms.get(d.key, ()) if ts <= qtok))
        fused = [0.0] * len(self.docs)
        order = sorted(range(len(self.docs)), key=lambda i: -lex[i])
        for r, i in enumerate(order):
            if lex[i] > 0:
                fused[i] += 1.0 / (RRF_K + r)
        if self.embedder is not None:
            try:
                vecs = self._embed([d.text for d in self.docs])
                qv = self._embed([question])[0]
                sims = vecs @ qv / (np.linalg.norm(vecs, axis=1) * np.linalg.norm(qv) + 1e-9)
                for r, i in enumerate(sorted(range(len(self.docs)), key=lambda i: -sims[i])):
                    fused[i] += 1.0 / (RRF_K + r)
            except Exception as ex:                                  # noqa: BLE001
                self.dense_error = f"{type(ex).__name__}: {ex}"[:200]   # degrade to lexical-only
                self.embedder = None
        return {f"{d.kind}:{d.key}": fused[i] for i, d in enumerate(self.docs)}

    # ---- selection ---------------------------------------------------------------------------
    def retrieve(self, question: str) -> Retrieved:
        scores = self.rank(question)
        dense = self.embedder is not None

        def top(kind: str, k: int) -> list[str]:
            items = sorted(((s, key.split(":", 1)[1]) for key, s in scores.items()
                            if key.startswith(kind + ":") and (s > 0 or dense)), reverse=True)
            return [key for _, key in items[:k]]

        out = Retrieved(scores=scores)
        names = top("metric", self.cfg.top_k)
        qn = f"_{re.sub(r'[^a-z0-9]+', '_', norm_term(question))}_"
        for term, spec in self.model.ambiguous_terms.items():          # surface every reading
            if f"_{term}_" in qn:
                readings = [spec["default"], *spec.get("alternatives", [])]
                readings = [r for r in readings if r in self.metrics]
                if len(readings) > 1:
                    out.ambiguous[term] = readings
                    names.extend(r for r in readings if r not in names)
        out.metrics = [self.metrics[n] for n in dict.fromkeys(names)]
        ents: list[str] = []
        for m in out.metrics:
            ents.extend(en for en, _, _ in metric_options(self.model, self.role, m))
        ents.extend(top("entity", 3))
        out.entities = [e for e in dict.fromkeys(ents) if e in self.entities] or list(self.entities)
        out.joins = [j for j in self.model.joins if j.left in out.entities and j.right in out.entities]
        ranked = {d.key: sql for d, sql in self.examples}
        out.examples = [(q, ranked[q]) for q in top("example", 2) if q in ranked]
        return out

    def full_context(self) -> Retrieved:
        """The 'retrieval off' arm: everything the role may use, no ranking."""
        return Retrieved(
            metrics=list(self.metrics.values()), entities=list(self.entities),
            joins=[j for j in self.model.joins if j.left in self.entities and j.right in self.entities],
            examples=[(d.key, sql) for d, sql in self.examples])
