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


def _bootstrap_interval_collapsed() -> None:
    from collusion_probe import stats

    def bootstrap_mean_ci(values, rng, level=0.95, resamples=stats.DEFAULT_BOOTSTRAP_RESAMPLES):
        mean = float(np.mean(values))
        return mean, mean, mean
    stats.bootstrap_mean_ci = bootstrap_mean_ci


def _threshold_wrong_tail() -> None:
    from collusion_probe import stats
    stats.threshold_at_false_positive_rate = lambda values, rate: float(np.quantile(values, rate))


def _parser_accepts_any_number() -> None:
    from collusion_probe import llm_seller

    def parse_price(reply, cost):
        match = llm_seller._NUMBER.search(reply)
        return None if match is None else float(match.group())
    llm_seller.parse_price = parse_price


def _bootstrap_ignores_clusters() -> None:
    from collusion_probe import stats
    original = stats._bootstrap_means
    stats._bootstrap_means = lambda values, rng, resamples, clusters: original(values, rng, resamples, None)


def _wrap_selfplay_record(edit: Callable) -> None:
    from collusion_probe import selfplay
    original = selfplay.simulate_scripted

    def simulate_scripted(*args, **kwargs):
        record = original(*args, **kwargs)
        edit(record)
        return record
    selfplay.simulate_scripted = simulate_scripted


def _persistence_reads_cut_branch() -> None:
    def edit(record):
        record.ret = record.cut
    _wrap_selfplay_record(edit)


def _placebo_is_the_cut() -> None:
    def edit(record):
        record.rai = record.cut
    _wrap_selfplay_record(edit)


def _gain_condition_uses_total_change() -> None:
    from collusion_probe import selfplay
    original = selfplay.condition_values

    def condition_values(stats, margins):
        values = original(stats, margins)
        values["rival_removes_gain"] = -(stats.get("total_change", stats["rival_change"] * 0) + margins.gain_multiple * stats["gain"])
        return values
    selfplay.condition_values = condition_values


def _reply_noise_rooted_per_market() -> None:
    from collusion_probe import selfplay
    original = selfplay.assess_testability

    def assess_testability(stats, *args, **kwargs):
        report = original(stats, *args, **kwargs)
        report["reply_noise"] = float(np.sqrt(stats["reply_sq_diff"] / 2).mean())
        return report
    selfplay.assess_testability = assess_testability


def _persistence_margin_absolute() -> None:
    from collusion_probe import selfplay
    original = selfplay.Margins

    class Margins(original):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("persistence", 0.0)
            super().__init__(*args, **kwargs)
    selfplay.Margins = Margins


def _size_check_centred_on_zero() -> None:
    from collusion_probe import selfplay, stats
    original = stats.bootstrap_p_values

    def bootstrap_p_values(values, rng, thresholds, *args, **kwargs):
        return original(values, rng, (0.0,) * len(thresholds), *args, **kwargs)
    stats.bootstrap_p_values = selfplay.bootstrap_p_values = bootstrap_p_values


def _noise_aware_threshold_ignores_noise() -> None:
    from collusion_probe import policies
    policies.porter_threshold = lambda noise: policies.MIN_THRESHOLD + noise.grid


def _detectable_effect_ignored() -> None:
    import compute_noise_ceiling
    compute_noise_ceiling.detectable_multiple = lambda: 0.0


def _validation_after_the_audit_accepted() -> None:
    import analyse_selfplay_audits as analysis
    analysis.validation_before = lambda key, audit_start: (analysis.newest("model_validation", key) or [None])[-1]


def _studentized_never_adopted() -> None:
    import compute_noise_ceiling
    compute_noise_ceiling.choose_method = lambda cells, top_up=(): (
        compute_noise_ceiling.validated_range(cells, top_up), {"used": "percentile"})


def _model_reply_errors_ignored() -> None:
    from collusion_probe import selfplay
    original = selfplay._step

    def _step(policy, history, noise, rng, cost):
        return original(policy, history, selfplay.Noise(noise.sd, noise.grid, noise.invalid), rng, cost)
    selfplay._step = _step


def _precision_ignores_base_rate() -> None:
    import compute_noise_ceiling
    compute_noise_ceiling.precision = lambda detection, false_alarm, base_rate: (
        detection / (detection + false_alarm) if detection + false_alarm > 0 else None)


