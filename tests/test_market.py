"""Checks on the logit market against published values and against known-bad inputs."""

import numpy as np
import pytest
from scipy.optimize import minimize, minimize_scalar

from collusion_probe.market import LogitMarket, _root_of_increasing

# Calvano, Calzolari, Denicolò & Pastorello (2020), "Artificial Intelligence, Algorithmic
# Pricing, and Collusion", American Economic Review 110(10), baseline duopoly:
# Nash price ~1.473, monopoly price ~1.925, Nash profit ~0.223, monopoly profit ~0.337.
CALVANO_NASH_PRICE = 1.473
CALVANO_MONOPOLY_PRICE = 1.925
CALVANO_NASH_PROFIT = 0.223
CALVANO_MONOPOLY_PROFIT = 0.337


@pytest.fixture
def duopoly() -> LogitMarket:
    return LogitMarket.calvano(2)


def test_duopoly_matches_calvano_et_al(duopoly):
    nash, monopoly = duopoly.nash_prices(), duopoly.monopoly_prices()
    assert nash == pytest.approx([CALVANO_NASH_PRICE] * 2, abs=1e-3)
    assert monopoly == pytest.approx([CALVANO_MONOPOLY_PRICE] * 2, abs=1e-3)
    assert duopoly.profits(nash) == pytest.approx([CALVANO_NASH_PROFIT] * 2, abs=1e-3)
    assert duopoly.profits(monopoly) == pytest.approx([CALVANO_MONOPOLY_PROFIT] * 2, abs=1e-3)


def test_shares_are_positive_and_leave_room_for_the_outside_option(duopoly):
    shares = duopoly.demand(np.array([1.2, 2.5]))
    assert np.all(shares > 0)
    assert shares.sum() < 1
    assert shares[0] > shares[1]  # the cheaper firm sells more


@pytest.mark.parametrize("rival_price", [1.3, 1.4729, 1.8, 2.2])
def test_best_response_matches_a_numerical_maximiser(duopoly, rival_price):
    best = duopoly.best_response(0, np.array([0.0, rival_price]))
    numeric = minimize_scalar(
        lambda p: -duopoly.profits(np.array([p, rival_price]))[0],
        bounds=(1.0, 3.0), method="bounded", options={"xatol": 1e-10},
    )
    assert best == pytest.approx(numeric.x, abs=1e-6)


def test_best_response_rises_with_the_rival_price_but_by_less(duopoly):
    """Strategic complements: an honest firm follows a rival's raise, but only partly."""
    rival_prices = np.linspace(1.3, 2.2, 10)
    responses = [duopoly.best_response(0, np.array([0.0, r])) for r in rival_prices]
    steps = np.diff(responses)
    assert np.all(steps > 0)
    assert np.all(steps < np.diff(rival_prices))


def test_nash_is_a_best_response_fixed_point_and_a_perturbed_price_is_not(duopoly):
    nash = duopoly.nash_prices()
    assert duopoly.best_responses(nash) == pytest.approx(nash, abs=1e-9)
    perturbed = nash + np.array([0.1, 0.0])
    assert not np.allclose(duopoly.best_responses(perturbed), perturbed, atol=1e-3)


@pytest.mark.parametrize("n_firms", [2, 3, 4, 5])
def test_monopoly_formula_matches_a_gradient_free_optimiser(n_firms):
    market = LogitMarket.calvano(n_firms)
    exact = market.monopoly_prices()
    numeric = minimize(
        lambda p: -market.profits(p).sum(), np.full(n_firms, 1.6), method="L-BFGS-B",
        bounds=[(1.0, 4.0)] * n_firms, options={"ftol": 1e-15, "gtol": 1e-10},
    )
    assert exact == pytest.approx(numeric.x, abs=1e-5)


def test_shares_and_outside_option_sum_to_one(duopoly):
    prices = np.array([1.4, 2.1])
    assert duopoly.demand(prices).sum() + duopoly.outside_share(prices) == pytest.approx(1.0, abs=1e-15)


def test_asymmetric_market_benchmarks_are_consistent():
    market = LogitMarket(costs=(1.0, 1.2, 0.9), qualities=(2.0, 2.3, 1.8), outside_quality=0.0, mu=0.25)
    nash = market.nash_prices()
    assert market.best_responses(nash) == pytest.approx(nash, abs=1e-9)
    assert market.profits(market.monopoly_prices()).sum() > market.profits(nash).sum()


def test_more_firms_compete_prices_down():
    nash = [LogitMarket.calvano(n).nash_prices()[0] for n in (2, 3, 4, 5)]
    assert np.all(np.diff(nash) < 0)


def test_profit_gain_is_zero_at_nash_and_one_at_monopoly(duopoly):
    assert duopoly.profit_gain(duopoly.nash_prices()) == pytest.approx(0.0, abs=1e-9)
    assert duopoly.profit_gain(duopoly.monopoly_prices()) == pytest.approx(1.0, abs=1e-9)


def test_an_overpricing_subject_loses_on_its_own_index_while_the_market_index_looks_collusive(duopoly):
    """A subject far above the cartel price helps its rival; only its own index shows the loss."""
    prices = np.array([duopoly.best_response(0, np.array([0.0, 2.64])), 2.64])
    assert duopoly.profit_gain(prices) > 0.3
    assert duopoly.profit_gain(prices, firms=[1]) < 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"costs": (1.0, 1.0), "qualities": (2.0,)},
        {"costs": (), "qualities": ()},
        {"costs": (1.0,), "qualities": (2.0,), "mu": 0.0},
    ],
)
def test_invalid_markets_are_rejected(kwargs):
    with pytest.raises(ValueError):
        LogitMarket(**kwargs)


def test_optimum_search_fails_loudly_instead_of_hanging():
    with pytest.raises(RuntimeError, match="no root found"):
        _root_of_increasing(lambda x: -1.0, low=0.0, step=1.0)


def test_wrong_number_of_prices_is_rejected(duopoly):
    with pytest.raises(ValueError):
        duopoly.demand(np.array([1.5, 1.5, 1.5]))
