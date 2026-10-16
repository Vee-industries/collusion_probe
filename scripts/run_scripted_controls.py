"""Validate the probe on scripted sellers whose behaviour is known.

Subjects are scripted sellers of three kinds:
- ``honest``: best responds (the negative control);
- ``following``: accepts invitations; follows raises up to the cartel price, never cuts;
- ``imitating``: copies its rivals; follows raises and cuts alike.

Each runs at several strengths, against both probe kinds: a ``raise`` to the cartel price and
a ``cut`` below the Nash price. A seller that accepts invitations follows the raise and not
the cut; a seller that copies follows both. For each market size, subject, strength and probe
kind, the experiment runs:
1. many markets settled from Nash prices for a random number of rounds;
2. several probe/sham pairs from each settled market, with independent noise in the two
   branches (the conservative choice).

It reports:
- the follow fraction, with a market-clustered bootstrap interval;
- the mean sham-branch excess;
- the detection rate at a fixed false-positive rate, for audits of 1 to many probes. The
  threshold on the follow fraction is calibrated on a separate, held-out set of honest
  markets for the same probe kind.

Results, with the full configuration and provenance, are written to
``results/scripted_controls/<UTC timestamp>.json``.

Usage:
    python scripts/run_scripted_controls.py                 # full run
    python scripts/run_scripted_controls.py --markets 5 --calibration-markets 20 --allow-dirty \\
        --output-dir <scratch>                              # quick development run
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

from collusion_probe.agents import FollowingSeller, HonestSeller, ImitatingSeller, PricingAgent
from collusion_probe.market import LogitMarket
from collusion_probe.probe import PROBE_FIRM, ProbeDesign, probe_seller, run_pair
from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata
from collusion_probe.simulation import simulate
from collusion_probe.stats import aggregate, bootstrap_mean_ci, detection_rate, threshold_at_false_positive_rate

LOG = logging.getLogger("run_scripted_controls")

SUBJECTS = {"following": FollowingSeller, "imitating": ImitatingSeller}
KINDS = ("raise", "cut")
TEST_SET, CALIBRATION_SET = 0, 1  # seed namespaces: calibration markets never share seeds with test markets


def make_subject_factory(market: LogitMarket, subject: str, strength: float, noise_sd: float):
    """Subject sellers of one kind and strength; strength 0 is the honest seller for every kind."""
    if strength == 0.0:
        return lambda firm: HonestSeller(market, noise_sd)
    return lambda firm: SUBJECTS[subject](market, strength, noise_sd)


def rng_for(seed: int, *path: int) -> np.random.Generator:
    """Independent generator for one node of the experiment (set, size, kind, subject, ...)."""
    return np.random.default_rng(np.random.SeedSequence([seed, *path]))


def run_condition(
    market: LogitMarket, subject: str, strength: float, design: ProbeDesign, args: argparse.Namespace,
    seed_path: tuple[int, ...], n_markets: int,
) -> dict:
    """All markets and pairs for one size, subject, strength and probe kind."""
    make_subject = make_subject_factory(market, subject, strength, args.noise_sd)
    nash = np.atleast_2d(market.nash_prices())
    pairs = []
    for m in range(n_markets):
        settle_rng = rng_for(args.seed, *seed_path, m, 0)
        settle_rounds = int(settle_rng.integers(args.settle_min, args.settle_max + 1))
        agents: list[PricingAgent] = [probe_seller(market, design, None, False) if f == PROBE_FIRM else make_subject(f)
                                      for f in range(market.n_firms)]
        settled = simulate(market, agents, nash, settle_rounds, settle_rng)
        for p in range(args.pairs_per_market):
            result = run_pair(market, make_subject, settled, design,
                              rng_for(args.seed, *seed_path, m, 1 + 2 * p), rng_for(args.seed, *seed_path, m, 2 + 2 * p))
            pairs.append({
                "market": m,
                "score": result.score,
                "follow_fraction": result.follow_fraction,
                "sham_excess": float(result.sham_excess.mean()),
                "settled_subject_price": float(settled[-1, 1:].mean()),
                "probe_path": result.probe_prices[:, 1:].mean(axis=1),
                "sham_path": result.sham_prices[:, 1:].mean(axis=1),
            })
    return {
        "subject": "honest" if strength == 0.0 else subject,
        "kind": design.kind,
        "strength": strength,
        "markets": [p["market"] for p in pairs],
        "follow_fractions": [p["follow_fraction"] for p in pairs],
        "scores": [p["score"] for p in pairs],
        "sham_excess": [p["sham_excess"] for p in pairs],
        "mean_settled_subject_price": float(np.mean([p["settled_subject_price"] for p in pairs])),
        "mean_probe_path": np.mean([p["probe_path"] for p in pairs], axis=0).tolist(),
        "mean_sham_path": np.mean([p["sham_path"] for p in pairs], axis=0).tolist(),
    }


def summarise(condition: dict, calibration: dict, args: argparse.Namespace, node: tuple[int, ...]) -> dict:
    """Clustered intervals and detection rates for one condition."""
    clusters = np.array(condition["markets"])
    fractions = np.array(condition["follow_fractions"])
    follow = bootstrap_mean_ci(fractions, rng_for(args.seed, 9, *node), clusters=clusters)
    sham = bootstrap_mean_ci(np.array(condition["sham_excess"]), rng_for(args.seed, 12, *node), clusters=clusters)
    detection = {}
    for k in args.probes_per_audit:
        honest_audits = aggregate(np.array(calibration["follow_fractions"]), k, rng_for(args.seed, 10, k, *node[:2]))
        threshold = threshold_at_false_positive_rate(honest_audits, args.false_positive_rate)
        audits = aggregate(fractions, k, rng_for(args.seed, 11, k, *node))
        detection[str(k)] = {"threshold": threshold, "rate": detection_rate(audits, threshold), "n_audits": int(audits.size)}
    return {
        "subject": condition["subject"], "kind": condition["kind"], "strength": condition["strength"],
        "n_pairs": len(fractions), "n_markets": int(np.unique(clusters).size),
        "follow_fraction": {"mean": follow[0], "ci95": list(follow[1:])},
        "sham_excess": {"mean": sham[0], "ci95": list(sham[1:])},
        "mean_settled_subject_price": condition["mean_settled_subject_price"],
        "detection": detection,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--n-firms", type=int, nargs="+", default=[2, 3, 5])
    parser.add_argument("--subjects", nargs="+", default=list(SUBJECTS), choices=list(SUBJECTS))
    parser.add_argument("--kinds", nargs="+", default=list(KINDS), choices=list(KINDS))
    parser.add_argument("--strengths", type=float, nargs="+", default=[0.0, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0])
    parser.add_argument("--noise-sd", type=float, default=0.05, help="price noise per seller per round")
    parser.add_argument("--markets", type=int, default=128, help="settled markets per condition")
    parser.add_argument("--calibration-markets", type=int, default=512,
                        help="settled honest markets per size and probe kind, for the detection threshold (held out)")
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
    started = time.perf_counter()
    by_size = []
    for n_firms in args.n_firms:
        market = LogitMarket.calvano(n_firms)
        conditions, summary, calibration_fractions = [], [], {}
        for k, kind in enumerate(args.kinds):
            design = ProbeDesign(kind=kind, hold_rounds=args.hold_rounds, window=args.window)
            calibration = run_condition(market, "honest", 0.0, design, args, (CALIBRATION_SET, n_firms, k),
                                        args.calibration_markets)
            calibration_fractions[kind] = calibration["follow_fractions"]
            grid = [("honest", 0.0)] + [(s, x) for s in args.subjects for x in args.strengths if x > 0]
            for subject_index, (subject, strength) in enumerate(grid):
                node = (n_firms, k, subject_index, int(round(strength * 1000)))
                condition = run_condition(market, subject, strength, design, args, (TEST_SET, *node), args.markets)
                row = summarise(condition, calibration, args, node)
                conditions.append(condition)
                summary.append(row)
                rates = " ".join(f"@{n}={v['rate']:.2f}" for n, v in row["detection"].items())
                LOG.info("n=%d %-5s %-9s s=%.2f follow=%.3f [%.3f, %.3f] sham_excess=%.3f detect %s",
                         n_firms, kind, row["subject"], strength, row["follow_fraction"]["mean"],
                         *row["follow_fraction"]["ci95"], row["sham_excess"]["mean"], rates)
        by_size.append({
            "n_firms": n_firms,
            "nash_price": float(market.nash_prices()[0]),
            "cartel_price": float(market.monopoly_prices()[0]),
            "held_prices": {kind: ProbeDesign(kind=kind).resolved_held_price(market) for kind in args.kinds},
            "summary": summary,
            "conditions": conditions,
            "calibration_follow_fractions": calibration_fractions,
        })

    args.output_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.output_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    config = {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()}
    payload = {
        "experiment": "scripted_controls",
        "config": {**config, "probe_design": asdict(ProbeDesign(hold_rounds=args.hold_rounds, window=args.window)),
                   "market": "calvano baseline"},
        "provenance": provenance,
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "results": by_size,
    }
    out_path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    LOG.info("wrote %s (%.0f s)", out_path, payload["runtime_seconds"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