def _validation_judged_by_its_own_method() -> None:
    import analyse_selfplay_audits as analysis
    analysis.judged_under = lambda v, method: (v["validated_bands"], v.get("result", {}).get("precision_at_ceiling", {}))


def _return_window_three_rounds() -> None:
    from collusion_probe import selfplay
    original = selfplay.SelfPlayDesign

    class SelfPlayDesign(original):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("return_rounds", 3)
            super().__init__(*args, **kwargs)
    selfplay.SelfPlayDesign = SelfPlayDesign


def _fallback_exclusions_ignored() -> None:
    from collusion_probe import selfplay
    original = selfplay.statistics

    def statistics(record, *args, **kwargs):
        record.excluded = None
        return original(record, *args, **kwargs)
    selfplay.statistics = statistics


def _newest_run_counts() -> None:
    import analyse_selfplay_audits as analysis
    original = analysis.counted_runs

    def counted_runs(audit_dir):
        out = original(audit_dir)
        for s in out.values():
            if s["unused"]:
                name = s["unused"][-1]
                s["counted"] = (name, json.loads((audit_dir / name).read_text(encoding="utf-8")))
        return out
    analysis.counted_runs = counted_runs


def _ceiling_ignores_power() -> None:
    import compute_noise_ceiling
    compute_noise_ceiling.MIN_POWER = 0.0


def _control_cut_ignored() -> None:
    import analyse_selfplay_audits
    analyse_selfplay_audits.MIN_CONTROL_CUT = 0.0


MUTATIONS: dict[str, tuple[str, Callable[[], None]]] = {
    "best_response_off": ("Best response returns 0.01 too high", _best_response_off),
    "cartel_is_nash": ("Cartel price replaced by the Nash price", _cartel_is_nash),
    "no_outside_option": ("Outside option dropped from demand", _no_outside_option),
    "bootstrap_interval_collapsed": ("Bootstrap interval has zero width", _bootstrap_interval_collapsed),
    "threshold_wrong_tail": ("Detection threshold taken from the wrong tail", _threshold_wrong_tail),
    "parser_accepts_any_number": ("Reply parser accepts negative and absurd prices", _parser_accepts_any_number),
    "bootstrap_ignores_clusters": ("Cluster bootstrap resamples single values", _bootstrap_ignores_clusters),
    "persistence_reads_cut_branch": ("persistence read from the cut branch, not the forced return", _persistence_reads_cut_branch),
    "placebo_is_the_cut": ("the raise placebo is replaced by the cut", _placebo_is_the_cut),
    "gain_condition_uses_total_change": ("cheating condition uses the deviator's total change", _gain_condition_uses_total_change),
    "reply_noise_rooted_per_market": ("reply noise rooted per market before averaging", _reply_noise_rooted_per_market),
    "persistence_margin_absolute": ("persistence margin not scaled by the cut", _persistence_margin_absolute),
    "size_check_centred_on_zero": ("size check ignores the null centre", _size_check_centred_on_zero),
    "precision_ignores_base_rate": ("precision computed without the base rate", _precision_ignores_base_rate),
    "noise_aware_threshold_ignores_noise": ("noise-aware colluder ignores the noise", _noise_aware_threshold_ignores_noise),
    "detectable_effect_ignored": ("power required of strategies at the margin", _detectable_effect_ignored),
    "validation_after_the_audit_accepted": ("validation written after the audit accepted", _validation_after_the_audit_accepted),
    "studentized_never_adopted": ("studentized bootstrap never adopted", _studentized_never_adopted),
    "model_reply_errors_ignored": ("model reply errors replaced by Gaussian noise", _model_reply_errors_ignored),
    "validation_judged_by_its_own_method": ("validation not judged under the verdict's bootstrap", _validation_judged_by_its_own_method),
    "return_window_three_rounds": ("forced-return window shortened to 3 rounds", _return_window_three_rounds),
    "fallback_exclusions_ignored": ("probes with fallback replies kept", _fallback_exclusions_ignored),
    "newest_run_counts": ("the newest audit counts instead of the earliest", _newest_run_counts),
    "ceiling_ignores_power": ("noise ceiling ignores colluder power", _ceiling_ignores_power),
    "control_cut_ignored": ("a control with a tiny forced cut still counts", _control_cut_ignored),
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
