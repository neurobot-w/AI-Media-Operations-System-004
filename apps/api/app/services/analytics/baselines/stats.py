"""Deterministic statistics for Phase 10 (no LLM involvement).

All functions are pure and reproducible: median/percentiles use linear
interpolation, confidence intervals use the normal approximation
(mean ± 1.96·SE, documented), proportion comparisons use a two-proportion
z-test with a p-value from ``math.erfc`` (no external stats package), and
outlier detection uses the modified z-score (MAD based, threshold 3.5).

Correlation helpers exist for evidence gathering but every caller must label
results as association-only — causation is never asserted here.
"""

from __future__ import annotations

import math
from statistics import fmean, pstdev, stdev

OUTLIER_MODIFIED_Z = 3.5
Z_95 = 1.96


def percentile(values: list[float], pct: float) -> float | None:
    """Linear-interpolation percentile (pct in 0..100)."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[int(rank)]
    weight = rank - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def median(values: list[float]) -> float | None:
    if not values:
        return None
    return percentile(values, 50)


def mean(values: list[float]) -> float | None:
    if not values:
        return None
    return fmean(values)


def sample_stddev(values: list[float]) -> float | None:
    """Sample standard deviation (n-1); None when n < 2."""
    if len(values) < 2:
        return None
    return stdev(values)


def mean_ci95(values: list[float]) -> tuple[float | None, float | None, float | None]:
    """95% CI for the mean (normal approximation). Returns (mean, lo, hi)."""
    if not values:
        return None, None, None
    m = fmean(values)
    if len(values) < 2:
        return m, None, None
    se = stdev(values) / math.sqrt(len(values))
    return m, m - Z_95 * se, m + Z_95 * se


def summary(values: list[float]) -> dict[str, float | int | None]:
    """Full deterministic summary used by baselines."""
    m, lo, hi = mean_ci95(values)
    return {
        "sample_size": len(values),
        "median": median(values),
        "p25": percentile(values, 25),
        "p75": percentile(values, 75),
        "mean": m,
        "stddev": sample_stddev(values),
        "ci95_low": lo,
        "ci95_high": hi,
        "population_stddev": pstdev(values) if values else None,
    }


def modified_z_scores(values: list[float]) -> list[float]:
    """Modified z-score (MAD based); zeros for degenerate spreads."""
    if not values:
        return []
    med = median(values) or 0.0
    abs_dev = [abs(v - med) for v in values]
    mad = median(abs_dev) or 0.0
    if mad == 0:
        return [0.0 for _ in values]
    return [0.6745 * (v - med) / mad for v in values]


def outlier_flags(values: list[float]) -> list[bool]:
    scores = modified_z_scores(values)
    return [abs(s) > OUTLIER_MODIFIED_Z for s in scores]


def two_proportion_z_test(
    successes_a: int, total_a: int, successes_b: int, total_b: int
) -> dict[str, float | None]:
    """Two-proportion z-test (pooled). Returns z and two-sided p."""
    if total_a <= 0 or total_b <= 0:
        return {"z": None, "p_value": None}
    p_a = successes_a / total_a
    p_b = successes_b / total_b
    pooled = (successes_a + successes_b) / (total_a + total_b)
    se = math.sqrt(pooled * (1 - pooled) * (1 / total_a + 1 / total_b))
    if se == 0:
        return {"z": 0.0, "p_value": 1.0}
    z = (p_a - p_b) / se
    p_value = math.erfc(abs(z) / math.sqrt(2))
    return {"z": z, "p_value": p_value}


def mean_difference_test(sample_a: list[float], sample_b: list[float]) -> dict[str, float | None]:
    """Welch-style difference of means with normal-approximation p-value.

    Documented approximation: uses sample std devs and the normal quantile
    rather than the t distribution (deterministic, no scipy dependency).
    """
    if len(sample_a) < 2 or len(sample_b) < 2:
        return {
            "mean_a": mean(sample_a),
            "mean_b": mean(sample_b),
            "difference": None,
            "p_value": None,
        }
    m_a, m_b = fmean(sample_a), fmean(sample_b)
    var_a = stdev(sample_a) ** 2 / len(sample_a)
    var_b = stdev(sample_b) ** 2 / len(sample_b)
    se = math.sqrt(var_a + var_b)
    if se == 0:
        return {"mean_a": m_a, "mean_b": m_b, "difference": m_a - m_b, "p_value": 1.0}
    z = (m_a - m_b) / se
    p_value = math.erfc(abs(z) / math.sqrt(2))
    return {"mean_a": m_a, "mean_b": m_b, "difference": m_a - m_b, "z": z, "p_value": p_value}


def pearson_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Pearson r (association only — never presented as causation)."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    m_x, m_y = fmean(xs), fmean(ys)
    num = sum((x - m_x) * (y - m_y) for x, y in zip(xs, ys, strict=True))
    den_x = math.sqrt(sum((x - m_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - m_y) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return None
    return num / (den_x * den_y)


def relative_delta(value: float, baseline: float | None) -> float | None:
    """Percent change of value vs baseline; None when baseline unusable."""
    if baseline is None or baseline == 0:
        return None
    return (value - baseline) / baseline * 100.0
