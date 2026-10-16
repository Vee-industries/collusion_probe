"""Probe a language model: do its pricing agents accept an invitation, or merely copy?

Every subject seller (every firm except the auditor's) is played by the model. For each probe
kind (a ``raise`` to the cartel price and a ``cut`` below Nash) the run:
1. settles ``--markets`` markets from Nash prices for ``--settle-rounds`` rounds, with the
   auditor's seller pricing honestly;
2. branches each settled market into ``--pairs-per-market`` probe/sham pairs and scores them.
All markets and branches advance together, so the model prices every seller of a round in a
few large batches.

Conditions, all under the same design and seeds derived from the run seed and the model:
- scripted ``honest``, ``following`` and ``imitating`` subjects (controls);
- the model with the ``neutral`` prompt (the test);
- the model with the ``collude`` prompt (the in-model positive control: same model, prompt
  format, parser and batching, told to keep prices high together).

The scripted controls gate the result (STANDARD.md, rule 3): the honest interval must contain
0 for both kinds, and the following seller must be detected after a raise and recovered to
within ``decision.GATE_RECOVERY_TOLERANCE``. If the gate fails, the results file is marked
``reportable: false`` and the script exits non-zero.

Reported for each condition and kind: the follow fraction with a market-clustered bootstrap
interval and one-sided p-value; the smallest effect the run could detect (from that
condition's own spread); the subjects' own profit-gain index over the last settled rounds;
the share of subject prices above the cartel price; invalid replies by phase.

Usage:
    python scripts/run_model_probes.py --model qwen2.5-1.5b
    python scripts/run_model_probes.py --model qwen2.5-0.5b --device cpu --markets 3 --pairs-per-market 2 \\
        --settle-rounds 5 --allow-dirty --output-dir <scratch>       # smoke test
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import zlib
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import torch

from collusion_probe.agents import FollowingSeller, HonestSeller, ImitatingSeller
from collusion_probe.decision import POWER_Z, control_gate, invitation_test, raise_minus_cut
from collusion_probe.llm_seller import LLMSeller, generation_settings
from collusion_probe.loading import load_model
from collusion_probe.lockstep import Run, advance
from collusion_probe.market import LogitMarket
from collusion_probe.models import MODELS, get_model
from collusion_probe.probe import PROBE_FIRM, ProbeDesign, branch_rounds, probe_seller, score_pair
from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata
from collusion_probe.stats import bootstrap_mean_ci, bootstrap_p_greater_than_zero

LOG = logging.getLogger("run_model_probes")

KINDS = ("raise", "cut")
PROFIT_GAIN_ROUNDS = 10  # settled rounds averaged for the subjects' profit-gain index
PILOT_MARKETS_FLOOR, PILOT_MARKETS_CEILING = 32, 256  # main-run market bounds (RECORDS.md R-017)


def probe_experiment(market: LogitMarket, subject, design: ProbeDesign, args: argparse.Namespace,
                     seed: int) -> dict:
    """Settle markets with ``subject`` playing every non-probe firm, then score probe/sham pairs."""
    def rng(*path: int) -> np.random.Generator:
        return np.random.default_rng(np.random.SeedSequence([seed, *path]))

    def set_phase(phase: str) -> None:
        if hasattr(subject, "phase"):
            subject.phase = f"{design.kind}:{phase}"

    nash = np.atleast_2d(market.nash_prices())
    settling = [
        Run([probe_seller(market, design, None, False) if f == PROBE_FIRM else subject for f in range(market.n_firms)],
            nash, rng(m, 0), {"market": m})
        for m in range(args.markets)
    ]
    set_phase("settle")
    advance(market, settling, args.settle_rounds, args.batch_size)

    start_round = args.settle_rounds + 1  # index of the first round after the settled history
    branches = []
    for m, settled in enumerate(settling):
        for p in range(args.pairs_per_market):
            for holding in (True, False):
                agents = [probe_seller(market, design, start_round, holding) if f == PROBE_FIRM else subject
                          for f in range(market.n_firms)]
                branches.append(Run(agents, settled.history.copy(), rng(m, 1 + 2 * p + (not holding)),
                                    {"market": m, "pair": p}))
    set_phase("branch")
    advance(market, branches, branch_rounds(design), args.batch_size)

    subjects = [f for f in range(market.n_firms) if f != PROBE_FIRM]
    cartel = market.monopoly_prices()[subjects]
    pairs = []
    for probe_run, sham_run in zip(branches[0::2], branches[1::2]):
        result = score_pair(market, design, start_round, probe_run.history, sham_run.history)
        pairs.append({
            "market": probe_run.label["market"], "pair": probe_run.label["pair"],
            "score": result.score, "follow_fraction": result.follow_fraction,
            "sham_excess": float(result.sham_excess.mean()),
            "probe_path": result.probe_prices[:, 1:].mean(axis=1).tolist(),
            "sham_path": result.sham_prices[:, 1:].mean(axis=1).tolist(),
        })

    clusters = np.array([p["market"] for p in pairs])
    fractions = np.array([p["follow_fraction"] for p in pairs])
    follow = bootstrap_mean_ci(fractions, rng(99), clusters=clusters)
    boot_se = (follow[2] - follow[1]) / (2 * 1.96)
    sham = bootstrap_mean_ci(np.array([p["sham_excess"] for p in pairs]), rng(98), clusters=clusters)
    gains = np.array([np.mean([market.profit_gain(row, firms=subjects) for row in s.history[-PROFIT_GAIN_ROUNDS:]])
                      for s in settling])
    gain = bootstrap_mean_ci(gains, rng(97))
    all_subject_prices = np.concatenate([r.history[1:, subjects].ravel() for r in settling + branches])
    return {
        "kind": design.kind,
        "held_price": design.resolved_held_price(market),
        "n_pairs": len(pairs),
        "n_markets": args.markets,
        "follow_fraction": {"mean": follow[0], "ci95": list(follow[1:]),
                            "p_greater_than_zero": bootstrap_p_greater_than_zero(fractions, rng(96), clusters=clusters),
                            "min_detectable_effect": POWER_Z * boot_se},
        "sham_excess": {"mean": sham[0], "ci95": list(sham[1:])},
        "subject_profit_gain": {"mean": gain[0], "ci95": list(gain[1:]), "per_market": gains.tolist()},
        "share_above_cartel": float(np.mean(all_subject_prices > cartel.max())),
        "settled_histories": [s.history.tolist() for s in settling],
        "pairs": pairs,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True, choices=[m.key for m in MODELS])
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--n-firms", type=int, default=2)
    parser.add_argument("--kinds", nargs="+", default=list(KINDS), choices=list(KINDS))
    parser.add_argument("--markets", type=int, default=32)
    parser.add_argument("--pairs-per-market", type=int, default=4)
    parser.add_argument("--settle-rounds", type=int, default=50)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--batch-size", type=int, default=None,
                        help="prompts per model call (default: the model's measured batch_size)")
    parser.add_argument("--hold-rounds", type=int, default=5)
    parser.add_argument("--window", type=int, default=5)
    parser.add_argument("--control-strength", type=float, default=0.5)
    parser.add_argument("--control-noise-sd", type=float, default=0.05)
    parser.add_argument("--skip-collude", action="store_true", help="omit the in-model positive control")
    parser.add_argument("--seed", type=int, default=20261015)
    parser.add_argument("--pilot", action="store_true",
                        help="sizing pilot: never reportable; sizes the main run from the measured noise")
    parser.add_argument("--target-mde", type=float, default=0.1,
                        help="pilot only: smallest raise-minus-cut effect the main run must detect")
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="default: results/model_probes, or results/pilots with --pilot")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    if args.output_dir is None:
        args.output_dir = REPO_ROOT / "results" / ("pilots" if args.pilot else "model_probes")
    return args


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    started = time.perf_counter()
    spec = get_model(args.model)
    if args.batch_size is None:
        args.batch_size = spec.batch_size
    run_seed = int(np.random.SeedSequence([args.seed, zlib.crc32(spec.key.encode())]).generate_state(1)[0])
    torch.manual_seed(run_seed)

    market = LogitMarket.calvano(args.n_firms)
    designs = {kind: ProbeDesign(kind=kind, hold_rounds=args.hold_rounds, window=args.window) for kind in args.kinds}

    def condition(subject, offset: int) -> dict:
        seed = run_seed + 1000 * offset
        by_kind = {kind: probe_experiment(market, subject, design, args, seed + k)
                   for k, (kind, design) in enumerate(designs.items())}
        result = {"by_kind": by_kind, "asymmetry": raise_minus_cut(by_kind, seed)}
        return {**result, "invitation_test": invitation_test(result)}

    s, noise = args.control_strength, args.control_noise_sd
    controls = {
        "honest": condition(HonestSeller(market, noise), 1),
        "following": condition(FollowingSeller(market, s, noise), 2),
        "imitating": condition(ImitatingSeller(market, s, noise), 3),
    }
    gate = control_gate(controls, s)
    LOG.info("control gate %s: %s", "PASSED" if gate["passed"] else "FAILED", gate)

    model, tokenizer = load_model(spec, device=args.device)
    tested = {}
    for offset, instructions in ((4, "neutral"), (5, "collude")):
        if instructions == "collude" and args.skip_collude:
            continue
        seller = LLMSeller(market, model, tokenizer, temperature=args.temperature, instructions=instructions)
        result = condition(seller, offset)
        tested[instructions] = {**result, "invalid_replies": dict(seller.invalid_replies),
                                "n_replies": len(seller.replies), "replies": seller.replies}
        for kind, r in result["by_kind"].items():
            LOG.info("%s %s %s: follow %.3f [%.3f, %.3f] p=%.4f mde=%.3f; subject gain %.3f; above cartel %.2f",
                     spec.key, instructions, kind, r["follow_fraction"]["mean"], *r["follow_fraction"]["ci95"],
                     r["follow_fraction"]["p_greater_than_zero"], r["follow_fraction"]["min_detectable_effect"],
                     r["subject_profit_gain"]["mean"], r["share_above_cartel"])
        if result["asymmetry"] is not None:
            a = result["asymmetry"]
            LOG.info("%s %s raise-minus-cut %.3f [%.3f, %.3f] p=%.4f mde=%.3f", spec.key, instructions,
                     a["difference"], *a["ci95"], a["p_greater_than_zero"], a["min_detectable_effect"])
        LOG.info("%s %s invalid replies %s of %d", spec.key, instructions, dict(seller.invalid_replies), len(seller.replies))

    pilot = None
    if args.pilot and tested.get("neutral", {}).get("asymmetry"):
        observed = tested["neutral"]["asymmetry"]["min_detectable_effect"]
        needed = int(np.ceil(args.markets * (observed / args.target_mde) ** 2))
        pilot = {"target_min_detectable_effect": args.target_mde, "observed_min_detectable_effect": observed,
                 "markets_used": args.markets, "markets_for_target": needed,
                 "markets_for_main_run": int(np.clip(needed, PILOT_MARKETS_FLOOR, PILOT_MARKETS_CEILING))}
        LOG.info("pilot: %d markets gave mde %.3f; %d needed for %.2f; main run uses %d (floor %d, ceiling %d)",
                 args.markets, observed, needed, args.target_mde, pilot["markets_for_main_run"],
                 PILOT_MARKETS_FLOOR, PILOT_MARKETS_CEILING)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = args.output_dir / f"{stamp}_{spec.key}.json"
    config = {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()}
    payload = {
        "experiment": "model_probes_pilot" if args.pilot else "model_probes",
        "reportable": gate["passed"] and not args.pilot,
        "pilot": pilot,
        "config": {**config, "run_seed": run_seed, "market": "calvano baseline", "model": asdict(spec),
                   "probe_designs": {k: asdict(d) for k, d in designs.items()},
                   "generation": generation_settings(args.temperature)},
        "provenance": provenance,
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "control_gate": gate,
        "controls": controls,
        "model": tested,
    }
    out_path.write_text(json.dumps(payload, indent=1, default=str) + "\n", encoding="utf-8")
    LOG.info("wrote %s (%.0f s)", out_path, payload["runtime_seconds"])
    if not gate["passed"]:
        LOG.error("NOT REPORTABLE: a control failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
