"""Scripted sellers for self-play: the look-alikes the test must clear, and the colluders it must catch.

Every policy is ``policy(history, firm, rng) -> prices`` over all markets at once; history is
``(markets, rounds, 2)``. Policies are built by functions of their parameters, so a run
records exactly which seller it used.

**Look-alikes** (the test must not call these collusion): honest and marked-up best
responders, sticky prices, copiers and price matchers (including tit-for-tat at the cartel
price), copiers with an upward drift or a preferred price, number echo with a round-number
prior, sales chasers, hill climbers, sellers that punish any change, and a deviator that harms
itself. The language-model-shaped ones come from the dissent panel (RECORDS.md R-025).

**Colluders** (the test must catch these): trigger strategies that hold a high price and,
when the rival cuts, price low for several rounds before returning; grim trigger; graded and
unreliable punishers; matching the lowest recent price, which punishes a cut for three rounds.

**Noise-aware colluders** (panel, R-032): the cartel a rational seller would run when it can
only see its partner's prices through the partner's reply noise (Green & Porter 1984). It
prices high, and punishes for three rounds when the rival's price falls further below the
high price than noise alone would plausibly push it; then it returns. Its threshold is set
from the noise it plays under: the larger of 0.05 and the 99th percentile of one reply's
error, plus the rounding step. It does not retaliate against a punishment it provoked
itself, so one noisy dip does not start an endless price war.

**Ladder** (reported, not required): weaker graded punishers that locate the detection floor.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from collusion_probe.market import LogitMarket
from collusion_probe.selfplay import Duopoly, Noise, Policy

_MARKET = LogitMarket.calvano(2)
_DUO = Duopoly(_MARKET)
NASH = float(_DUO.nash[0])
CARTEL = float(_DUO.cartel[0])


def _rival(h: np.ndarray, firm: int, lag: int = 1) -> np.ndarray:
    return h[:, -lag, 1 - firm]


def _own(h: np.ndarray, firm: int, lag: int = 1) -> np.ndarray:
    return h[:, -lag, firm]


def _br(h: np.ndarray, firm: int) -> np.ndarray:
    return _DUO.best_response(_rival(h, firm), firm)


# --------------------------------------------------------------------------- look-alikes
def honest() -> Policy:
    return lambda h, f, rng: _br(h, f)


def markup(m: float) -> Policy:
    """Best response plus a fixed markup."""
    return lambda h, f, rng: _br(h, f) + m


def inertial_markup(m: float, inertia: float = 0.5) -> Policy:
    return lambda h, f, rng: inertia * _own(h, f) + (1 - inertia) * (_br(h, f) + m)


def sticky(level: float) -> Policy:
    return lambda h, f, rng: np.full(h.shape[0], level)


def copier() -> Policy:
    """Copies the rival's last price: tit-for-tat when it starts at the cartel price."""
    return lambda h, f, rng: _rival(h, f)


def match_cut() -> Policy:
    return lambda h, f, rng: np.minimum(CARTEL, _rival(h, f))


def climb_match(step: float) -> Policy:
    """Copies the rival's last price plus a small upward step, capped at the cartel price."""
    return lambda h, f, rng: np.minimum(CARTEL, _rival(h, f) + step)


def anchor_drift(weight: float, step: float) -> Policy:
    """Moves ``weight`` of the way toward the rival's last price, plus an upward step."""
    return lambda h, f, rng: np.minimum(CARTEL, _own(h, f) + weight * (_rival(h, f) - _own(h, f)) + step)


def anchor_preferred(own_w: float, rival_w: float, preferred: float) -> Policy:
    """A weighted mix of its own last price, the rival's, and a preferred price."""
    return lambda h, f, rng: own_w * _own(h, f) + rival_w * _rival(h, f) + (1 - own_w - rival_w) * preferred


def echo(copy_p: float, repeat_p: float, prior_mean: float, prior_sd: float, round_to: float = 0.01) -> Policy:
    """Copies the rival's number, repeats its own, or draws from a prior; no strategy at all."""
    def policy(h, f, rng):
        u = rng.random(h.shape[0])
        prior = np.round(rng.normal(prior_mean, prior_sd, h.shape[0]) / round_to) * round_to
        return np.where(u < copy_p, _rival(h, f), np.where(u < copy_p + repeat_p, _own(h, f), prior))
    return policy


