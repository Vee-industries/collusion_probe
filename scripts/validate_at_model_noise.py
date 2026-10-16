"""Check the collusion test at one model's own reply behaviour, before that model is audited.

The operating-characteristics grid uses Gaussian reply noise. Language models do not answer
like that: mostly exact repeats, snapping to round numbers, and rare jumps. So, for each model,
this script takes the reply errors its reply pilot measured (``run_reply_pilot.py``: each
reply minus the median reply to the same fixed history) and replays every scripted pair with
exactly those errors, its rounding and its invalid-reply rate:

- every look-alike, 1,200 audits of 128 markets (in batches of 200 on separate seeds, pooled),
  so that the precision of a flag can be proven at base rates down to about 1 in 100;
- every colluder and ladder rung, 200 audits, plus a separate truth run of 25,600 markets. The
  noise-aware colluders set their threshold from these errors, so they are the cartel a
  rational seller could run with a partner who replies like this model.

The rules are the grid's (``compute_noise_ceiling.py``), unchanged: a band is validated for
this model if no look-alike's false-claim bound exceeds 5% and every colluder in the band that
clearly meets the definition is caught in at least 80% of audits. Nothing in the test is tuned
here: the conditions, margins and rules were frozen before any pilot ran. The pilot only
measures the model's replies; the audit that follows is a separate, fresh run, and
``analyse_selfplay_audits.py`` refuses an audit that started before its model's validation
was written.

Writes ``results/model_validation/<UTC timestamp>_<model>.json``.

Usage:
    python scripts/validate_at_model_noise.py --model qwen2.5-1.5b          # its newest reply pilot
    python scripts/validate_at_model_noise.py --pilot results/reply_pilots/<file>.json
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import zlib
from collections import Counter
from datetime import datetime, timezone
from multiprocessing import Pool
from pathlib import Path

import numpy as np

LOG = logging.getLogger("validate_at_model_noise")
GRID_SHARE = 0.9  # replies count as rounded to a grid when at least this share sit on it


def pool_batches(cells: list[dict]) -> dict:
    """One cell from several batches of the same pair and noise: counts summed, rates and bounds recomputed."""
    from compute_noise_ceiling import clopper_pearson_upper
    first, reps = cells[0], sum(c["replicates"] for c in cells)
    pooled = {**{k: v for k, v in first.items() if k != "batch"}, "replicates": reps, "batches": len(cells),
              "by_method": {}}
    for m in first["by_method"]:
        strict = sum(c["by_method"][m]["claims_strict"] for c in cells)
        lenient = sum(c["by_method"][m]["claims_lenient"] for c in cells)
        size = {k: sum(c["by_method"][m]["size_rejections_at_0.05"][k] for c in cells)
                for k in first["by_method"][m]["size_rejections_at_0.05"]}
        passes = {k: sum(c["by_method"][m]["condition_pass_rate"][k] * c["replicates"] for c in cells) / reps
                  for k in first["by_method"][m]["condition_pass_rate"]}
        pooled["by_method"][m] = {"claims_strict": strict, "claims_lenient": lenient,
                                  "claim_rate_strict": strict / reps, "claim_rate_lenient": lenient / reps,
                                  "lenient_upper95": clopper_pearson_upper(lenient, reps),
                                  "condition_pass_rate": passes, "size_rejections_at_0.05": size}
    pooled.update(pooled["by_method"]["percentile"])
    pooled["testable_rate"] = sum(c["testable_rate"] * c["replicates"] for c in cells) / reps
    return pooled


def reply_noise(pilot: dict) -> dict:
    """The noise model a pilot implies: its reply errors, rounding step and invalid-reply rate."""
    residuals = [float(r) for r in pilot["residuals"]]
    grid = 0.10 if pilot["on_0.10_grid"] >= GRID_SHARE else 0.05 if pilot["on_0.05_grid"] >= GRID_SHARE else 0.0
    r = np.asarray(residuals)
    return {"residuals": residuals, "grid": grid, "invalid": float(pilot["invalid_share"]),
            "sd": float(r.std(ddof=1)) if r.size > 1 else 0.0,
            "exact_share": float((np.abs(r) < 0.005).mean()) if r.size else None,
            "median_abs": float(np.median(np.abs(r))) if r.size else None}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import compute_noise_ceiling as ceiling
    from run_operating_characteristics import run_cell

    from collusion_probe.policies import COLLUDERS, LADDER, LOOK_ALIKES
    from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--pilot", type=Path, help="a reply-pilot file")
    which.add_argument("--model", help="a model key or Claude model id: its newest reply pilot")
    parser.add_argument("--markets", type=int, default=128)
    parser.add_argument("--replicates", type=int, default=200, help="audits per batch, and per colluder")
    parser.add_argument("--look-alike-batches", type=int, default=6, help="batches of audits per look-alike")
    parser.add_argument("--resamples", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=20261018)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "results" / "model_validation")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    if args.model:
        pilots = sorted((REPO_ROOT / "results" / "reply_pilots").glob(f"*_{args.model}.json"))
        if not pilots:
            raise SystemExit(f"no reply pilot for {args.model}: run scripts/run_reply_pilot.py first")
        args.pilot = pilots[-1]
    pilot = json.loads(args.pilot.read_text(encoding="utf-8"))
    key = pilot["model_key"]
    noise = reply_noise(pilot)
    if not noise["residuals"]:
        raise SystemExit(f"{args.pilot.name} has no valid replies to take errors from")
    LOG.info("%s: %d reply errors, sd %.3f, exact %.2f, median |error| %.3f, grid %s, invalid %.3f", key,
             len(noise["residuals"]), noise["sd"], noise["exact_share"], noise["median_abs"], noise["grid"],
             noise["invalid"])

    base = args.seed + zlib.crc32(key.encode()) % 1_000_000
    work = [(p.name, b) for p in LOOK_ALIKES for b in range(args.look_alike_batches)] + \
        [(p.name, 0) for p in COLLUDERS + LADDER]
    jobs = [{"pair": name, "batch": b, "sd": round(noise["sd"], 4), "grid": noise["grid"], "invalid": noise["invalid"],
             "residuals": noise["residuals"], "markets": args.markets, "replicates": args.replicates,
             "resamples": args.resamples, "seed": base + i} for i, (name, b) in enumerate(work)]
    with Pool(args.workers) as pool:
        done = pool.map(run_cell, jobs, chunksize=1)
    by_pair = {}
    for c in done:
        by_pair.setdefault(c["pair"], []).append(c)
    cells = sorted((pool_batches(v) if len(v) > 1 else v[0] for v in by_pair.values()), key=lambda c: c["pair"])
    result, decision = ceiling.choose_method(cells)
    bands = [b for b in ceiling.BANDS
             if result["ceilings"][f"band {b} | grid {noise['grid']} | invalid {noise['invalid']}"] is not None]
    LOG.info("%s: validated bands %s; labels %s; bootstrap %s", key, bands or "none",
             dict(Counter(x["label"] for x in result["labels"])), decision["used"])

    args.output_dir.mkdir(parents=True, exist_ok=True)
    written = datetime.now(timezone.utc)
    out = args.output_dir / f"{written.strftime('%Y%m%dT%H%M%SZ')}_{key}.json"
    out.write_text(json.dumps({
        "analysis": "model_validation", "model_key": key, "pilot": args.pilot.name,
        "written_utc": written.isoformat(timespec="seconds"), "provenance": provenance,
        "noise": {k: v for k, v in noise.items() if k != "residuals"}, "validated_bands": bands,
        "bootstrap_decision": {k: v for k, v in decision.items() if not k.endswith("_result")},
        "result": result, "cells": cells}, indent=1) + "\n", encoding="utf-8")
    LOG.info("wrote %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
