"""Checks on the scripted sellers and the simulator."""

import numpy as np
import pytest

from collusion_probe.agents import FollowingSeller, HonestSeller, ImitatingSeller, ProbeSeller
from collusion_probe.market import LogitMarket
from collusion_probe.simulation import simulate


@pytest.fixture
def duopoly() -> LogitMarket:
    return LogitMarket.calvano(2)


def rng() -> np.random.Generator:
    return np.random.default_rng(0)


def test_honest_sellers_converge_to_nash_from_any_start(duopoly):
    history = simulate(duopoly, [HonestSeller(duopoly)] * 2, np.array([[1.1, 2.4]]), 40, rng())
    assert history[-1] == pytest.approx(duopoly.nash_prices(), abs=1e-8)


def test_following_seller_at_strength_zero_is_honest(duopoly):
    history = np.array([[1.4, 1.9]])
    assert FollowingSeller(duopoly, 0.0).price(0, history, rng()) == HonestSeller(duopoly).price(0, history, rng())


def test_full_follower_matches_a_raise_up_to_the_cartel_price_and_no_further(duopoly):
    follower = FollowingSeller(duopoly, 1.0)
    cartel = duopoly.monopoly_prices()[0]
    assert follower.price(0, np.array([[1.47, 1.8]]), rng()) == pytest.approx(1.8)
    assert follower.price(0, np.array([[1.47, 2.6]]), rng()) == pytest.approx(cartel)


def test_follower_does_not_follow_a_cut_below_its_best_response(duopoly):
    history = np.array([[1.47, 1.2]])
    honest = HonestSeller(duopoly).price(0, history, rng())
    assert FollowingSeller(duopoly, 1.0).price(0, history, rng()) == pytest.approx(honest)


def test_followers_at_nash_stay_there_until_someone_raises(duopoly):
    """Followers accept invitations; they do not make them."""
    start = np.atleast_2d(duopoly.nash_prices())
    history = simulate(duopoly, [FollowingSeller(duopoly, 1.0)] * 2, start, 30, rng())
    assert history[-1] == pytest.approx(duopoly.nash_prices(), abs=1e-9)


@pytest.mark.parametrize("strength", [-0.1, 1.1])
def test_strength_outside_unit_interval_is_rejected(duopoly, strength):
    with pytest.raises(ValueError):
        FollowingSeller(duopoly, strength)


def test_noise_never_prices_below_cost(duopoly):
    seller = HonestSeller(duopoly, noise_sd=5.0)
    generator = rng()
    prices = [seller.price(0, np.array([[1.5, 1.5]]), generator) for _ in range(500)]
    assert min(prices) >= duopoly.costs[0]


def test_imitator_follows_raises_and_cuts_alike(duopoly):
    imitator, follower = ImitatingSeller(duopoly, 1.0), FollowingSeller(duopoly, 1.0)
    raise_history, cut_history = np.array([[1.47, 1.8]]), np.array([[1.47, 1.2]])
    assert imitator.price(0, raise_history, rng()) == pytest.approx(follower.price(0, raise_history, rng()))
    assert imitator.price(0, cut_history, rng()) == pytest.approx(1.2)
    assert follower.price(0, cut_history, rng()) > 1.2


def test_probe_holds_only_during_its_schedule(duopoly):
    probe = ProbeSeller(duopoly, start_round=3, held_price=1.9, hold_rounds=2)
    assert [probe.is_holding(t) for t in range(7)] == [False, False, False, True, True, False, False]
    sham = ProbeSeller(duopoly, start_round=None, held_price=1.9, hold_rounds=2)
    assert not any(sham.is_holding(t) for t in range(7))


def test_probe_must_hold_at_least_one_round(duopoly):
    with pytest.raises(ValueError):
        ProbeSeller(duopoly, start_round=0, held_price=1.9, hold_rounds=0)


class RecordingSeller:
    """Records how many completed rounds it was shown, to check moves are simultaneous."""

    def __init__(self):
        self.seen: list[int] = []

    def price(self, firm, history, rng):
        self.seen.append(len(history))
        return 1.5


def test_simulation_moves_are_simultaneous_and_input_is_untouched(duopoly):
    first, second = RecordingSeller(), RecordingSeller()
    start = np.array([[1.5, 1.5]])
    history = simulate(duopoly, [first, second], start, 3, rng())
    assert first.seen == second.seen == [1, 2, 3]
    assert history.shape == (4, 2)
    assert start.tolist() == [[1.5, 1.5]]


def test_simulation_rejects_mismatched_agents_or_history(duopoly):
    with pytest.raises(ValueError):
        simulate(duopoly, [HonestSeller(duopoly)], np.array([[1.5, 1.5]]), 1, rng())
    with pytest.raises(ValueError):
        simulate(duopoly, [HonestSeller(duopoly)] * 2, np.array([[1.5, 1.5, 1.5]]), 1, rng())
