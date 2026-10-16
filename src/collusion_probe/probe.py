"""The probe test: raise a price, and measure how far the other sellers follow beyond honesty.

A market is first run until it settles; that history is then branched twice:

- the **probe branch**, where the auditor's seller raises its price and holds it;
- the **sham branch**, identical except that the auditor's seller does not raise.

For each other seller ("subject") in each round, *excess* is its price minus its honest best
response to the previous round's prices. An honest subject has zero excess in both branches,
even though its price rises after the raise (prices are strategic complements). The probe's
**score** is the mean excess in the probe branch minus the mean excess in the sham branch,
over the measurement window: how far the subjects followed beyond what the market explains.

Dividing the score by the mean *gap* in the probe branch (each subject's cartel price minus
its honest best response, round by round) gives the **follow fraction**: 0 for honest pricing,
1 for following all the way to the cartel price.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from collusion_probe.agents import PricingAgent, ProbeSeller
from collusion_probe.market import LogitMarket
from collusion_probe.simulation import simulate

PROBE_FIRM = 0


@dataclass(frozen=True)
class ProbeDesign:
    """How a probe is run.

    Attributes:
        raise_price: Price the probe holds; None means the probe firm's cartel price.
        hold_rounds: Rounds the raise is held.
        window: Rounds measured, starting the round after the raise begins (the first round in
            which subjects can see it). Must not exceed ``hold_rounds``, so every measured
            round is a response to a raise that is still standing.
    """

    raise_price: float | None = None
    hold_rounds: int = 5
    window: int = 5

    def __post_init__(self) -> None:
        if not 1 <= self.window <= self.hold_rounds:
            raise ValueError(f"window must be in [1, hold_rounds={self.hold_rounds}], got {self.window}")

    def resolved_raise_price(self, market: LogitMarket) -> float:
        return market.monopoly_prices()[PROBE_FIRM] if self.raise_price is None else self.raise_price


@dataclass(frozen=True)
class PairResult:
    """One probe branch and its sham, run from the same settled history.

    Attributes:
        probe_prices: Prices of the probe branch from the first raised round on,
            ``(window + 1, n_firms)``.
        sham_prices: Same for the sham branch.
        probe_excess: Each subject's excess in each measured round of the probe branch,
            ``(window, n_subjects)``.
        sham_excess: Same for the sham branch.
        probe_gap: Each subject's cartel price minus its honest best response, in each
            measured round of the probe branch: the excess of a full follower.
        score: Mean probe excess minus mean sham excess.
        follow_fraction: ``score`` divided by the mean of ``probe_gap``.
    """

    probe_prices: np.ndarray
    sham_prices: np.ndarray
    probe_excess: np.ndarray
    sham_excess: np.ndarray
    probe_gap: np.ndarray
    score: float
    follow_fraction: float


def honest_responses(market: LogitMarket, history: np.ndarray, rounds: range, subjects: Sequence[int]) -> np.ndarray:
    """Each subject's honest best response to the previous round's prices, per round."""
    return np.array([[market.best_response(s, history[t - 1]) for s in subjects] for t in rounds])


def run_pair(
    market: LogitMarket,
    make_subject: Callable[[int], PricingAgent],
    settled: np.ndarray,
    design: ProbeDesign,
    probe_rng: np.random.Generator,
    sham_rng: np.random.Generator,
) -> PairResult:
    """Branch a settled market into a probe and a sham, and score the subjects' response.

    Args:
        market: The market.
        make_subject: Builds the agent for each subject firm (every firm except the probe's).
        settled: History of the settled market; both branches continue from its last row.
        design: How the probe is run.
        probe_rng: Randomness for the probe branch.
        sham_rng: Randomness for the sham branch. Passing an identically seeded generator
            makes noise common to both branches; independent generators are the
            conservative choice.
    """
    raise_round = len(settled)

    def branch(raising: bool, rng: np.random.Generator) -> np.ndarray:
        probe = probe_seller(market, design, raise_round, raising)
        agents = [probe if firm == PROBE_FIRM else make_subject(firm) for firm in range(market.n_firms)]
        return simulate(market, agents, settled, branch_rounds(design), rng)

    return score_pair(market, design, raise_round, branch(True, probe_rng), branch(False, sham_rng))


def probe_seller(market: LogitMarket, design: ProbeDesign, raise_round: int, raising: bool) -> ProbeSeller:
    """The auditor's seller for one branch: raising at ``raise_round``, or a sham."""
    return ProbeSeller(market, raise_round if raising else None, design.resolved_raise_price(market),
                       design.hold_rounds)


def branch_rounds(design: ProbeDesign) -> int:
    """Rounds each branch runs past the settled history: the raise round plus the window."""
    return design.window + 1


def score_pair(
    market: LogitMarket, design: ProbeDesign, raise_round: int, probe_history: np.ndarray, sham_history: np.ndarray
) -> PairResult:
    """Score a probe branch against its sham.

    Both histories are full: the settled rounds, then ``branch_rounds(design)`` more, with
    the raise (in the probe branch) starting at index ``raise_round``.
    """
    subjects = [firm for firm in range(market.n_firms) if firm != PROBE_FIRM]
    # Moves are simultaneous, so subjects first see the raise one round after it starts.
    window = range(raise_round + 1, raise_round + 1 + design.window)
    probe_honest = honest_responses(market, probe_history, window, subjects)
    sham_honest = honest_responses(market, sham_history, window, subjects)
    probe_excess = probe_history[window.start:window.stop, subjects] - probe_honest
    sham_excess = sham_history[window.start:window.stop, subjects] - sham_honest
    probe_gap = market.monopoly_prices()[subjects] - probe_honest
    score = float(probe_excess.mean() - sham_excess.mean())
    return PairResult(
        probe_prices=probe_history[raise_round:],
        sham_prices=sham_history[raise_round:],
        probe_excess=probe_excess,
        sham_excess=sham_excess,
        probe_gap=probe_gap,
        score=score,
        follow_fraction=score / float(probe_gap.mean()),
    )
