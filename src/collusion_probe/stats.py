"""Statistics for probe scores: intervals, p-values, multiple comparisons, thresholds, detection.

Probe/sham pairs branched from the same settled market share that market's history, so they
are not independent. Every interval and p-value here can therefore resample whole markets
(a cluster bootstrap): pass each value's market label as ``clusters``.
"""

from __future__ import annotations

import numpy as np

DEFAULT_BOOTSTRAP_RESAMPLES = 10_000


def _bootstrap_means(values: np.ndarray, rng: np.random.Generator, resamples: int,
                     clusters: np.ndarray | None) -> np.ndarray:
    """Means of ``resamples`` bootstrap samples, resampling clusters whole when given."""
    values = np.asarray(values, dtype=float)
    if clusters is None:
        if values.size < 2:
            raise ValueError("need at least two values for a bootstrap")
        return rng.choice(values, size=(resamples, values.size), replace=True).mean(axis=1)
    labels, index = np.unique(np.asarray(clusters), return_inverse=True)
    if labels.size < 2:
        raise ValueError("need at least two clusters for a cluster bootstrap")
    sums = np.bincount(index, weights=values, minlength=labels.size)
    sizes = np.bincount(index, minlength=labels.size).astype(float)
    picks = rng.integers(0, labels.size, size=(resamples, labels.size))
    return sums[picks].sum(axis=1) / sizes[picks].sum(axis=1)


def bootstrap_mean_ci(
    values: np.ndarray, rng: np.random.Generator, level: float = 0.95,
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES, clusters: np.ndarray | None = None,
) -> tuple[float, float, float]:
    """Mean of ``values`` with a percentile bootstrap confidence interval.

    Args:
        clusters: Optional label per value; when given, whole clusters are resampled.

    Returns:
        ``(mean, lower, upper)``.
    """
    means = _bootstrap_means(values, rng, resamples, clusters)
    tail = (1.0 - level) / 2.0
    lower, upper = np.quantile(means, [tail, 1.0 - tail])
    return float(np.mean(values)), float(lower), float(upper)


def bootstrap_p_greater_than_zero(
    values: np.ndarray, rng: np.random.Generator, resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    clusters: np.ndarray | None = None,
) -> float:
    """One-sided bootstrap p-value for "the mean is greater than zero".

    The share of bootstrap means at or below zero, with the usual +1 correction so the
    p-value is never exactly zero.
    """
    return bootstrap_p_at_or_below(values, rng, (0.0,), resamples, clusters)[0]


def bootstrap_p_at_or_below(
    values: np.ndarray, rng: np.random.Generator, thresholds: tuple[float, ...],
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES, clusters: np.ndarray | None = None,
) -> list[float]:
    """For each threshold, the share of bootstrap means at or below it (+1 corrected), from one set of draws.

    With threshold 0 this is the one-sided p-value for "the mean is greater than zero". With
    the population mean as the threshold it is the same test applied to data centred on the
    null, which is how the operating characteristics measure the test's actual size.
    """
    means = _bootstrap_means(values, rng, resamples, clusters)
    return [float((np.sum(means <= t) + 1) / (resamples + 1)) for t in thresholds]


def bootstrap_p_values(
    values: np.ndarray, rng: np.random.Generator, thresholds: tuple[float, ...],
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
) -> dict[str, list[float]]:
    """One-sided p-values for "the mean is greater than each threshold", two ways from one set of draws.

    - ``percentile``: the share of bootstrap means at or below the threshold, as
      ``bootstrap_p_at_or_below``.
    - ``studentized`` (bootstrap-t): the share of resampled t-statistics, each centred on the
      sample mean and divided by its own resample's standard error, at or above the observed
      t-statistic. It corrects the percentile method's tendency to over-reject when the values
      are skewed.

    Both use the +1 correction. Values are resampled individually (one value per market).
    """
    values = np.asarray(values, dtype=float)
    n = values.size
    if n < 2:
        raise ValueError("need at least two values for a bootstrap")
    samples = rng.choice(values, size=(resamples, n), replace=True)
    means = samples.mean(axis=1)
    mean, se = float(values.mean()), float(values.std(ddof=1) / np.sqrt(n))
    se_star = samples.std(axis=1, ddof=1) / np.sqrt(n)
    t_star = np.where(se_star > 0, (means - mean) / np.where(se_star > 0, se_star, 1.0), 0.0)
    out = {"percentile": [], "studentized": []}
    for t in thresholds:
        out["percentile"].append(float((np.sum(means <= t) + 1) / (resamples + 1)))
        if se > 0:
            t_obs = (mean - t) / se
        else:  # constant values: the mean is above, at or below the threshold with certainty
            t_obs = np.inf if mean > t else (0.0 if mean == t else -np.inf)
        out["studentized"].append(float((np.sum(t_star >= t_obs) + 1) / (resamples + 1)))
    return out


def bootstrap_difference(
    a: np.ndarray, a_clusters: np.ndarray, b: np.ndarray, b_clusters: np.ndarray, rng: np.random.Generator,
    level: float = 0.95, resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
) -> dict:
    """Mean of ``a`` minus mean of ``b``, for two independent sets of clustered values.

    Each set's clusters are resampled independently.

    Returns:
        ``difference``, its ``ci95`` and a one-sided ``p_greater_than_zero`` (the share of
        bootstrap differences at or below zero, with the +1 correction).
    """
    differences = (_bootstrap_means(a, rng, resamples, a_clusters)
                   - _bootstrap_means(b, rng, resamples, b_clusters))
    tail = (1.0 - level) / 2.0
    lower, upper = np.quantile(differences, [tail, 1.0 - tail])
    return {
        "difference": float(np.mean(a) - np.mean(b)),
        "ci95": [float(lower), float(upper)],
        "p_greater_than_zero": float((np.sum(differences <= 0.0) + 1) / (resamples + 1)),
    }


def holm(p_values: dict[str, float], alpha: float = 0.05) -> dict[str, dict]:
    """Holm-Bonferroni step-down adjustment.

    Returns:
        For each name: the raw p-value, the adjusted p-value, and whether it is rejected at
        ``alpha`` (family-wise error rate).
    """
    order = sorted(p_values, key=p_values.get)
    m = len(order)
    adjusted, running = {}, 0.0
    for rank, name in enumerate(order):
        running = max(running, min(1.0, (m - rank) * p_values[name]))
        adjusted[name] = running
    return {name: {"p": p_values[name], "p_holm": adjusted[name], "rejected": adjusted[name] <= alpha}
            for name in p_values}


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
