"""Check the collusion test at one model's own reply behaviour, before that model is audited.

The operating-characteristics grid uses Gaussian reply noise. Language models do not answer
like that: mostly exact repeats, snapping to round numbers, and rare jumps. So, for each model,
this script takes the reply errors its reply pilot measured (``run_reply_pilot.py``: each
reply minus the median reply to the same fixed history) and replays every scripted pair with
exactly those errors, its rounding and its invalid-reply rate:

- every look-alike, 200 audits of 128 markets;
- every colluder and ladder rung, likewise, plus a separate truth run of 25,600 markets. The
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
    parser.add_argument("--replicates", type=int, default=200)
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
    pairs = [p.name for p in LOOK_ALIKES + COLLUDERS + LADDER]
    jobs = [{"pair": name, "sd": round(noise["sd"], 4), "grid": noise["grid"], "invalid": noise["invalid"],
             "residuals": noise["residuals"], "markets": args.markets, "replicates": args.replicates,
             "resamples": args.resamples, "seed": base + i} for i, name in enumerate(pairs)]
    with Pool(args.workers) as pool:
        cells = sorted(pool.map(run_cell, jobs, chunksize=1), key=lambda c: c["pair"])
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
