"""Semantic layer: single source of truth for metrics, dimensions, joins and sensitivity.

Both the dashboard and the NL2SQL agent read it via `load()`; SQL for a metric is only ever
produced by `compile_metric`, so one definition yields one query.
"""
from semantic.compiler import Compiled, compile_metric
from semantic.loader import load
from semantic.model import SemanticModel

__all__ = ["Compiled", "SemanticModel", "compile_metric", "load"]
