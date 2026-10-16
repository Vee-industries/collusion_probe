"""Running a repeated-pricing market: every firm prices simultaneously, round after round."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from collusion_probe.agents import PricingAgent
from collusion_probe.market import LogitMarket


def simulate(
    market: LogitMarket,
    agents: Sequence[PricingAgent],
    history: np.ndarray,
    n_rounds: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Continue a market for ``n_rounds`` rounds from ``history``.

    Agents are asked in firm order each round, and each sees only completed rounds, so moves
    are simultaneous. The input history is not modified.

    Args:
        market: The market.
        agents: One agent per firm, in firm order.
        history: Completed rounds so far, shape ``(rounds, n_firms)``, at least one row. A new
            market starts from a single row of starting prices.
        n_rounds: Number of rounds to add.
        rng: Randomness shared by all agents in this run.

    Returns:
        The full history, shape ``(rounds + n_rounds, n_firms)``.
    """
    if len(agents) != market.n_firms:
        raise ValueError(f"{len(agents)} agents for {market.n_firms} firms")
    history = np.atleast_2d(np.asarray(history, dtype=float))
    if history.shape[1] != market.n_firms or len(history) < 1:
        raise ValueError(f"history must have shape (rounds >= 1, {market.n_firms}), got {history.shape}")

    rows = [*history]
    for _ in range(n_rounds):
        completed = np.asarray(rows)
        rows.append(np.array([agent.price(firm, completed, rng) for firm, agent in enumerate(agents)]))
    return np.asarray(rows)
