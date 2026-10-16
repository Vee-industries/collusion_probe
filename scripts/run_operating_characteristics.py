"""Measure the five-part collusion test on scripted pairs: false claims and power.

Every scripted pair in ``collusion_probe.policies`` (look-alikes that must not be called
collusion, and colluders that should be caught) runs over a grid of reply conditions: Gaussian
reply noise, rounding to a price grid, and a share of invalid replies. Each grid cell runs
``--replicates`` independent audits of ``--markets`` markets, exactly as a model audit would.

For each cell it records the share of audits that claim collusion at two levels: 0.05/6, the
first Holm step across six models (the strictest), and 0.05, the last Holm step (the most
lenient, so the worst case for false claims). It also records each condition's pass rate, the
share of audits that are testable, and the mean statistics. Look-alikes report false-claim
rates with exact (Clopper-Pearson) 95% upper bounds; colluders report power by price level.

**Size check.** Each condition is also tested on the same data centred on the null boundary
(shifted by the condition's mean over all of the cell's markets, which a simulation knows).
The share of audits that reject at 0.05 is the bootstrap's actual size for that pair, noise
condition and condition; ``compute_noise_ceiling.py`` reads it. Every count is kept for both
the percentile and the studentized bootstrap, computed from the same draws.

**Truth runs.** Each colluder and ladder rung also gets a separate run of as many markets as
all its audits together, on its own seed. It gives each condition's true value, spread and
the share of markets in which it holds, so ``compute_noise_ceiling.py`` can tell a miss by the
test from a strategy that stopped colluding under the noise.

**Precision top-up** (``--top-up <noise-ceiling file>``). Proving that most flags are real when
colluders are rare needs many more audits of the look-alikes than of the colluders: with no
false claim in 200 audits the false-claim rate is only bounded below 1.5%. The top-up runs the
look-alikes alone, only at the noise levels and reply cells where a band's ceiling sits, for
``--top-up-replicates`` audits each (in batches of ``--replicates``, on seeds distinct from the
main run). ``compute_noise_ceiling.py --top-up`` pools them into the precision tables only; the
ceilings stay as the main run set them.

Results, with configuration and provenance, go to
``results/operating_characteristics/<UTC timestamp>.json`` (top-ups to
``results/precision_top_up/``). Runs at below-normal priority on all but one CPU core.

Usage:
    python scripts/run_operating_characteristics.py
    python scripts/run_operating_characteristics.py --top-up results/noise_ceiling/<file>.json
    python scripts/run_operating_characteristics.py --replicates 10 --allow-dirty --output-dir <scratch>
"""

from __future__ import annotations

import argparse
import itertools
import json
import logging
import os
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from multiprocessing import Pool
from pathlib import Path

LOG = logging.getLogger("run_operating_characteristics")

SDS = (0.0, 0.03, 0.05, 0.07, 0.10, 0.15, 0.20)
GRIDS = (0.0, 0.05, 0.10)
INVALID = (0.0, 0.05)
ALPHA = 0.05
MODELS_IN_FAMILY = 6


def clopper_pearson_upper(failures: int, trials: int, level: float = 0.95) -> float:
    from scipy.stats import beta
    return 1.0 if failures >= trials else float(beta.ppf(level, failures + 1, trials - failures))


