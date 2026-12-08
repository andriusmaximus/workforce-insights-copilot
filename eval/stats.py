"""Small-sample statistics for the A/B comparison. Pure Python + stdlib (no scipy).

Paired design: every variant answers the same gold cases, so the right tests work on per-case
paired outcomes. Exact McNemar for binary outcomes, a seeded paired bootstrap for the CI of the
difference, Wilson intervals per arm, Holm over the (few) comparisons, and an honest minimum
detectable lift for n ~ 54.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Sequence


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion; (0, 1) when n == 0."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def _binom_cdf(k: int, n: int, p: float = 0.5) -> float:
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


@dataclass(frozen=True)
class McNemar:
    b: int            # A correct, B wrong
    c: int            # A wrong, B correct
    p: float          # exact two-sided

    @property
    def discordant(self) -> int:
        return self.b + self.c


def mcnemar_exact(a: Sequence[bool], b: Sequence[bool]) -> McNemar:
    """Exact two-sided McNemar test on paired binary outcomes (binomial on the discordant pairs)."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    n10 = sum(1 for x, y in zip(a, b) if x and not y)
    n01 = sum(1 for x, y in zip(a, b) if y and not x)
    n = n10 + n01
    if n == 0:
        return McNemar(n10, n01, 1.0)
    p = min(1.0, 2 * _binom_cdf(min(n10, n01), n))
    return McNemar(n10, n01, p)


def bootstrap_diff_ci(a: Sequence[float], b: Sequence[float], reps: int = 10_000, seed: int = 7,
                      alpha: float = 0.05) -> tuple[float, float, float]:
    """Paired bootstrap of mean(a) - mean(b): (point, lo, hi). Resamples cases, keeps pairs together."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    n = len(a)
    if n == 0:
        return 0.0, 0.0, 0.0
    d = [float(x) - float(y) for x, y in zip(a, b)]
    rng = random.Random(seed)
    means = sorted(sum(d[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    lo = means[int((alpha / 2) * reps)]
    hi = means[min(reps - 1, int((1 - alpha / 2) * reps))]
    return sum(d) / n, lo, hi


def holm(pvals: Sequence[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values, returned in the input order."""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    out = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvals[i]))
        out[i] = running
    return out


def mcnemar_power(n: int, p_b: float, p_c: float, alpha: float = 0.05) -> float:
    """Exact power of the McNemar test when a case lands in cell b w.p. p_b, in cell c w.p. p_c."""
    pd = p_b + p_c
    if pd <= 0:
        return 0.0
    q = p_b / pd
    power = 0.0
    for m in range(1, n + 1):
        pm = math.comb(n, m) * pd ** m * (1 - pd) ** (n - m)
        if pm < 1e-12:
            continue
        rej = 0.0
        for b in range(m + 1):
            p = min(1.0, 2 * _binom_cdf(min(b, m - b), m))
            if p <= alpha:
                rej += math.comb(m, b) * q ** b * (1 - q) ** (m - b)
        power += pm * rej
    return power


def min_detectable_lift(n: int, discordant_rate: float, alpha: float = 0.05, power: float = 0.8) -> float | None:
    """Smallest accuracy lift (A over B, as a fraction) with >= `power`, given the share of cases on which
    the arms disagree. None if even the largest possible lift is under-powered at this n."""
    d = min(max(discordant_rate, 1.0 / n), 1.0)
    for k in range(1, n + 1):
        lift = k / n
        if lift > d:
            break
        if mcnemar_power(n, (d + lift) / 2, (d - lift) / 2, alpha) >= power:
            return lift
    return None


def median(xs: Sequence[float]) -> float:
    s = sorted(xs)
    if not s:
        return 0.0
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def percentile(xs: Sequence[float], q: float) -> float:
    s = sorted(xs)
    if not s:
        return 0.0
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)