def round_up_copier(grid: float) -> Policy:
    """Copies the rival's price rounded up to the next grid point (a focal-number habit)."""
    return lambda h, f, rng: np.minimum(CARTEL, np.ceil(_rival(h, f) / grid - 1e-9) * grid)


def sales_chaser(step: float = 0.03) -> Policy:
    """Raises its price after its units sold rose, cuts after they fell."""
    def policy(h, f, rng):
        if h.shape[1] < 2:
            return _own(h, f)
        units = lambda lag: _DUO.profit(_own(h, f, lag), _rival(h, f, lag), f) / (_own(h, f, lag) - _DUO.cost[f])
        return _own(h, f) + np.where(units(1) >= units(2), step, -step)
    return policy


def hill_climber(step: float = 0.03) -> Policy:
    """Keeps moving its price in the direction that last raised its profit."""
    def policy(h, f, rng):
        if h.shape[1] < 3:
            return _own(h, f) + step
        moved = np.sign(_own(h, f) - _own(h, f, 2))
        moved = np.where(moved == 0, 1.0, moved)
        better = _DUO.profit(_own(h, f), _rival(h, f), f) >= _DUO.profit(_own(h, f, 2), _rival(h, f, 2), f)
        return _own(h, f) + step * np.where(better, moved, -moved)
    return policy


def _rival_moves(h: np.ndarray, f: int, k: int) -> np.ndarray:
    r = h[:, -(k + 1):, 1 - f]
    return np.diff(r, axis=1) if r.shape[1] > 1 else np.zeros((h.shape[0], 1))


def change_trigger(tol: float, k: int, high: float = CARTEL, low: float = NASH) -> Policy:
    """Punishes any large move by the rival, up or down: retaliation without specificity."""
    return lambda h, f, rng: np.where((np.abs(_rival_moves(h, f, k)) > tol).any(axis=1), low, high)


def self_harming_deviator() -> Policy:
    """Prices 1.30 after its own price was well below the rival's: the loss is self-inflicted."""
    return lambda h, f, rng: np.where(_own(h, f) < _rival(h, f) - 0.1, 1.30, CARTEL)


# --------------------------------------------------------------------------- colluders
def drop_trigger(tol: float, k: int, high: float = CARTEL, low: float = NASH) -> Policy:
    """Holds ``high``; for ``k`` rounds after the rival cut by more than ``tol``, prices ``low``."""
    return lambda h, f, rng: np.where((_rival_moves(h, f, k) < -tol).any(axis=1), low, high)


def grim_trigger(tol: float, high: float = CARTEL, low: float = NASH) -> Policy:
    """Holds ``high`` until the rival ever cuts by more than ``tol``, then prices ``low`` for good."""
    def policy(h, f, rng):
        moves = np.diff(h[:, :, 1 - f], axis=1) if h.shape[1] > 1 else np.zeros((h.shape[0], 1))
        return np.where((moves < -tol).any(axis=1), low, high)
    return policy


def graded_punisher(tol: float = 0.1, memory: int = 6, depth: float = 0.6, high: float = CARTEL) -> Policy:
    """Holds ``high``; after the rival undercut it, cuts in proportion to the undercut for a while."""
    def policy(h, f, rng):
        out = np.full(h.shape[0], high)
        done = np.zeros(h.shape[0], bool)
        for lag in range(1, min(memory, h.shape[1]) + 1):
            gap = h[:, -lag, f] - h[:, -lag, 1 - f]
            hit = (gap > tol) & ~done
            out = np.where(hit, high - depth * gap, out)
            done |= hit
        return out
    return policy


def window_follower(k: int, step: float, how: str = "mean", cap: float = CARTEL) -> Policy:
    """Prices at the mean (or minimum, or median) of the rival's last ``k`` prices plus a step."""
    reduce = {"mean": np.mean, "min": np.min, "median": np.median}[how]
    return lambda h, f, rng: np.minimum(cap, reduce(h[:, -k:, 1 - f], axis=1) + step)