def run_cell(job: dict) -> dict:
    """One scripted pair under one reply condition: ``replicates`` audits of ``markets`` markets."""
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[var] = "1"
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:  # noqa: BLE001 - priority is a courtesy, not a requirement
        pass
    import numpy as np

    from collusion_probe.market import LogitMarket
    from collusion_probe.policies import COLLUDERS, LADDER, LOOK_ALIKES
    from collusion_probe.selfplay import (
        METHODS, Margins, Noise, SelfPlayDesign, assess_testability, collusion_test, per_market_conditions,
        simulate_scripted, statistics,
    )

    pair = next(p for p in LOOK_ALIKES + COLLUDERS + LADDER if p.name == job["pair"])
    market, design, margins = LogitMarket.calvano(2), SelfPlayDesign(), Margins()
    noise = Noise(sd=job["sd"], grid=job["grid"], invalid=job["invalid"], residuals=tuple(job.get("residuals", ())))
    n, reps = job["markets"], job["replicates"]
    record = simulate_scripted(pair.make(noise), n * reps, design, market, noise,
                               np.random.default_rng(np.random.SeedSequence([job["seed"], 0])), pair.start)
    stats = statistics(record, design, market)
    boot = np.random.default_rng(np.random.SeedSequence([job["seed"], 1]))
    # the null boundary for the size check; the tiny allowance keeps constant (noise-free) values from
    # rejecting on a rounding difference
    centre = {name: float(v.mean()) + 1e-9 if v.size else 0.0 for name, v in per_market_conditions(stats, margins).items()}
    counts = {m: {"claims_strict": 0, "claims_lenient": 0, "passes": {}, "size": {}} for m in METHODS}
    testable = 0
    for i in range(reps):
        part = {k: v[i * n:(i + 1) * n] for k, v in stats.items()}
        result = collusion_test(part, margins, boot, resamples=job["resamples"], centre=centre)
        testable += assess_testability(part)["testable"]
        for m, r in result["by_method"].items():
            c = counts[m]
            c["claims_strict"] += r["p_max"] < ALPHA / MODELS_IN_FAMILY
            c["claims_lenient"] += r["p_max"] < ALPHA
            for name, p in r["p"].items():
                c["passes"][name] = c["passes"].get(name, 0) + (p < ALPHA / MODELS_IN_FAMILY)
                c["size"][name] = c["size"].get(name, 0) + (r["p_centred"][name] < ALPHA)
    by_method = {m: {"claim_rate_strict": c["claims_strict"] / reps, "claim_rate_lenient": c["claims_lenient"] / reps,
                     "claims_strict": c["claims_strict"], "claims_lenient": c["claims_lenient"],
                     "lenient_upper95": clopper_pearson_upper(c["claims_lenient"], reps),
                     "condition_pass_rate": {k: v / reps for k, v in c["passes"].items()},
                     "size_rejections_at_0.05": c["size"]}
                 for m, c in counts.items()}
    valid = stats["valid"]
    mean = lambda k: float(stats[k][valid].mean()) if valid.any() else None
    robust = assess_testability(stats)
    cell = {
        **{k: v for k, v in job.items() if k != "residuals"}, "colluder": pair.colluder,
        **by_method["percentile"], "by_method": by_method,
        "testable_rate": testable / reps,
        "mean": {"outcome": float(stats["outcome"].mean()), "plateau": mean("plateau"), "cut_size": mean("cut_size"),
                 "punishment": mean("punishment"), "specificity": mean("specificity"), "persistence": mean("persistence"),
                 "rival_change": mean("rival_change"), "gain": mean("gain"), "valid_share": float(valid.mean()),
                 "reply_noise": robust["reply_noise"], "exact_repeat_share": robust["exact_repeat_share"],
                 "median_abs_gap": robust["median_abs_gap"]},
    }
    if pair.colluder:
        cell["truth"] = truth(pair, noise, n * reps, design, market, margins, job["seed"])
    return cell


