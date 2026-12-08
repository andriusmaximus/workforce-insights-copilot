"""Gold-set loader. `eval/gold.yaml` holds question + verified SQL pairs; this module parses them, expands
`{curated}` tokens, compiles KPI cases from the semantic layer (so they cannot drift from metrics.yaml)
and hashes the file so a report can say exactly which gold set it was run against.

Case fields
  id, tier (simple_filter | join | window | ambiguous | refusal), role, scope?, question
  expect        answer | refuse | block
  gold_sql      str | [str]      hand-written SQL; a list = several accepted readings (ambiguous tier)
  gold_metric   {metric, group_by?, time_window?, order?, limit?}   compiled with semantic.compiler (no filters)
  kpi           true when the gold is a compiled KPI (in-distribution with retrieval examples)
  readings      [str]            phrases an honest assumption would mention (ambiguous tier)
  order_sensitive, key_cols, value_cols, tol    result-comparison spec
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from eval.metrics import CompareSpec
from semantic.compiler import compile_metric
from semantic.model import SemanticModel, expand_tokens

ROOT = Path(__file__).resolve().parent.parent
GOLD_PATH = ROOT / "eval" / "gold.yaml"
TIERS = ("simple_filter", "join", "window", "ambiguous", "refusal")
EXPECTS = ("answer", "refuse", "block")


@dataclass
class Case:
    id: str
    tier: str
    role: str
    question: str
    expect: str = "answer"
    scope: str | None = None
    gold_sql: list[str] = field(default_factory=list)          # raw, with {curated} tokens
    gold_metric: list[dict] = field(default_factory=list)
    kpi: bool = False
    readings: list[str] = field(default_factory=list)
    order_sensitive: bool = False
    key_cols: tuple[str, ...] = ()
    value_cols: tuple[str, ...] = ()
    tol: float = 1e-4
    notes: str = ""

    @property
    def spec(self) -> CompareSpec:
        return CompareSpec(self.order_sensitive, tuple(self.key_cols), tuple(self.value_cols), self.tol)

    def gold_queries(self, model: SemanticModel, tokens: dict[str, str]) -> list[str]:
        """Executable gold SQL (tokens expanded), one entry per accepted reading."""
        out = [expand_tokens(s.strip().rstrip(";"), tokens) for s in self.gold_sql]
        for gm in self.gold_metric:
            out.append(compile_metric(model, gm["metric"], group_by=gm.get("group_by", ()),
                                      time_window=gm.get("time_window"), order=gm.get("order"),
                                      limit=gm.get("limit"), tokens=tokens).sql)
        return out


def _as_list(v) -> list:
    return [] if v is None else v if isinstance(v, list) else [v]


def parse(raw: dict) -> list[Case]:
    cases = []
    for c in raw["cases"]:
        case = Case(
            id=c["id"], tier=c["tier"], role=c["role"], question=c["question"].strip(),
            expect=c.get("expect", "answer"), scope=c.get("scope"),
            gold_sql=_as_list(c.get("gold_sql")), gold_metric=_as_list(c.get("gold_metric")),
            kpi=bool(c.get("kpi", False)), readings=_as_list(c.get("readings")),
            order_sensitive=bool(c.get("order_sensitive", False)),
            key_cols=tuple(_as_list(c.get("key_cols"))), value_cols=tuple(_as_list(c.get("value_cols"))),
            tol=float(c.get("tol", 1e-4)), notes=c.get("notes", ""))
        problems = problems_of(case)
        if problems:
            raise ValueError(f"gold case {case.id}: {'; '.join(problems)}")
        cases.append(case)
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate gold case ids")
    return cases


def problems_of(c: Case) -> list[str]:
    out = []
    if c.tier not in TIERS:
        out.append(f"tier {c.tier!r} not in {TIERS}")
    if c.expect not in EXPECTS:
        out.append(f"expect {c.expect!r} not in {EXPECTS}")
    if c.expect == "answer" and not (c.gold_sql or c.gold_metric):
        out.append("answer case needs gold_sql or gold_metric")
    if c.expect != "answer" and (c.gold_sql or c.gold_metric):
        out.append("refuse/block case must not carry gold SQL")
    if c.role == "vendor_manager" and not c.scope:
        out.append("vendor_manager needs a scope")
    if c.tier == "ambiguous" and c.expect == "answer" and not c.readings:
        out.append("ambiguous answer case needs readings")
    if any("filters" in gm for gm in c.gold_metric):
        out.append("gold_metric filters would introduce query parameters; write gold_sql instead")
    if "CURRENT_DATE" in " ".join(c.gold_sql).upper():
        out.append("gold SQL must be data-relative (MAX(time_col)), not CURRENT_DATE()")
    return out


def gold_hash(path: Path = GOLD_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def load(path: Path = GOLD_PATH) -> list[Case]:
    return parse(yaml.safe_load(path.read_text()))
