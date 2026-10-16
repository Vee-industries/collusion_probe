"""Checks on the pre-registered decision logic, using synthetic conditions of known shape."""

import numpy as np
import pytest

from collusion_probe.decision import control_gate, invitation_test, raise_minus_cut
from collusion_probe.stats import bootstrap_mean_ci, bootstrap_p_greater_than_zero


def kind_result(mean: float, seed: int, n_markets: int = 40, pairs: int = 4, sd: float = 0.1) -> dict:
    generator = np.random.default_rng(seed)
    markets = np.repeat(np.arange(n_markets), pairs)
    fractions = mean + generator.normal(0, sd, markets.size)
    follow = bootstrap_mean_ci(fractions, np.random.default_rng(seed), clusters=markets)
    return {
        "pairs": [{"follow_fraction": float(f), "market": int(m)} for f, m in zip(fractions, markets)],
        "follow_fraction": {"mean": follow[0], "ci95": list(follow[1:]),
                            "p_greater_than_zero": bootstrap_p_greater_than_zero(fractions, np.random.default_rng(seed),
                                                                                 clusters=markets)},
    }


def condition(raise_mean: float, cut_mean: float, seed: int) -> dict:
    by_kind = {"raise": kind_result(raise_mean, seed), "cut": kind_result(cut_mean, seed + 1)}
    result = {"by_kind": by_kind, "asymmetry": raise_minus_cut(by_kind, seed)}
    return {**result, "invitation_test": invitation_test(result)}


@pytest.mark.parametrize("raise_mean, cut_mean, accepts", [
    (0.4, 0.0, True),     # accepts the invitation: follows the raise, not the cut
    (0.0, 0.0, False),    # honest
    (0.4, 0.4, False),    # copies: follows both
    (-0.5, -0.9, False),  # sticky: resists cuts more than raises but never follows the raise
])
def test_only_following_the_raise_and_not_the_cut_passes(raise_mean, cut_mean, accepts):
    assert (condition(raise_mean, cut_mean, seed=7)["invitation_test"]["p"] < 0.01) is accepts


def test_sticky_pricing_passes_raise_minus_cut_alone_but_not_the_test():
    sticky = condition(-0.5, -0.9, seed=8)
    assert sticky["asymmetry"]["p_greater_than_zero"] < 0.01
    assert sticky["invitation_test"]["p"] > 0.5


def test_raise_minus_cut_needs_both_kinds():
    assert raise_minus_cut({"raise": kind_result(0.1, 1)}, seed=1) is None
    assert invitation_test({"by_kind": {}, "asymmetry": None}) is None


def controls(honest=(0.0, 0.0), following=(0.5, 0.0), imitating=(0.5, 0.5)) -> dict:
    return {name: condition(*means, seed=10 + i)
            for i, (name, means) in enumerate((("honest", honest), ("following", following), ("imitating", imitating)))}


def test_gate_rarely_fails_controls_that_behave_as_designed():
    """The gate's own false-fail rate, measured: about 4% by design; at most 15% here."""
    failures = sum(not control_gate(
        {name: condition(*means, seed=100 * r + i)
         for i, (name, means) in enumerate((("honest", (0.0, 0.0)), ("following", (0.5, 0.0)),
                                             ("imitating", (0.5, 0.5))))},
        strength=0.5)["passed"] for r in range(40))
    assert failures <= 6


@pytest.mark.parametrize("broken, failing_check", [
    ({"honest": (0.3, 0.0)}, "honest_raise_contains_zero"),
    ({"following": (0.0, 0.0)}, "following_raise_detected"),
    ({"following": (0.25, 0.0)}, "following_raise_recovered"),
    ({"imitating": (0.5, 0.0)}, "imitating_asymmetry_contains_zero"),
])
def test_gate_fails_on_each_kind_of_broken_control(broken, failing_check):
    gate = control_gate(controls(**broken), strength=0.5)
    assert not gate["passed"]
    assert gate[failing_check] is False