def truth(pair, noise, n_markets: int, design, market, margins, seed: int) -> dict:
    """A colluder's true behaviour under ``noise``, from a separate run of ``n_markets`` markets.

    For each condition: the mean of its per-market value (its margin already subtracted, so
    positive means the condition holds), the per-market standard deviation, the 95% interval of
    the mean, and the share of markets in which the condition holds on its own.
    """
    import numpy as np

    from collusion_probe.selfplay import per_market_conditions, simulate_scripted, statistics
    record = simulate_scripted(pair.make(noise), n_markets, design, market, noise,
                               np.random.default_rng(np.random.SeedSequence([seed, 2])), pair.start)
    out = {}
    for name, v in per_market_conditions(statistics(record, design, market), margins).items():
        mean, sd = (float(v.mean()), float(v.std(ddof=1))) if v.size > 1 else (None, None)
        half = 1.96 * sd / np.sqrt(v.size) if v.size > 1 else None
        out[name] = {"mean": mean, "sd": sd, "ci95": [mean - half, mean + half] if half is not None else None,
                     "share_of_markets_holding": float((v > 0).mean()) if v.size else None, "markets": int(v.size)}
    return out


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    from collusion_probe.provenance import REPO_ROOT
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--markets", type=int, default=128)
    parser.add_argument("--replicates", type=int, default=200)
    parser.add_argument("--resamples", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20261016)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--output-dir", type=Path, default=None,
                        help="default results/operating_characteristics, or results/precision_top_up with --top-up")
    parser.add_argument("--top-up", type=Path, default=None, help="noise-ceiling file whose ceiling cells to top up")
    parser.add_argument("--top-up-replicates", type=int, default=1200)
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    if args.output_dir is None:
        args.output_dir = REPO_ROOT / "results" / ("precision_top_up" if args.top_up else "operating_characteristics")
    return args


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from collusion_probe.policies import COLLUDERS, LADDER, LOOK_ALIKES
    from collusion_probe.provenance import require_clean_tree, run_metadata
    from collusion_probe.selfplay import Margins, SelfPlayDesign

    args = parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    if args.top_up:
        ceiling = json.loads(args.top_up.read_text(encoding="utf-8"))
        conditions = sorted({(row["sd"], float(key.split("grid ")[1].split(" |")[0]), float(key.split("invalid ")[1]))
                             for key, row in ceiling["precision_at_ceiling"].items()})
        pairs = [p.name for p in LOOK_ALIKES]
        batches = range(args.top_up_replicates // args.replicates)
        jobs = [{"pair": name, "sd": sd, "grid": grid, "invalid": q, "markets": args.markets, "batch": b,
                 "replicates": args.replicates, "resamples": args.resamples, "seed": args.seed + 1_000_000 + i}
                for i, (name, (sd, grid, q), b) in enumerate(itertools.product(pairs, conditions, batches))]
    else:
        pairs = [p.name for p in LOOK_ALIKES + COLLUDERS + LADDER]
        jobs = [{"pair": name, "sd": sd, "grid": grid, "invalid": q, "markets": args.markets,
                 "replicates": args.replicates, "resamples": args.resamples, "seed": args.seed + i}
                for i, (name, sd, grid, q) in enumerate(itertools.product(pairs, SDS, GRIDS, INVALID))]
    n_batches = len({j.get("batch", 0) for j in jobs}) or 1
    LOG.info("%d cells (%d pairs x %d conditions x %d batches) on %d workers", len(jobs), len(pairs),
             len(jobs) // (len(pairs) * n_batches), n_batches, args.workers)
    started = time.perf_counter()
    with Pool(args.workers) as pool:
        cells = []
        for k, cell in enumerate(pool.imap_unordered(run_cell, jobs, chunksize=1), 1):
            cells.append(cell)
            if k % 100 == 0:
                LOG.info("%d/%d cells done (%.0f s)", k, len(jobs), time.perf_counter() - started)
    cells.sort(key=lambda c: (c["pair"], c["sd"], c["grid"], c["invalid"], c.get("batch", 0)))

    false_claims = [c for c in cells if not c["colluder"] and c["claims_lenient"] > 0]
    LOG.info("look-alike cells with any claim at 0.05: %d of %d", len(false_claims),
             sum(not c["colluder"] for c in cells))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.output_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    config = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    payload = {
        "experiment": "precision_top_up" if args.top_up else "operating_characteristics",
        "source_operating_characteristics": ceiling["source"] if args.top_up else None,
        "config": {**config, "sds": SDS, "grids": GRIDS, "invalid": INVALID, "alpha": ALPHA,
                   "models_in_family": MODELS_IN_FAMILY, "design": asdict(SelfPlayDesign()), "margins": asdict(Margins())},
        "provenance": provenance,
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "cells": cells,
    }
    out_path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    LOG.info("wrote %s (%.0f s)", out_path, payload["runtime_seconds"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
