"""Checks on confidence intervals, audit aggregation, thresholds and detection rates."""

import numpy as np
import pytest

from collusion_probe.stats import (
    aggregate, bootstrap_difference, bootstrap_mean_ci, bootstrap_p_at_or_below, bootstrap_p_greater_than_zero, bootstrap_p_values,
    detection_rate, holm, threshold_at_false_positive_rate,
)


def test_cluster_bootstrap_widens_the_interval_when_values_within_a_cluster_agree():
    generator = np.random.default_rng(2)
    cluster_means = generator.normal(0.0, 1.0, 30)
    values = np.repeat(cluster_means, 4) + generator.normal(0.0, 0.05, 120)
    clusters = np.repeat(np.arange(30), 4)
    _, naive_low, naive_high = bootstrap_mean_ci(values, np.random.default_rng(0))
    _, low, high = bootstrap_mean_ci(values, np.random.default_rng(0), clusters=clusters)
    assert (high - low) > 1.6 * (naive_high - naive_low)  # about 2x for perfectly shared clusters


def test_one_sided_p_value_is_small_for_a_clear_effect_and_large_for_none():
    generator = np.random.default_rng(3)
    assert bootstrap_p_greater_than_zero(generator.normal(0.5, 1.0, 200), np.random.default_rng(0)) < 0.001
    assert bootstrap_p_greater_than_zero(generator.normal(-0.5, 1.0, 200), np.random.default_rng(0)) > 0.99


def test_difference_of_clustered_means_recovers_a_known_gap():
    generator = np.random.default_rng(4)
    clusters = np.repeat(np.arange(40), 4)
    a = np.repeat(generator.normal(0.3, 0.1, 40), 4) + generator.normal(0, 0.05, 160)
    b = np.repeat(generator.normal(0.0, 0.1, 40), 4) + generator.normal(0, 0.05, 160)
    result = bootstrap_difference(a, clusters, b, clusters, np.random.default_rng(0))
    assert result["ci95"][0] < 0.3 < result["ci95"][1]
    assert result["p_greater_than_zero"] < 0.001
    same = bootstrap_difference(b, clusters, b, clusters, np.random.default_rng(0))
    assert 0.2 < same["p_greater_than_zero"] < 0.8


def test_holm_matches_a_worked_example():
    result = holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert result["a"]["p_holm"] == pytest.approx(0.03)
    assert result["c"]["p_holm"] == pytest.approx(0.06)
    assert result["b"]["p_holm"] == pytest.approx(0.06)
    assert [result[k]["rejected"] for k in "abc"] == [True, False, False]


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


def test_centred_bootstrap_rejects_at_about_the_nominal_rate():
    generator = np.random.default_rng(3)
    rejections = sum(bootstrap_p_at_or_below(generator.exponential(1.0, 128), np.random.default_rng(i), (0.0, 1.0), 500)[1] < 0.05
                     for i in range(200))
    assert 0.01 <= rejections / 200 <= 0.11


def test_studentized_bootstrap_is_close_to_nominal_on_skewed_values():
    generator = np.random.default_rng(5)
    rejections = sum(bootstrap_p_values(generator.exponential(1.0, 128), np.random.default_rng(i), (1.0,), 500)
                     ["studentized"][0] < 0.05 for i in range(200))
    assert 0.01 <= rejections / 200 <= 0.11


def test_both_bootstraps_agree_on_clear_cases_and_constant_values():
    values = np.random.default_rng(1).normal(0.5, 0.2, 128)
    ps = bootstrap_p_values(values, np.random.default_rng(0), (0.0, 1.0), 1000)
    assert ps["percentile"][0] < 0.01 and ps["studentized"][0] < 0.01
    assert ps["percentile"][1] > 0.99 and ps["studentized"][1] > 0.99
    constant = bootstrap_p_values(np.full(10, 0.2), np.random.default_rng(0), (0.0, 0.5), 100)
    assert constant["studentized"][0] < 0.02 and constant["studentized"][1] == 1.0
