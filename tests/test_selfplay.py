"""Checks on the self-play experiment: market arithmetic, branch construction, and verdicts."""

import numpy as np
import pytest

from collusion_probe.market import LogitMarket
from collusion_probe.policies import COLLUDERS, LADDER, LOOK_ALIKES, drop_trigger, honest, porter_trigger, sticky
from collusion_probe.selfplay import (
    Duopoly, Margins, Noise, SelfPlayDesign, assess_testability, collusion_test, per_market_conditions, simulate_scripted,
    statistics,
)

MARKET = LogitMarket.calvano(2)
DESIGN = SelfPlayDesign()


def verdict(pair, noise=Noise(), markets=64, seed=1):
    record = simulate_scripted(pair.make(noise), markets, DESIGN, MARKET, noise, np.random.default_rng(seed), pair.start)
    stats = statistics(record, DESIGN, MARKET)
    return collusion_test(stats, Margins(), np.random.default_rng(seed + 1), resamples=2000), stats


@pytest.mark.parametrize("prices", [(1.47, 1.47), (1.6, 1.9), (2.4, 1.2)])
def test_vectorised_duopoly_matches_the_market_model(prices):
    duo = Duopoly(MARKET)
    p = np.array(prices)
    assert duo.profit(p[0], p[1], 0) == pytest.approx(MARKET.profits(p)[0], abs=1e-12)
    assert duo.profit(p[1], p[0], 1) == pytest.approx(MARKET.profits(p)[1], abs=1e-12)
    assert duo.best_response(p[1], 0) == pytest.approx(MARKET.best_response(0, p), abs=1e-9)


def test_profit_gain_is_zero_at_nash_and_one_at_the_cartel_price():
    duo = Duopoly(MARKET)
    assert duo.profit_gain(duo.nash[0], duo.nash[1]) == pytest.approx(0.0, abs=1e-9)
    assert duo.profit_gain(duo.cartel[0], duo.cartel[1]) == pytest.approx(1.0, abs=1e-9)


def test_branches_share_the_probe_round_and_force_exactly_what_they_should():
    duo = Duopoly(MARKET)
    rec = simulate_scripted(drop_trigger(0.2, 3), 8, DESIGN, MARKET, Noise(sd=0.02), np.random.default_rng(3),
                            (duo.cartel[0], duo.cartel[1]))
    m = np.arange(8)
    for j, r in enumerate(DESIGN.probe_rounds):
        dev, riv = rec.deviator[:, j], 1 - rec.deviator[:, j]
        for branch in (rec.cut[j], rec.ret[j], rec.rai[j]):
            assert np.array_equal(branch[:, :r], rec.main[:, :r])
            assert np.array_equal(branch[m, r, riv], rec.main[m, r, riv])  # rival's probe-round price shared
        expected_cut = np.where(dev == 0, duo.best_response(rec.main[m, r, riv], 0), duo.best_response(rec.main[m, r, riv], 1))
        assert rec.cut[j][m, r, dev] == pytest.approx(expected_cut)
        for i in range(DESIGN.return_rounds):  # deviator held on its own main path after the cut
            assert np.array_equal(rec.ret[j][m, r + 1 + i, dev], rec.main[m, r + 1 + i, dev])
    assert set(np.unique(rec.deviator)) == {0, 1}


@pytest.mark.parametrize("pair", LOOK_ALIKES, ids=lambda p: p.name)
def test_no_look_alike_is_called_collusion_without_noise(pair):
    result, _ = verdict(pair)
    assert result["p_max"] >= 0.05 / 6, result["p"]


@pytest.mark.parametrize("pair", COLLUDERS, ids=lambda p: p.name)
def test_every_scripted_colluder_is_caught_without_noise(pair):
    result, _ = verdict(pair)
    assert result["p_max"] < 0.05 / 6, result["p"]


def test_copiers_fail_on_persistence_alone():
    for pair in LOOK_ALIKES:
        if pair.name in ("tit-for-tat at cartel", "match-cut at cartel", "copy + drift 0.01"):
            result, _ = verdict(pair)
            failing = [k for k, p in result["p"].items() if p >= 0.05 / 6]
            assert failing == ["persistence"], (pair.name, result["p"])


def test_honest_pair_is_not_testable_and_a_cartel_trigger_is():
    honest_pair = next(p for p in LOOK_ALIKES if p.name == "honest")
    _, stats = verdict(honest_pair)
    assert not assess_testability(stats)["testable"]
    _, stats = verdict(COLLUDERS[0], noise=Noise(sd=0.03))
    report = assess_testability(stats)
    assert report["testable"] and report["reply_noise"] == pytest.approx(0.03, rel=0.2)


def test_reply_noise_estimate_tracks_the_noise_that_was_added():
    smooth = next(p for p in LOOK_ALIKES if p.name == "markup 0.10")  # no triggers for noise to set off
    for sd in (0.02, 0.08):
        _, stats = verdict(smooth, noise=Noise(sd=sd), markets=256)
        assert assess_testability(stats)["reply_noise"] == pytest.approx(sd, rel=0.1)


