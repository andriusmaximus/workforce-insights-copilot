"""Staleness and overclaim checks for the executive brief (`docs/exec_one_pager.md`) and README.

Anchors, strongest first:
- machine-written: the `savings_monthly_usd` JSON in `docs/ml/results.md` (only refreshed by `ml.validate
  --write-docs`, so it can lag `ml.run`), the generated `docs/eval/report.md` tables and run id, and the totals line of
  `docs/security/results.md`.
- hand-written only: the drift $2.5M, the 12-20% drift range and the 24,400 hours/month exist only in
  `docs/ml/savings.md` prose, so they are checked against that prose, not against a model run.
The test cannot tell whether ml.run / eval.run were re-run after the docs were written; the brief's footer says so.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIEF = ROOT / "docs" / "exec_one_pager.md"
SOURCES_MARKER = "<!-- sources -->"
MAX_WORDS = 480


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _body(text: str) -> str:
    return text.split(SOURCES_MARKER)[0]


def _word_count(text: str) -> int:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links keep their label only
    text = re.sub(r"[|*`>#]|^-{3,}$|\|?-{3,}", " ", text, flags=re.M)
    return len(text.split())


def _fmt_k(value: float) -> str:
    return f"${round(value / 1000):d}k"


def _fmt_m(value: float) -> str:
    return f"${value / 1_000_000:.2f}M"


def _run_id(text: str) -> str:
    m = re.search(r"Run `([^`]+)`", text)
    assert m, "no run id found"
    return m.group(1)


def _strict(report: str) -> dict:
    """arm -> strict accuracy % from the headline table (trailing pipe avoids retrieval_hybrid vs retrieval)."""
    out = {}
    for m in re.finditer(r"^\| (\w+) \| (\d+)% \(\d+/\d+\)", report, flags=re.M):
        out.setdefault(m.group(1), int(m.group(2)))
    return out


def test_brief_fits_and_is_labelled():
    text = BRIEF.read_text(encoding="utf-8")
    assert SOURCES_MARKER in text
    assert _word_count(_body(text)) <= MAX_WORDS
    assert "synthetic" in "\n".join(text.splitlines()[:5]).lower(), "banner must be within the first lines"
    low = _body(text).lower()
    for phrase in ("not additive", "not significant", "scenario range", "estimate"):
        assert phrase in low, phrase
    for phrase in ("saves", "will save", "held in all tests", "1.0 "):
        assert phrase not in low, phrase


def test_savings_match_ml_results_and_prose():
    results = _read("docs/ml/results.md")
    block = json.loads(re.search(r"```json\n(.*?)\n```", results, flags=re.S).group(1))
    s = block["savings_monthly_usd"]
    body = _body(BRIEF.read_text(encoding="utf-8"))
    prose = _read("docs/ml/savings.md")
    for label, value in (("low", _fmt_k(s["low"])), ("base", _fmt_k(s["base"])), ("high", _fmt_m(s["high"]))):
        assert value in body, f"{label} {value} missing from brief"
        assert value in prose, f"{label} {value} disagrees with docs/ml/savings.md"
    # hand-written anchors
    for fact in ("$2.5M", "24,400"):
        assert fact in prose and fact in body, fact


def test_accuracy_matches_report():
    report = _read("docs/eval/report.md")
    brief = BRIEF.read_text(encoding="utf-8")
    body = _body(brief)
    assert _run_id(report) == _run_id(brief), "brief cites a different eval run than docs/eval/report.md"
    acc = _strict(report)
    for arm in ("retrieval", "retrieval_hybrid", "bypass", "full_context"):
        assert arm in acc, arm
    rag_arms = [acc[a] for a in ("retrieval", "retrieval_hybrid", "no_metric_rules", "full_context", "prompt_v2")]
    assert f"{acc['retrieval_hybrid']}% of the time" in body
    assert f"{min(rag_arms)}% to {max(rag_arms)}%" in body
    assert f"{acc['bypass']}%" in body
    holm = re.search(r"^\| retrieval \| bypass \|.*?\| ([0-9.]+) \| ([0-9.]+) \| \S+ \|$", report, flags=re.M)
    assert holm and f"p = {holm.group(2)}" in body


def test_security_counts_consistent():
    results = _read("docs/security/results.md")
    m = re.search(r"Totals: (\d+) pass, (\d+) fail, (\d+) gap, (\d+) skipped", results)
    assert m and m.group(2) == "0" and m.group(3) == "0"
    passed, skipped = m.group(1), m.group(4)
    line = f"{passed} pass, {skipped} skipped"
    assert line in _read("README.md")
    assert f"{passed} pass and {skipped} skipped" in _read("docs/security/privacy_note.md")


def test_readme_states_synthetic_and_links_exist():
    readme = _read("README.md")
    assert "synthetic" in readme.lower()
    for target in re.findall(r"\]\(([^)#]+)\)", readme):
        if not target.startswith("http"):
            assert (ROOT / target).exists(), target
