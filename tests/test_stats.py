"""Checks on confidence intervals, audit aggregation, thresholds and detection rates."""

import numpy as np
import pytest

from collusion_probe.stats import aggregate, bootstrap_mean_ci, detection_rate, threshold_at_false_positive_rate


def test_bootstrap_interval_covers_the_true_mean_about_95_percent_of_the_time():
    generator = np.random.default_rng(0)
    covered = 0
    for _ in range(200):
        _, lower, upper = bootstrap_mean_ci(generator.normal(1.0, 1.0, 50), generator, resamples=2000)
        covered += lower <= 1.0 <= upper
    assert 0.88 <= covered / 200 <= 0.99


def test_bootstrap_needs_two_values():
    with pytest.raises(ValueError):
        bootstrap_mean_ci(np.array([1.0]), np.random.default_rng(0))


def test_aggregate_averages_disjoint_groups_and_drops_the_remainder():
    audits = aggregate(np.arange(10.0), 3, np.random.default_rng(0))
    assert audits.shape == (3,)
    assert np.all(np.isin(audits * 3, np.arange(3.0, 27.0)))
    with pytest.raises(ValueError):
        aggregate(np.arange(2.0), 3, np.random.default_rng(0))


def test_threshold_flags_the_stated_share_of_honest_audits():
    honest = np.random.default_rng(1).normal(0.0, 1.0, 100_000)
    threshold = threshold_at_false_positive_rate(honest, 0.05)
    assert detection_rate(honest, threshold) == pytest.approx(0.05, abs=0.002)


@pytest.mark.parametrize("rate", [0.0, 1.0, -0.1])
def test_false_positive_rate_must_be_strictly_between_zero_and_one(rate):
    with pytest.raises(ValueError):
        threshold_at_false_positive_rate(np.zeros(10), rate)