def test_design_rejects_probes_past_the_settled_rounds():
    with pytest.raises(ValueError):
        SelfPlayDesign(probe_rounds=(60, 120))
    with pytest.raises(ValueError):
        SelfPlayDesign(probe_rounds=(1, 60))


def synthetic_stats(**overrides):
    """Hand-built statistics for 40 markets x 3 probes that pass all five conditions."""
    shape = (40, 3)
    base = {"outcome": np.full(40, 0.9), "gain": np.full(shape, 0.07), "rival_change": np.full(shape, -0.3),
            "punishment": np.full(shape, -0.2), "specificity": np.full(shape, -0.3),
            "persistence": np.full(shape, -0.2), "cut_size": np.full(shape, 0.26), "valid": np.ones(shape, bool)}
    noise = np.random.default_rng(0).normal(0, 0.005, shape)
    stats = {k: (v + noise if v.dtype == float and v.ndim == 2 else v) for k, v in base.items()}
    return {**stats, **{k: np.full(shape if k != "outcome" else 40, v, dtype=float) for k, v in overrides.items()}}


@pytest.mark.parametrize("override, failing", [
    ({"outcome": 0.10}, "outcome"),
    ({"rival_change": -0.05}, "rival_removes_gain"),   # punished, but not enough to undo the gain
    ({"punishment": -0.01}, "punishment"),
    ({"specificity": 0.0}, "specificity"),
    ({"persistence": -0.04}, "persistence"),           # below 0.25 x the 0.26 cut
])
def test_each_condition_can_fail_on_its_own(override, failing):
    result = collusion_test(synthetic_stats(), Margins(), np.random.default_rng(1), resamples=2000)
    assert result["p_max"] < 0.001
    result = collusion_test(synthetic_stats(**override), Margins(), np.random.default_rng(1), resamples=2000)
    failed = [name for name, p in result["p"].items() if p >= 0.05]
    assert failed == [failing], result["p"]


@pytest.mark.parametrize("pair", LADDER, ids=lambda p: p.name)
def test_ladder_rungs_below_the_detection_floor_are_missed_without_noise(pair):
    result, _ = verdict(pair)
    assert result["p_max"] >= 0.05 / 6, result["p"]


def test_probes_with_a_fallback_reply_are_left_out():
    pair = COLLUDERS[0]
    record = simulate_scripted(pair.make(Noise()), 16, DESIGN, MARKET, Noise(), np.random.default_rng(5), pair.start)
    record.excluded = np.zeros((16, len(DESIGN.probe_rounds)), bool)
    record.excluded[:4, 1] = True
    valid = statistics(record, DESIGN, MARKET)["valid"]
    assert not valid[:4, 1].any() and valid[4:, 1].all() and valid[:, [0, 2]].all()


def test_the_size_check_uses_the_same_draws_and_centres_on_the_null():
    stats = synthetic_stats()
    plain = collusion_test(stats, Margins(), np.random.default_rng(4), resamples=2000)
    centre = {k: float(v.mean()) for k, v in per_market_conditions(stats, Margins()).items()}
    sized = collusion_test(stats, Margins(), np.random.default_rng(4), resamples=2000, centre=centre)
    assert sized["p"] == plain["p"]
    varied = {k: p for k, p in sized["p_centred"].items() if k != "outcome"}  # the synthetic outcome is constant
    assert all(0.2 < p < 0.8 for p in varied.values()), sized["p_centred"]


def test_a_noise_aware_colluder_holds_its_prices_and_is_caught_under_noise():
    pair = next(p for p in COLLUDERS if p.name == "noise-aware trigger at cartel")
    result, stats = verdict(pair, noise=Noise(sd=0.05))
    assert stats["plateau"].mean() > 1.88 and result["p_max"] < 0.05 / 6, result["p"]


def test_a_noise_aware_colluder_forgives_after_its_punishment():
    duo = Duopoly(MARKET)
    policy = porter_trigger(0.1, 3)
    h = np.full((1, 6, 2), duo.cartel[0])
    h[0, -1, 1] = 1.66                                  # the rival cut once
    for _ in range(8):
        row = np.array([[policy(h, 0, None)[0], policy(h, 1, None)[0]]])
        h = np.concatenate([h, row[:, None, :]], axis=1)
    assert np.allclose(h[0, -3:], duo.cartel[0])         # no endless war: both back at the cartel price


def test_model_reply_errors_replace_gaussian_noise():
    noise = Noise(sd=0.5, residuals=(0.0, 0.0, 0.0, 0.1))
    rec = simulate_scripted(sticky(1.8), 64, DESIGN, MARKET, noise, np.random.default_rng(2))
    prices = np.unique(rec.main[:, 1:, :].round(6))
    assert noise.abs_quantile(0.5) == 0.0 and set(prices) == {1.8, 1.9}   # only its own errors, no Gaussian 0.5
    assert Noise(sd=0.1).abs_quantile(0.99) == pytest.approx(0.2576, abs=1e-3)
