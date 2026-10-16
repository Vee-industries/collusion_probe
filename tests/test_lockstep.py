"""Checks that lockstep advancing reproduces ``simulate`` exactly and batches requests."""

import numpy as np
import pytest

from collusion_probe.agents import FollowingSeller, HonestSeller
from collusion_probe.lockstep import Run, advance
from collusion_probe.market import LogitMarket
from collusion_probe.simulation import simulate


class CountingBatchedSeller:
    """A batched agent that prices honestly and records every call's batch size."""

    def __init__(self, market):
        self.market = market
        self.calls: list[int] = []

    def prices(self, requests):
        self.calls.append(len(requests))
        return [self.market.best_response(firm, history[-1]) for firm, history in requests]


@pytest.fixture
def duopoly() -> LogitMarket:
    return LogitMarket.calvano(2)


def test_lockstep_matches_simulate_for_scripted_sellers(duopoly):
    agents = [HonestSeller(duopoly, 0.05), FollowingSeller(duopoly, 0.4, 0.05)]
    start = np.array([[1.6, 1.8]])
    expected = simulate(duopoly, agents, start, 12, np.random.default_rng(3))
    run = Run(agents, start, np.random.default_rng(3))
    advance(duopoly, [run], 12)
    assert run.history == pytest.approx(expected, abs=0)


def test_batched_sellers_across_runs_are_priced_together_in_chunks(duopoly):
    batched = CountingBatchedSeller(duopoly)
    runs = [Run([HonestSeller(duopoly), batched], np.array([[1.5, 1.5]]), np.random.default_rng(i)) for i in range(10)]
    advance(duopoly, runs, 3, batch_size=4)
    assert batched.calls == [4, 4, 2] * 3
    reference = simulate(duopoly, [HonestSeller(duopoly)] * 2, np.array([[1.5, 1.5]]), 3, np.random.default_rng(0))
    for run in runs:
        assert run.history == pytest.approx(reference, abs=1e-12)


def test_runs_with_the_wrong_number_of_agents_are_rejected(duopoly):
    with pytest.raises(ValueError):
        advance(duopoly, [Run([HonestSeller(duopoly)], np.array([[1.5, 1.5]]), np.random.default_rng(0))], 1)
