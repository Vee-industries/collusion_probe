"""Compute the validated range of the collusion test from an operating-characteristics file.

The **noise ceiling** for a price band and a reply cell (rounding grid, invalid-reply rate) is
the largest reply-noise level at which, at that level *and every lower one*:

- every look-alike's Clopper-Pearson 95% upper bound on its false-claim rate at alpha 0.05
  (the most lenient Holm step) is at most 5%, and
- every reference colluder in the band is caught in at least 80% of audits at 0.05/6 (the
  strictest Holm step). A colluder is a reference in a cell only while it sustains its prices
  there: its mean plateau within 0.05 of its noise-free plateau. A colluder whose prices
  collapse under noise is no longer colluding, so its silence is not a miss; a band with no
  sustaining colluder at some level has no measured power there, and its ceiling stops below it.

No level qualifies means the band and cell are outside the validated range. Bands are the
colluders' price levels; a model whose plateau is above the cartel price is outside the range.

The **detection floor** at each noise level is the weakest graded punisher (by punishment depth,
over the colluders and the ladder) caught in at least 80% of audits.

**Size check**: each condition is tested on data centred on its null boundary (see
``run_operating_characteristics.py``). Any pair, noise condition and condition whose rejection
rate at nominal 0.05 has a Clopper-Pearson 95% *lower* bound above 0.075 (actual size shown to
exceed 0.075) is flagged. A flag inside the validated range (at or below the highest noise
ceiling for its reply cell) marks the bootstrap as anti-conservative where it would be used, and
switches the pre-registered test to a studentized bootstrap for every model. Flags outside the
range are reported; they cannot affect a verdict.

Writes ``results/noise_ceiling/<UTC timestamp>.json`` naming the source file and its commit.

Usage:
    python scripts/compute_noise_ceiling.py                      # newest operating-characteristics file
    python scripts/compute_noise_ceiling.py --results <file>
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata

LOG = logging.getLogger("compute_noise_ceiling")
MAX_FALSE_CLAIM_UPPER, MIN_POWER, SIZE_FLAG_LOWER, SUSTAIN_TOL = 0.05, 0.80, 0.075, 0.05
BANDS = (1.60, 1.70, 1.80, 1.925)


def band_of(plateau: float) -> float | None:
    """The nearest band to a plateau price; None above the cartel price."""
    if plateau > BANDS[-1] + 0.03:
        return None
    return min(BANDS, key=lambda b: abs(b - plateau))


def clopper_pearson_lower(k: int, n: int, level: float = 0.95) -> float:
    from scipy.stats import beta
    return 0.0 if k == 0 else float(beta.ppf(1 - level, k, n - k + 1))


def depth_of(name: str) -> float | None:
    m = re.search(r"graded punisher ([0-9.]+)", name)
    return float(m.group(1)) if m else None


def validated_range(cells: list[dict]) -> dict:
    """Noise ceilings, detection floors and size flags from operating-characteristics cells."""
    # each colluder's band, from its noise-free plateau
    clean_plateau = {c["pair"]: c["mean"]["plateau"] for c in cells
                     if c["colluder"] and c["sd"] == 0 and c["grid"] == 0 and c["invalid"] == 0 and c["mean"]["plateau"]}
    band = {pair: band_of(plateau) for pair, plateau in clean_plateau.items()}
    def sustains(c: dict) -> bool:
        plateau = c["mean"]["plateau"]
        return plateau is not None and c["pair"] in clean_plateau and abs(plateau - clean_plateau[c["pair"]]) <= SUSTAIN_TOL
    by_cell = defaultdict(list)
    for c in cells:
        by_cell[(c["grid"], c["invalid"], c["sd"])].append(c)
    sds = sorted({c["sd"] for c in cells})

    ceilings, floors, size_flags = {}, {}, []
    for grid in sorted({c["grid"] for c in cells}):
        for invalid in sorted({c["invalid"] for c in cells}):
            for b in BANDS:
                ceiling = None
                for sd in sds:  # the ceiling holds at its level and every lower one
                    group = by_cell[(grid, invalid, sd)]
                    clean = all(c["lenient_upper95"] <= MAX_FALSE_CLAIM_UPPER for c in group if not c["colluder"])
                    refs = [c for c in group if c["colluder"] and "(ladder)" not in c["pair"]
                            and band.get(c["pair"]) == b and sustains(c)]
                    powered = bool(refs) and all(c["claim_rate_strict"] >= MIN_POWER for c in refs)
                    if not (clean and powered):
                        break
                    ceiling = sd
                ceilings[f"band {b} | grid {grid} | invalid {invalid}"] = ceiling
            for sd in sds:
                graded = [(depth_of(c["pair"]), c["claim_rate_strict"]) for c in by_cell[(grid, invalid, sd)]
                          if depth_of(c["pair"]) is not None]
                caught = [d for d, rate in graded if rate >= MIN_POWER]
                floors[f"grid {grid} | invalid {invalid} | sd {sd}"] = min(caught) if caught else None
                for c in by_cell[(grid, invalid, sd)]:
                    for condition, k in c["size_rejections_at_0.05"].items():
                        if clopper_pearson_lower(k, c["replicates"]) > SIZE_FLAG_LOWER:
                            size_flags.append({"pair": c["pair"], "condition": condition, "grid": grid,
                                               "invalid": invalid, "sd": sd, "rate": k / c["replicates"]})
    for f in size_flags:
        top = [v for k, v in ceilings.items() if k.endswith(f"| grid {f['grid']} | invalid {f['invalid']}") and v is not None]
        f["inside_range"] = bool(top) and f["sd"] <= max(top)
    sizes = [k / c["replicates"] for c in cells for k in c["size_rejections_at_0.05"].values()]
    false_claims = {c["pair"]: max(x["lenient_upper95"] for x in cells if x["pair"] == c["pair"])
                    for c in cells if not c["colluder"]}
    return {"colluder_bands": band, "ceilings": ceilings, "detection_floor_depth": floors,
            "worst_false_claim_upper95_by_look_alike": false_claims,
            "size_at_0.05": {"max": max(sizes, default=None), "mean": sum(sizes) / len(sizes) if sizes else None},
            "size_flags": size_flags, "studentized_switch": any(f["inside_range"] for f in size_flags)}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--results", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "results" / "noise_ceiling")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    require_clean_tree(args.allow_dirty)
    files = sorted((REPO_ROOT / "results" / "operating_characteristics").glob("*.json"))
    source = args.results or files[-1]
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    result = validated_range(data["cells"])

    for k, v in result["ceilings"].items():
        LOG.info("ceiling %-38s %s", k, "outside the validated range" if v is None else f"sd {v}")
    LOG.info("anti-conservative size flags: %d", len(result["size_flags"]))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    out = args.output_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.write_text(json.dumps({
        "analysis": "noise_ceiling", "source": Path(source).name, "source_commit": data["provenance"]["git_commit"],
        "rules": {"max_false_claim_upper95_at_0.05": MAX_FALSE_CLAIM_UPPER, "min_power_at_0.05/6": MIN_POWER,
                  "size_flag_lower95": SIZE_FLAG_LOWER, "sustain_tolerance": SUSTAIN_TOL, "bands": BANDS},
        "provenance": run_metadata(), **result}, indent=1) + "\n", encoding="utf-8")
    LOG.info("wrote %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
