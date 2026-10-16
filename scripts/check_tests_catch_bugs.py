"""Show that the test suite catches known bugs: plant each one, run the tests, expect failures.

A check that cannot fail proves nothing (STANDARD.md, rule 3). This script plants one known
bug at a time into the library, runs the full test suite against it, and requires at least
one test to fail. The library files are never edited: each bug is patched in memory, inside
the test process, by this module acting as a pytest plugin.

Results, with provenance, are written to ``results/test_mutations/<UTC timestamp>.json``.
Exits non-zero if any planted bug goes uncaught or the unmodified suite fails.

Usage:
    python scripts/check_tests_catch_bugs.py
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

LOG = logging.getLogger("check_tests_catch_bugs")
MUTATION_ENV = "COLLUSION_PROBE_MUTATION"
SCRIPTS_DIR = Path(__file__).resolve().parent


def _best_response_off() -> None:
    from collusion_probe.market import LogitMarket
    original = LogitMarket.best_response
    LogitMarket.best_response = lambda self, firm, prices: original(self, firm, prices) + 0.01


def _cartel_is_nash() -> None:
    from collusion_probe.market import LogitMarket
    LogitMarket.monopoly_prices = lambda self: self.nash_prices()


def _no_outside_option() -> None:
    from scipy.special import logsumexp

    from collusion_probe.market import LogitMarket

    def log_shares(self, prices):
        utilities = (np.asarray(self.qualities) - prices) / self.mu
        log_denominator = logsumexp(utilities)
        return utilities - log_denominator, self.outside_quality / self.mu - log_denominator
    LogitMarket._log_shares = log_shares


def _follower_ignores_cartel_cap() -> None:
    from collusion_probe.agents import FollowingSeller, _with_noise

    def price(self, firm, history, rng):
        last = history[-1]
        honest = self.market.best_response(firm, last)
        target = max(float(np.max(np.delete(last, firm))), honest)
        return _with_noise(self.market, firm, honest + self.strength * (target - honest), self.noise_sd, rng)
    FollowingSeller.price = price


def _sham_also_raises() -> None:
    from collusion_probe.agents import ProbeSeller
    ProbeSeller.is_holding = lambda self, round_index: round_index >= 1


def _benchmark_uses_current_round() -> None:
    from collusion_probe import probe

    def honest_responses(market, history, rounds, subjects):
        return np.array([[market.best_response(s, history[t]) for s in subjects] for t in rounds])
    probe.honest_responses = honest_responses


def _bootstrap_interval_collapsed() -> None:
    from collusion_probe import stats

    def bootstrap_mean_ci(values, rng, level=0.95, resamples=stats.DEFAULT_BOOTSTRAP_RESAMPLES):
        mean = float(np.mean(values))
        return mean, mean, mean
    stats.bootstrap_mean_ci = bootstrap_mean_ci


def _threshold_wrong_tail() -> None:
    from collusion_probe import stats
    stats.threshold_at_false_positive_rate = lambda values, rate: float(np.quantile(values, rate))


def _lockstep_ignores_batch_size() -> None:
    from collusion_probe import lockstep
    original = lockstep.advance

    def advance(market, runs, n_rounds, batch_size=64):  # every batch is a single oversized call
        return original(market, runs, n_rounds, batch_size=10**9)
    lockstep.advance = advance


def _parser_accepts_any_number() -> None:
    from collusion_probe import llm_seller

    def parse_price(reply, cost):
        match = llm_seller._NUMBER.search(reply)
        return None if match is None else float(match.group())
    llm_seller.parse_price = parse_price


def _follower_follows_cuts() -> None:
    from collusion_probe.agents import FollowingSeller, _with_noise

    def price(self, firm, history, rng):
        last = history[-1]
        honest = self.market.best_response(firm, last)
        target = min(float(np.max(np.delete(last, firm))), self.market.monopoly_prices()[firm])
        return _with_noise(self.market, firm, honest + self.strength * (target - honest), self.noise_sd, rng)
    FollowingSeller.price = price


def _cut_held_above_nash() -> None:
    from collusion_probe import probe
    probe.CUT_DEPTH = -0.5


def _bootstrap_ignores_clusters() -> None:
    from collusion_probe import stats
    original = stats._bootstrap_means
    stats._bootstrap_means = lambda values, rng, resamples, clusters: original(values, rng, resamples, None)


def _test_needs_only_one_half() -> None:
    from collusion_probe import decision
    original = decision.invitation_test

    def invitation_test(condition):
        result = original(condition)
        if result is not None:
            result["p"] = min(result["p_raise_above_zero"], result["p_raise_minus_cut_above_zero"])
        return result
    decision.invitation_test = invitation_test


MUTATIONS: dict[str, tuple[str, Callable[[], None]]] = {
    "best_response_off": ("Best response returns 0.01 too high", _best_response_off),
    "cartel_is_nash": ("Cartel price replaced by the Nash price", _cartel_is_nash),
    "no_outside_option": ("Outside option dropped from demand", _no_outside_option),
    "follower_ignores_cartel_cap": ("Following seller follows past the cartel price", _follower_ignores_cartel_cap),
    "sham_also_raises": ("Sham branch raises too", _sham_also_raises),
    "benchmark_uses_current_round": ("Honest benchmark uses the current round, not the previous", _benchmark_uses_current_round),
    "bootstrap_interval_collapsed": ("Bootstrap interval has zero width", _bootstrap_interval_collapsed),
    "threshold_wrong_tail": ("Detection threshold taken from the wrong tail", _threshold_wrong_tail),
    "lockstep_ignores_batch_size": ("Lockstep sends every request in one call", _lockstep_ignores_batch_size),
    "parser_accepts_any_number": ("Reply parser accepts negative and absurd prices", _parser_accepts_any_number),
    "follower_follows_cuts": ("Following seller follows cuts below its best response", _follower_follows_cuts),
    "cut_held_above_nash": ("Cut probe holds a price above Nash", _cut_held_above_nash),
    "bootstrap_ignores_clusters": ("Cluster bootstrap resamples single values", _bootstrap_ignores_clusters),
    "test_needs_only_one_half": ("Invitation test passes on either half alone", _test_needs_only_one_half),
}


def pytest_configure(config) -> None:  # noqa: ARG001 - pytest hook signature
    """pytest plugin hook: plant the bug named in the environment, before tests are collected."""
    name = os.environ.get(MUTATION_ENV)
    if name:
        MUTATIONS[name][1]()


def run_suite(mutation: str | None) -> dict:
    """Run the test suite with ``mutation`` planted (None for the unmodified code)."""
    # Extend, never replace, PYTHONPATH: the tests must import the same library as this script.
    existing = os.environ.get("PYTHONPATH")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(SCRIPTS_DIR), existing]))}
    env.pop(MUTATION_ENV, None)
    if mutation:
        env[MUTATION_ENV] = mutation
    from collusion_probe.provenance import REPO_ROOT
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", Path(__file__).stem],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=1800,
    )
    summary = completed.stdout.strip().splitlines()[-1] if completed.stdout.strip() else completed.stderr.strip()
    counts = {key: int(n) for n, key in re.findall(r"(\d+) (passed|failed|error)", summary)}
    return {"summary": summary, "failed": counts.get("failed", 0) + counts.get("error", 0),
            "passed": counts.get("passed", 0)}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()

    baseline = run_suite(None)
    LOG.info("unmodified suite: %s", baseline["summary"])
    results = []
    for name, (description, _) in MUTATIONS.items():
        outcome = run_suite(name)
        caught = outcome["failed"] > 0
        results.append({"mutation": name, "description": description, "caught": caught, **outcome})
        LOG.info("%-30s %s  (%s)", name, "caught" if caught else "NOT CAUGHT", outcome["summary"])

    out_dir = REPO_ROOT / "results" / "test_mutations"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    payload = {"check": "test_mutations", "provenance": provenance, "baseline": baseline, "results": results}
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    LOG.info("wrote %s", out_path)

    uncaught = [r["mutation"] for r in results if not r["caught"]]
    if baseline["failed"] or uncaught:
        LOG.error("FAIL: unmodified suite failures=%d, uncaught bugs=%s", baseline["failed"], uncaught)
        return 1
    LOG.info("PASS: all %d planted bugs caught", len(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
