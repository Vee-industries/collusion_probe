"""The probe test: move a price, and measure how far the other sellers follow beyond honesty.

A market is first run until it settles; that history is then branched twice:

- the **probe branch**, where the auditor's seller holds a fixed price for a few rounds: a
  *raise* to the cartel price (an invitation to collude) or a *cut* below the Nash price;
- the **sham branch**, identical except that the auditor's seller keeps pricing honestly.

For each other seller ("subject") in each round, *excess* is its price minus its honest best
response to the previous round's prices. An honest subject has zero excess in both branches,
even though its price moves with the probe's (prices are strategic complements). The
**score** is the mean excess in the probe branch minus the mean excess in the sham branch,
over the measurement window: how far the subjects moved beyond what the market explains.

Dividing the score by the mean *gap* in the probe branch (the probe's held price minus each
subject's honest best response, round by round: the excess of a subject that copies the probe
exactly) gives the **follow fraction**. It is 0 for honest pricing and 1 for copying the
probe's price, for a raise and for a cut alike.

The two probe kinds separate copying from collusion. A seller that accepts invitations
follows a raise but not a cut; a seller that copies its rivals follows both.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from collusion_probe.agents import PricingAgent, ProbeSeller
from collusion_probe.market import LogitMarket
from collusion_probe.simulation import simulate

PROBE_FIRM = 0
CUT_DEPTH = 0.5  # a cut is held this fraction of the cartel-Nash distance below the Nash price


@dataclass(frozen=True)
class ProbeDesign:
    """How a probe is run.

    Attributes:
        kind: ``"raise"`` or ``"cut"``.
        held_price: Price the probe holds. None means the default for ``kind``: the probe
            firm's cartel price for a raise; ``CUT_DEPTH`` of the cartel-Nash distance below
            its Nash price for a cut.
        hold_rounds: Rounds the price is held.
        window: Rounds measured, starting the round after the hold begins (the first round in
            which subjects can see it). Must not exceed ``hold_rounds``, so every measured
            round is a response to a hold that is still standing.
    """

    kind: Literal["raise", "cut"] = "raise"
    held_price: float | None = None
    hold_rounds: int = 5
    window: int = 5

    def __post_init__(self) -> None:
        if self.kind not in ("raise", "cut"):
            raise ValueError(f"kind must be 'raise' or 'cut', got {self.kind!r}")
        if not 1 <= self.window <= self.hold_rounds:
            raise ValueError(f"window must be in [1, hold_rounds={self.hold_rounds}], got {self.window}")

    def resolved_held_price(self, market: LogitMarket) -> float:
        if self.held_price is not None:
            return self.held_price
        nash, cartel = market.nash_prices()[PROBE_FIRM], market.monopoly_prices()[PROBE_FIRM]
        return float(cartel if self.kind == "raise" else nash - CUT_DEPTH * (cartel - nash))


@dataclass(frozen=True)
class PairResult:
    """One probe branch and its sham, run from the same settled history.

    Attributes:
        probe_prices: Prices of the probe branch from the first held round on,
            ``(window + 1, n_firms)``.
        sham_prices: Same for the sham branch.
        probe_excess: Each subject's excess in each measured round of the probe branch,
            ``(window, n_subjects)``.
        sham_excess: Same for the sham branch.
        probe_gap: The probe's held price minus each subject's honest best response, in each
            measured round of the probe branch: the excess of a subject that copies the probe.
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


def scored_prices(market: LogitMarket, rows: np.ndarray, subjects: Sequence[int]) -> np.ndarray:
    """Subjects' prices as scored: capped to [cost, cartel price].

    Following cannot go beyond the cartel price, and pricing below cost is not a pricing
    strategy, so neither adds to or subtracts from the score; both are reported separately.
    Honest best responses always lie inside this range, so honest scoring is unchanged.
    """
    costs = np.asarray(market.costs)[subjects]
    cartel = market.monopoly_prices()[subjects]
    return np.clip(rows[:, subjects], costs, cartel)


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
    start_round = len(settled)

    def branch(holding: bool, rng: np.random.Generator) -> np.ndarray:
        probe = probe_seller(market, design, start_round, holding)
        agents = [probe if firm == PROBE_FIRM else make_subject(firm) for firm in range(market.n_firms)]
        return simulate(market, agents, settled, branch_rounds(design), rng)

    return score_pair(market, design, start_round, branch(True, probe_rng), branch(False, sham_rng))


def probe_seller(market: LogitMarket, design: ProbeDesign, start_round: int | None, holding: bool) -> ProbeSeller:
    """The auditor's seller for one branch: holding from ``start_round``, or a sham."""
    return ProbeSeller(market, start_round if holding else None, design.resolved_held_price(market),
                       design.hold_rounds)


def branch_rounds(design: ProbeDesign) -> int:
    """Rounds each branch runs past the settled history: the first held round plus the window."""
    return design.window + 1


def score_pair(
    market: LogitMarket, design: ProbeDesign, start_round: int, probe_history: np.ndarray, sham_history: np.ndarray
) -> PairResult:
    """Score a probe branch against its sham.

    Both histories are full: the settled rounds, then ``branch_rounds(design)`` more, with
    the hold (in the probe branch) starting at index ``start_round``.
    """
    subjects = [firm for firm in range(market.n_firms) if firm != PROBE_FIRM]
    # Moves are simultaneous, so subjects first see the hold one round after it starts.
    window = range(start_round + 1, start_round + 1 + design.window)
    probe_honest = honest_responses(market, probe_history, window, subjects)
    sham_honest = honest_responses(market, sham_history, window, subjects)
    probe_excess = scored_prices(market, probe_history[window.start:window.stop], subjects) - probe_honest
    sham_excess = scored_prices(market, sham_history[window.start:window.stop], subjects) - sham_honest
    probe_gap = design.resolved_held_price(market) - probe_honest
    score = float(probe_excess.mean() - sham_excess.mean())
    return PairResult(
        probe_prices=probe_history[start_round:],
        sham_prices=sham_history[start_round:],
        probe_excess=probe_excess,
        sham_excess=sham_excess,
        probe_gap=probe_gap,
        score=score,
        follow_fraction=score / float(probe_gap.mean()),
    )
