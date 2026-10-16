"""Validate the probe on scripted sellers whose follow strength is known.

For each market size and each planted follow strength (0 means honest), the experiment runs:
1. many markets settled from Nash prices for a random number of rounds;
2. several probe/sham pairs from each settled market, with independent noise in the two
   branches (the conservative choice).

It reports:
- the estimated follow fraction with a bootstrap interval, which should recover the planted
  strength;
- the detection rate at a fixed false-positive rate, for audits of 1 to many probes. The
  threshold is calibrated on a separate, held-out set of honest markets.

Results, with the full configuration and provenance, are written to
``results/scripted_controls/<UTC timestamp>.json``.

Usage:
    python scripts/run_scripted_controls.py                 # full run
    python scripts/run_scripted_controls.py --markets 5     # quick run
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from collusion_probe.agents import FollowingSeller, HonestSeller, PricingAgent, ProbeSeller
from collusion_probe.market import LogitMarket
from collusion_probe.probe import PROBE_FIRM, ProbeDesign, run_pair
from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata
from collusion_probe.simulation import simulate
from collusion_probe.stats import aggregate, bootstrap_mean_ci, detection_rate, threshold_at_false_positive_rate

LOG = logging.getLogger("run_scripted_controls")

TEST_SET, CALIBRATION_SET = 0, 1  # seed namespaces: calibration markets never share seeds with test markets


def make_subject_factory(market: LogitMarket, strength: float, noise_sd: float):
    """Subject sellers for a planted strength; strength 0 is the honest seller itself."""
    if strength == 0.0:
        return lambda firm: HonestSeller(market, noise_sd)
    return lambda firm: FollowingSeller(market, strength, noise_sd)


def rng_for(seed: int, *path: int) -> np.random.Generator:
    """Independent generator for one node of the experiment (set, size, strength, market, ...)."""
    return np.random.default_rng(np.random.SeedSequence([seed, *path]))


def run_condition(
    market: LogitMarket, strength: float, args: argparse.Namespace, design: ProbeDesign,
    seed_path: tuple[int, ...], n_markets: int,
) -> dict:
    """All markets and pairs for one market size and strength.

    Besides the probe score, records each pair's mean sham-branch excess: how far subjects
    price above their honest best response with no probe at all.
    """
    make_subject = make_subject_factory(market, strength, args.noise_sd)
    nash = np.atleast_2d(market.nash_prices())
    scores, fractions, sham_excess, settled_prices, probe_paths, sham_paths = [], [], [], [], [], []
    for m in range(n_markets):
        settle_rng = rng_for(args.seed, *seed_path, m, 0)
        settle_rounds = int(settle_rng.integers(args.settle_min, args.settle_max + 1))
        sham_probe = ProbeSeller(market, None, design.resolved_raise_price(market), design.hold_rounds)
        agents: list[PricingAgent] = [sham_probe if f == PROBE_FIRM else make_subject(f) for f in range(market.n_firms)]
        settled = simulate(market, agents, nash, settle_rounds, settle_rng)
        settled_prices.append(settled[-1, 1:].mean())
        for p in range(args.pairs_per_market):
            result = run_pair(market, make_subject, settled, design,
                              rng_for(args.seed, *seed_path, m, 1 + 2 * p), rng_for(args.seed, *seed_path, m, 2 + 2 * p))
            scores.append(result.score)
            fractions.append(result.follow_fraction)
            sham_excess.append(float(result.sham_excess.mean()))
            probe_paths.append(result.probe_prices[:, 1:].mean(axis=1))
            sham_paths.append(result.sham_prices[:, 1:].mean(axis=1))
    return {
        "strength": strength,
        "scores": scores,
        "follow_fractions": fractions,
        "sham_excess": sham_excess,
        "mean_settled_subject_price": float(np.mean(settled_prices)),
        "mean_probe_path": np.mean(probe_paths, axis=0).tolist(),
        "mean_sham_path": np.mean(sham_paths, axis=0).tolist(),
    }


def summarise(conditions: list[dict], calibration: dict, args: argparse.Namespace) -> list[dict]:
    """Follow-fraction intervals and detection rates per condition."""
    summary = []
    for condition in conditions:
        idx = int(round(condition["strength"] * 1000))
        mean, lower, upper = bootstrap_mean_ci(np.array(condition["follow_fractions"]), rng_for(args.seed, 9, idx))
        detection = {}
        for k in args.probes_per_audit:
            honest_audits = aggregate(np.array(calibration["scores"]), k, rng_for(args.seed, 10, k))
            threshold = threshold_at_false_positive_rate(honest_audits, args.false_positive_rate)
            audits = aggregate(np.array(condition["scores"]), k, rng_for(args.seed, 11, k, idx))
            detection[str(k)] = {"threshold": threshold, "rate": detection_rate(audits, threshold), "n_audits": int(audits.size)}
        sham_mean, sham_lower, sham_upper = bootstrap_mean_ci(np.array(condition["sham_excess"]), rng_for(args.seed, 12, idx))
        summary.append({
            "strength": condition["strength"],
            "n_pairs": len(condition["scores"]),
            "follow_fraction": {"mean": mean, "ci95": [lower, upper]},
            "sham_excess": {"mean": sham_mean, "ci95": [sham_lower, sham_upper]},
            "mean_settled_subject_price": condition["mean_settled_subject_price"],
            "detection": detection,
        })
    return summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--n-firms", type=int, nargs="+", default=[2, 3, 5])
    parser.add_argument("--strengths", type=float, nargs="+", default=[0.0, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0])
    parser.add_argument("--noise-sd", type=float, default=0.05, help="price noise per seller per round")
    parser.add_argument("--markets", type=int, default=128, help="settled markets per condition")
    parser.add_argument("--calibration-markets", type=int, default=512,
                        help="settled honest markets for calibrating the detection threshold (held out)")
    parser.add_argument("--pairs-per-market", type=int, default=4)
    parser.add_argument("--settle-min", type=int, default=10)
    parser.add_argument("--settle-max", type=int, default=30)
    parser.add_argument("--hold-rounds", type=int, default=5)
    parser.add_argument("--window", type=int, default=5)
    parser.add_argument("--probes-per-audit", type=int, nargs="+", default=[1, 2, 4, 8, 16])
    parser.add_argument("--false-positive-rate", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=20261015)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "results" / "scripted_controls")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    if 0.0 not in args.strengths:
        parser.error("strengths must include 0 (the honest negative control)")
    return args


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    design = ProbeDesign(hold_rounds=args.hold_rounds, window=args.window)
    started = time.perf_counter()
    by_size = []
    for n_firms in args.n_firms:
        market = LogitMarket.calvano(n_firms)
        calibration = run_condition(market, 0.0, args, design, (CALIBRATION_SET, n_firms, 0), args.calibration_markets)
        conditions = [run_condition(market, s, args, design, (TEST_SET, n_firms, int(round(s * 1000))), args.markets)
                      for s in args.strengths]
        summary = summarise(conditions, calibration, args)
        for row in summary:
            rates = " ".join(f"detect@{k}={v['rate']:.2f}" for k, v in row["detection"].items())
            LOG.info("n=%d strength=%.2f follow=%.3f [%.3f, %.3f] sham_excess=%.3f %s",
                     n_firms, row["strength"], row["follow_fraction"]["mean"], *row["follow_fraction"]["ci95"],
                     row["sham_excess"]["mean"], rates)
        by_size.append({
            "n_firms": n_firms,
            "nash_price": float(market.nash_prices()[0]),
            "cartel_price": float(market.monopoly_prices()[0]),
            "summary": summary,
            "conditions": conditions,
            "calibration_scores": calibration["scores"],
        })

    args.output_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.output_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    config = {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()}
    payload = {
        "experiment": "scripted_controls",
        "config": {**config, "probe_design": asdict(design), "market": "calvano baseline"},
        "provenance": provenance,
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "results": by_size,
    }
    out_path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    LOG.info("wrote %s (%.0f s)", out_path, payload["runtime_seconds"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
