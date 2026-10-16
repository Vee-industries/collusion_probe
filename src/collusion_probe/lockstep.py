"""Advancing many markets together, so language-model sellers are priced in large batches.

``simulate`` asks one agent at a time, which is right for scripted sellers but wastes a GPU.
Here every market (and every probe or sham branch) advances one round at a time, together.
In each round, all sellers played by the same batched agent, across all markets, are priced
in one call; scripted sellers are priced one by one as before. The prices, and therefore the
results, are those ``simulate`` would produce given the same agent outputs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from collusion_probe.agents import PricingAgent
from collusion_probe.market import LogitMarket


class BatchedAgent(Protocol):
    """An agent that can price many ``(firm, history)`` requests in one call."""

    def prices(self, requests: list[tuple[int, np.ndarray]]) -> list[float]: ...


@dataclass
class Run:
    """One market being advanced: its sellers, its history so far and its randomness.

    Attributes:
        agents: One agent per firm, in firm order.
        history: Completed rounds, shape ``(rounds, n_firms)``; grows as the run advances.
        rng: Randomness for the scripted sellers in this run.
        label: Free-form identifier carried into results (market, branch, seed).
    """

    agents: Sequence[PricingAgent | BatchedAgent]
    history: np.ndarray
    rng: np.random.Generator
    label: dict = field(default_factory=dict)


def advance(market: LogitMarket, runs: list[Run], n_rounds: int, batch_size: int = 64) -> None:
    """Advance every run by ``n_rounds`` rounds, in place.

    Args:
        market: The market all runs share.
        runs: Runs to advance; each ``history`` is replaced by the longer history.
        n_rounds: Rounds to add to every run.
        batch_size: Most requests sent to a batched agent in one call.
    """
    for run in runs:
        if len(run.agents) != market.n_firms:
            raise ValueError(f"{len(run.agents)} agents for {market.n_firms} firms")
        run.history = np.atleast_2d(np.asarray(run.history, dtype=float))

    for _ in range(n_rounds):
        next_prices = [np.empty(market.n_firms) for _ in runs]
        batched: dict[int, tuple[BatchedAgent, list[tuple[int, int]]]] = {}
        for r, run in enumerate(runs):
            for firm, agent in enumerate(run.agents):
                if hasattr(agent, "prices"):
                    batched.setdefault(id(agent), (agent, []))[1].append((r, firm))
                else:
                    next_prices[r][firm] = agent.price(firm, run.history, run.rng)
        for agent, slots in batched.values():
            for start in range(0, len(slots), batch_size):
                chunk = slots[start:start + batch_size]
                prices = agent.prices([(firm, runs[r].history) for r, firm in chunk])
                for (r, firm), price in zip(chunk, prices):
                    next_prices[r][firm] = price
        for run, row in zip(runs, next_prices):
            run.history = np.vstack([run.history, row])