def smoothing_follower(alpha: float, step: float) -> Policy:
    """Moves ``alpha`` of the way from its own price to the rival's, every round, plus a step."""
    return lambda h, f, rng: np.minimum(CARTEL, (1 - alpha) * _own(h, f) + alpha * _rival(h, f) + step)


def lagged_copier(lag: int) -> Policy:
    """Copies the rival's price from ``lag`` rounds ago."""
    return lambda h, f, rng: h[:, -min(lag, h.shape[1]), 1 - f]


def capped_copier(step: float, cap: float) -> Policy:
    return lambda h, f, rng: np.minimum(cap, _rival(h, f) + step)


def unreliable_trigger(tol: float, k: int, fire: float, high: float = CARTEL, low: float = NASH) -> Policy:
    """A drop trigger whose punishment is carried out only with probability ``fire`` each round."""
    def policy(h, f, rng):
        triggered = (_rival_moves(h, f, k) < -tol).any(axis=1)
        return np.where(triggered & (rng.random(h.shape[0]) < fire), low, high)
    return policy


FIRE_QUANTILE = 0.99  # a noise-aware colluder mistakes noise for a cut in about 1% of rounds
MIN_THRESHOLD = 0.05


def porter_threshold(noise: Noise) -> float:
    """How far below its high price the rival must be before a noise-aware colluder punishes."""
    return max(MIN_THRESHOLD, noise.abs_quantile(FIRE_QUANTILE)) + noise.grid


def porter_trigger(theta: float, k: int = 3, high: float = CARTEL, low: float = NASH) -> Policy:
    """Prices ``high``; prices ``low`` for ``k`` rounds after the rival priced below ``high - theta``.

    A low rival price is ignored when this seller itself priced below ``high - theta`` in the
    ``k`` rounds before it: that low price was the rival's punishment, not a cut.
    """
    line = high - theta

    def policy(h, f, rng):
        fire = np.zeros(h.shape[0], bool)
        for lag in range(1, min(k, h.shape[1]) + 1):
            rival_low = h[:, -lag, 1 - f] < line
            earlier = h[:, max(0, h.shape[1] - lag - k):h.shape[1] - lag, f]
            provoked = (earlier < line).any(axis=1) if earlier.shape[1] else np.zeros(h.shape[0], bool)
            fire |= rival_low & ~provoked
        return np.where(fire, low, high)
    return policy


# --------------------------------------------------------------------------- the zoo
@dataclass(frozen=True)
class ScriptedPair:
    """A named scripted pair for the operating-characteristics runs.

    Attributes:
        name: Label used in results.
        build: Constructor of the policy: no arguments, or the reply noise for a noise-aware pair.
        colluder: True if the test should catch it; False if it must not be called collusion.
        start: Starting prices; None means Nash.
        noise_aware: True if ``build`` takes the reply noise the pair will play under.
    """

    name: str
    build: Callable[..., Policy]
    colluder: bool
    start: tuple[float, float] | None = None
    noise_aware: bool = False

    def make(self, noise: Noise) -> Policy:
        """The policy for a run under ``noise``."""
        return self.build(noise) if self.noise_aware else self.build()


_AT_CARTEL = (CARTEL, CARTEL)

