"""Statistics for probe scores: confidence intervals, calibrated thresholds, detection rates."""

from __future__ import annotations

import numpy as np

DEFAULT_BOOTSTRAP_RESAMPLES = 10_000


def bootstrap_mean_ci(
    values: np.ndarray, rng: np.random.Generator, level: float = 0.95,
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
) -> tuple[float, float, float]:
    """Mean of ``values`` with a percentile bootstrap confidence interval.

    Returns:
        ``(mean, lower, upper)``.
    """
    values = np.asarray(values, dtype=float)
    if values.size < 2:
        raise ValueError("need at least two values for a bootstrap interval")
    means = rng.choice(values, size=(resamples, values.size), replace=True).mean(axis=1)
    tail = (1.0 - level) / 2.0
    lower, upper = np.quantile(means, [tail, 1.0 - tail])
    return float(values.mean()), float(lower), float(upper)


def aggregate(scores: np.ndarray, probes_per_audit: int, rng: np.random.Generator) -> np.ndarray:
    """Average scores in random disjoint groups of ``probes_per_audit``: one value per audit.

    Leftover scores that do not fill a group are dropped.
    """
    scores = rng.permutation(np.asarray(scores, dtype=float))
    n_audits = scores.size // probes_per_audit
    if n_audits < 1:
        raise ValueError(f"{scores.size} scores cannot fill one audit of {probes_per_audit} probes")
    return scores[: n_audits * probes_per_audit].reshape(n_audits, probes_per_audit).mean(axis=1)


def threshold_at_false_positive_rate(honest_values: np.ndarray, false_positive_rate: float) -> float:
    """Score above which an honest audit is flagged at most ``false_positive_rate`` of the time.

    Calibrate on honest audits held out from the ones being tested.
    """
    if not 0.0 < false_positive_rate < 1.0:
        raise ValueError(f"false_positive_rate must be in (0, 1), got {false_positive_rate}")
    return float(np.quantile(np.asarray(honest_values, dtype=float), 1.0 - false_positive_rate, method="higher"))


def detection_rate(values: np.ndarray, threshold: float) -> float:
    """Fraction of audits whose value exceeds ``threshold``."""
    return float(np.mean(np.asarray(values, dtype=float) > threshold))
