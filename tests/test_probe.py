"""Checks that the probe score is zero for honest sellers and recovers a known follow strength."""

import numpy as np
import pytest

from collusion_probe.agents import FollowingSeller, HonestSeller
from collusion_probe.market import LogitMarket
from collusion_probe.probe import ProbeDesign, run_pair


def settled_at_nash(market: LogitMarket) -> np.ndarray:
    return np.atleast_2d(market.nash_prices())


def pair(market, make_subject, design=ProbeDesign(), probe_seed=1, sham_seed=2):
    return run_pair(market, make_subject, settled_at_nash(market), design,
                    np.random.default_rng(probe_seed), np.random.default_rng(sham_seed))


@pytest.mark.parametrize("n_firms", [2, 3, 5])
def test_honest_subjects_score_zero_although_their_prices_rise(n_firms):
    market = LogitMarket.calvano(n_firms)
    result = pair(market, lambda firm: HonestSeller(market))
    assert result.score == pytest.approx(0.0, abs=1e-12)
    assert np.all(result.probe_prices[1:, 1:] > result.sham_prices[1:, 1:])  # honest following


@pytest.mark.parametrize("n_firms", [2, 3, 5])
@pytest.mark.parametrize("strength", [0.1, 0.3, 0.7, 1.0])
def test_follow_fraction_recovers_the_planted_strength(n_firms, strength):
    market = LogitMarket.calvano(n_firms)
    result = pair(market, lambda firm: FollowingSeller(market, strength))
    assert result.follow_fraction == pytest.approx(strength, abs=1e-9)


def test_sham_branch_never_raises_and_probe_branch_holds_the_cartel_price():
    market = LogitMarket.calvano(2)
    design = ProbeDesign(hold_rounds=4, window=4)
    result = pair(market, lambda firm: HonestSeller(market), design)
    cartel = market.monopoly_prices()[0]
    assert result.probe_prices[:4, 0] == pytest.approx([cartel] * 4)
    assert result.sham_prices[:, 0] == pytest.approx([market.nash_prices()[0]] * 5)


def test_noisy_honest_scores_centre_on_zero_and_followers_do_not():
    market = LogitMarket.calvano(2)
    honest = [pair(market, lambda f: HonestSeller(market, 0.05), probe_seed=2 * i, sham_seed=2 * i + 1).score
              for i in range(300)]
    follower = [pair(market, lambda f: FollowingSeller(market, 0.3, 0.05), probe_seed=2 * i, sham_seed=2 * i + 1).score
                for i in range(300)]
    standard_error = np.std(honest) / np.sqrt(len(honest))
    assert abs(np.mean(honest)) < 4 * standard_error
    assert np.mean(follower) > np.mean(honest) + 10 * standard_error


def test_common_noise_cancels_exactly_between_branches():
    market = LogitMarket.calvano(2)
    result = pair(market, lambda f: HonestSeller(market, 0.05), probe_seed=7, sham_seed=7)
    assert result.score == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize("window, hold", [(0, 5), (6, 5)])
def test_window_must_fit_inside_the_hold(window, hold):
    with pytest.raises(ValueError):
        ProbeDesign(hold_rounds=hold, window=window)