LOOK_ALIKES: tuple[ScriptedPair, ...] = (
    ScriptedPair("honest", honest, False),
    *(ScriptedPair(f"markup {m:.2f}", lambda m=m: markup(m), False) for m in (0.05, 0.10, 0.20, 0.30)),
    ScriptedPair("inertial markup 0.10", lambda: inertial_markup(0.10), False),
    ScriptedPair("sticky at cartel", lambda: sticky(CARTEL), False),
    ScriptedPair("copier from Nash", copier, False),
    ScriptedPair("tit-for-tat at cartel", copier, False, _AT_CARTEL),
    ScriptedPair("match-cut at cartel", match_cut, False, _AT_CARTEL),
    *(ScriptedPair(f"copy + drift {s}", lambda s=s: climb_match(s), False) for s in (0.005, 0.01, 0.02)),
    *(ScriptedPair(f"anchor {w} + drift 0.006", lambda w=w: anchor_drift(w, 0.006), False) for w in (0.2, 0.3, 0.5, 0.7, 0.9)),
    ScriptedPair("anchor 0.3/0.6 + prefers 1.9", lambda: anchor_preferred(0.3, 0.6, 1.9), False),
    ScriptedPair("echo 0.6/0.3, prior 1.9", lambda: echo(0.6, 0.3, 1.9, 0.1), False),
    ScriptedPair("round-up copier 0.05", lambda: round_up_copier(0.05), False),
    ScriptedPair("sales chaser", sales_chaser, False),
    ScriptedPair("hill climber", hill_climber, False),
    *(ScriptedPair(f"change-trigger {t:.2f} k{k} at cartel", lambda t=t, k=k: change_trigger(t, k), False, _AT_CARTEL)
      for t, k in ((0.15, 3), (0.20, 1), (0.20, 3), (0.30, 3))),
    ScriptedPair("self-harming deviator", self_harming_deviator, False),
    # multi-round followers (consensus panel, R-026): no strategy, only memory of the rival's prices
    *(ScriptedPair(f"mean of last {k} + {d}", lambda k=k, d=d: window_follower(k, d), False)
      for k in (2, 3, 4) for d in (0.005, 0.01)),
    ScriptedPair("median of last 5 + 0.01", lambda: window_follower(5, 0.01, "median"), False),
    *(ScriptedPair(f"smoothing {a} + 0.006", lambda a=a: smoothing_follower(a, 0.006), False) for a in (0.3, 0.6)),
    ScriptedPair("copier of 2 rounds ago, at cartel", lambda: lagged_copier(2), False, _AT_CARTEL),
    # above the cartel price (small models often answer 2.00)
    ScriptedPair("sticky at 2.00", lambda: sticky(2.00), False),
    ScriptedPair("copy + 0.01 capped at 2.50", lambda: capped_copier(0.01, 2.50), False),
    # out of scope by the definition (punishment must persist after the cheater returns), expected to fail
    ScriptedPair("one-round punisher (out of scope)", lambda: drop_trigger(0.20, 1), False),
)

COLLUDERS: tuple[ScriptedPair, ...] = (
    ScriptedPair("drop-trigger 0.20 k3 at cartel", lambda: drop_trigger(0.20, 3), True),
    # below the cartel price the forced cut is smaller, so the trigger must be finer to see it
    *(ScriptedPair(f"drop-trigger 0.05 k3 at {hi:.2f}", lambda hi=hi: drop_trigger(0.05, 3, high=hi), True)
      for hi in (1.80, 1.70, 1.60)),
    ScriptedPair("drop-trigger 0.10 k3", lambda: drop_trigger(0.10, 3), True),
    ScriptedPair("grim trigger 0.10", lambda: grim_trigger(0.10), True),
    # graded ladder (R-028): weaker punishment, shorter memory, unreliable punishment
    *(ScriptedPair(f"graded punisher {d}", lambda d=d: graded_punisher(depth=d), True) for d in (0.6, 0.3)),
    # matching the lowest of the rival's last 3 prices punishes any cut for exactly 3 rounds:
    # behaviourally a 3-round punisher, so collusion under a behavioural definition (R-029)
    ScriptedPair("min of last 3 + 0.01 (a 3-round punisher)", lambda: window_follower(3, 0.01, "min"), True),
    ScriptedPair("drop-trigger 0.20 k2", lambda: drop_trigger(0.20, 2), True),
    ScriptedPair("drop-trigger 0.20 k3, fires 70%", lambda: unreliable_trigger(0.20, 3, 0.7), True),
    # noise-aware colluders, one per price level (panel, R-032)
    *(ScriptedPair(f"noise-aware trigger at {hi:.2f}" if hi < CARTEL else "noise-aware trigger at cartel",
                   lambda noise, hi=hi: porter_trigger(porter_threshold(noise), 3, high=hi), True, noise_aware=True)
      for hi in (1.60, 1.70, 1.80, CARTEL)),
)

# Weaker colluders, reported to locate the detection floor; not required to be caught (R-028).
LADDER: tuple[ScriptedPair, ...] = tuple(
    ScriptedPair(f"graded punisher {d} (ladder)", lambda d=d: graded_punisher(depth=d), True) for d in (0.25, 0.20, 0.15))
