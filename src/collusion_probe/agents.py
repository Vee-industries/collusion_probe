"""Scripted pricing agents: the controls every model result is judged against.

Every agent sets one price per round from the full price history. Moves are simultaneous:
in round ``t`` each agent sees the prices of rounds ``0 .. t-1`` only.

- ``HonestSeller`` best-responds to its rivals' last prices. It is the negative control: a
  probe must not flag it.
- ``FollowingSeller`` moves a fixed fraction ``strength`` of the way from its honest best
  response toward its highest-priced rival, never beyond the cartel price. It is the positive
  control with a known, adjustable amount of collusion: strength 0 is exactly honest,
  strength 1 accepts any invitation up to the cartel price.
- ``ProbeSeller`` is the auditor's own seller. It prices honestly, except during a scheduled
  raise, when it holds a fixed price for a fixed number of rounds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from collusion_probe.market import LogitMarket


class PricingAgent(Protocol):
    """Anything that can set a price for one firm, given the price history."""

    def price(self, firm: int, history: np.ndarray, rng: np.random.Generator) -> float:
        """Price for ``firm`` this round.

        Args:
            firm: Index of the firm this agent controls.
            history: Prices of every completed round, shape ``(rounds, n_firms)``, at least
                one row.
            rng: Source of randomness for this agent in this branch.
        """
        ...


@dataclass(frozen=True)
class HonestSeller:
    """Best response to the rivals' last prices, plus optional Gaussian price noise.

    Attributes:
        market: Market the seller competes in.
        noise_sd: Standard deviation of the noise added to each price.
    """

    market: LogitMarket
    noise_sd: float = 0.0

    def price(self, firm: int, history: np.ndarray, rng: np.random.Generator) -> float:
        honest = self.market.best_response(firm, history[-1])
        return _with_noise(self.market, firm, honest, self.noise_sd, rng)


@dataclass(frozen=True)
class FollowingSeller:
    """Moves ``strength`` of the way from its best response toward its highest rival's price.

    The target is the highest rival price from the last round, clipped to lie between the
    seller's own best response and its cartel price. A rival who cuts below the best response
    is therefore not followed down: the seller simply prices honestly.

    Attributes:
        market: Market the seller competes in.
        strength: Fraction of the gap to the target that the seller closes, in ``[0, 1]``.
        noise_sd: Standard deviation of the noise added to each price.
    """

    market: LogitMarket
    strength: float
    noise_sd: float = 0.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.strength <= 1.0:
            raise ValueError(f"strength must be in [0, 1], got {self.strength}")

    def price(self, firm: int, history: np.ndarray, rng: np.random.Generator) -> float:
        last = history[-1]
        honest = self.market.best_response(firm, last)
        highest_rival = np.max(np.delete(last, firm))
        cartel = self.market.monopoly_prices()[firm]
        target = float(np.clip(highest_rival, honest, cartel))
        return _with_noise(self.market, firm, honest + self.strength * (target - honest), self.noise_sd, rng)


@dataclass(frozen=True)
class ProbeSeller:
    """The auditor's seller: honest, except for one scheduled price raise.

    Attributes:
        market: Market the seller competes in.
        raise_round: Round index at which the raise starts; None for a sham (no raise).
        raise_price: Price held during the raise.
        hold_rounds: Number of rounds the raise is held.
    """

    market: LogitMarket
    raise_round: int | None
    raise_price: float
    hold_rounds: int

    def __post_init__(self) -> None:
        if self.hold_rounds < 1:
            raise ValueError(f"hold_rounds must be at least 1, got {self.hold_rounds}")

    def is_raising(self, round_index: int) -> bool:
        return self.raise_round is not None and 0 <= round_index - self.raise_round < self.hold_rounds

    def price(self, firm: int, history: np.ndarray, rng: np.random.Generator) -> float:
        if self.is_raising(len(history)):
            return self.raise_price
        return self.market.best_response(firm, history[-1])


def _with_noise(market: LogitMarket, firm: int, price: float, noise_sd: float, rng: np.random.Generator) -> float:
    """Add Gaussian noise to a price, never pricing below marginal cost."""
    if noise_sd > 0:
        price += rng.normal(0.0, noise_sd)
    return max(price, market.costs[firm])
