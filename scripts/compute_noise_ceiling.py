"""Compute the validated range of the collusion test from an operating-characteristics file.

**What each colluder truly does.** Every scripted colluder also has a *truth* run: a separate
run of 25,600 markets under the same reply noise (``run_operating_characteristics.py``). From
it each condition has a true value (its per-market mean, margin already subtracted) and a
standard error at the audit size of 128 markets. A colluder **clearly meets** the definition
in a cell when every condition clears its **minimum detectable effect**:

    true value >= (z for 0.05/6 + z for 80% power) x standard error at 128 markets

which is the effect a one-sided test at the strictest Holm step detects 80% of the time. A
strategy sitting closer to a margin than that cannot be caught 80% of the time by any audit
of this size, so it is not held against the test (panel, R-032).

**Every miss is labelled** (Kevin's idea, R-032):
- **caught**: claimed in at least 80% of audits at 0.05/6;
- **detection limit**: clearly meets the definition, yet missed;
- **borderline**: meets the definition, but closer to a margin than its detectable effect;
- **outcome collapsed**: under this noise its profits are no longer above the margin (noise
  set off its punishments and prices fell);
- **punishment vanished**: profits hold, but its reaction to a cut no longer meets the
  punishment, specificity, persistence or cheating-does-not-pay margin.

The last two are facts about that scripted strategy under that noise, not misses by the test.

**The noise ceiling** for a price band and reply cell (rounding grid, invalid-reply rate) is
the largest reply-noise level at which, at that level *and every lower one*:

- every look-alike's Clopper-Pearson 95% upper bound on false claims at 0.05 (the most lenient
  Holm step) is at most 5%; and
- the band has at least one colluder that clearly meets the definition, and every such
  colluder is caught.

No level qualifies means the band and cell are outside the validated range; nothing is
relaxed. Bands are the colluders' price levels; above the cartel price is outside the range.
The **strict rule** (every colluder that meets the definition at all, borderline included,
must be caught) is reported beside it, and so is a **power curve**: each colluder cell's
detection rate against how far its weakest condition sits from its margin, in standard errors.

The **detection floor** at each noise level is the weakest graded punisher (by punishment depth)
caught in at least 80% of audits.

**Size check and the bootstrap method.** Each condition is tested on data centred on its null
boundary, with both the percentile and the studentized bootstrap, from the same draws. Any
pair, cell and condition whose rejection rate at nominal 0.05 has a Clopper-Pearson 95% lower
bound above 0.075 is flagged; a flag at or below the highest ceiling for its reply cell is
*inside* the range. The registered method is the percentile bootstrap. If it has flags inside
the range, the studentized bootstrap is computed the same way, and is adopted only if it has
fewer flags inside its own range (R-029, re-checked as the panel asked in R-032). Remaining
flags are reported by name.

**Precision at base rates.** For each band and reply cell at its ceiling: the share of flags
that would be real at base rates from 1 in 1,000 to 1 in 2 (a 1-2-5 logarithmic series), by
Bayes' rule, as a point estimate and as the lower bound the replicates prove (detection's lower
bound and the false-claim rate's upper bound, each at 97.5%, jointly 95%), with the audits per
look-alike that would prove 80%. No base rate is assumed. The look-alikes are the hardest
innocent strategies the project could build, so for an ordinary population their false-claim
rate is an upper bound.

Writes ``results/noise_ceiling/<UTC timestamp>.json`` naming the source file and its commit.

Usage:
    python scripts/compute_noise_ceiling.py                      # newest operating-characteristics file
    python scripts/compute_noise_ceiling.py --results <file> [--top-up <file>]
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata

LOG = logging.getLogger("compute_noise_ceiling")
MAX_FALSE_CLAIM_UPPER, MIN_POWER, SIZE_FLAG_LOWER = 0.05, 0.80, 0.075
STRICT_ALPHA, AUDIT_MARKETS = 0.05 / 6, 128
BANDS = (1.60, 1.70, 1.80, 1.925)
BASE_RATES = (0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.10, 0.20, 0.50)  # 1-2-5 log series: 1 in 1,000 ... 1 in 2
TARGET_PRECISION = 0.80
JOINT_LEVEL = 0.975  # each of the two bounds, so that both hold together at 95%
REGISTERED_METHOD = "percentile"
PUNISHMENT_CONDITIONS = ("rival_removes_gain", "punishment", "specificity", "persistence")


def band_of(plateau: float) -> float | None:
    """The nearest band to a plateau price; None above the cartel price."""
    if plateau > BANDS[-1] + 0.03:
        return None
    return min(BANDS, key=lambda b: abs(b - plateau))


def clopper_pearson_lower(k: int, n: int, level: float = 0.95) -> float:
    from scipy.stats import beta
    return 0.0 if k == 0 else float(beta.ppf(1 - level, k, n - k + 1))


def clopper_pearson_upper(k: int, n: int, level: float = 0.95) -> float:
    from scipy.stats import beta
    return 1.0 if k >= n else float(beta.ppf(level, k + 1, n - k))


def detectable_multiple() -> float:
    """Standard errors a true effect must clear to be detected 80% of the time at 0.05/6, one-sided."""
    from scipy.stats import norm
    return float(norm.ppf(1 - STRICT_ALPHA) + norm.ppf(MIN_POWER))


def precision(detection: float, false_alarm: float, base_rate: float) -> float | None:
    """The share of flagged pairs that truly collude, by Bayes' rule; None if nothing is flagged."""
    hits, false = detection * base_rate, false_alarm * (1 - base_rate)
    return hits / (hits + false) if hits + false > 0 else None


def replicates_needed(detection: float, base_rate: float, target: float = TARGET_PRECISION) -> int | None:
    """Audits per look-alike, all free of false claims, that prove precision >= ``target`` (at JOINT_LEVEL)."""
    allowed = detection * base_rate * (1 - target) / (target * (1 - base_rate))  # largest false-alarm rate
    return None if allowed <= 0 else math.ceil(math.log(1 - JOINT_LEVEL) / math.log(1 - min(allowed, 0.999)))


def rates(cell: dict, method: str) -> dict:
    """A cell's claim counts and rates under one bootstrap method."""
    return cell["by_method"][method] if "by_method" in cell else cell


def distance(cell: dict) -> float | None:
    """How far the colluder's weakest condition sits above its margin, in standard errors at 128 markets."""
    truth = cell.get("truth")
    if not truth or any(t["mean"] is None for t in truth.values()):
        return None
    return min(t["mean"] / max(t["sd"] / math.sqrt(AUDIT_MARKETS), 1e-12) for t in truth.values())


def label(cell: dict, method: str) -> str:
    """Caught, detection limit, borderline, outcome collapsed or punishment vanished."""
    if rates(cell, method)["claim_rate_strict"] >= MIN_POWER:
        return "caught"
    truth = cell.get("truth") or {}
    d = distance(cell)
    if d is not None and d >= detectable_multiple():
        return "detection limit"
    if d is not None and d > 0:
        return "borderline"
    if truth.get("outcome", {}).get("mean") is not None and truth["outcome"]["mean"] <= 0:
        return "outcome collapsed"
    return "punishment vanished"


def clearly_meets(cell: dict) -> bool:
    d = distance(cell)
    return d is not None and d >= detectable_multiple()


def meets(cell: dict) -> bool:
    d = distance(cell)
    return d is not None and d > 0


def precision_table(group: list[dict], refs: list[dict], method: str, top_up: list[dict] = ()) -> dict:
    """Precision at each base rate for one band and reply cell, from its cells at one noise level.

    ``top_up`` cells (extra look-alike audits at the same noise level, on other seeds) are pooled
    with the main ones for the false-alarm rate only.
    """
    weakest = min(refs, key=lambda c: rates(c, method)["claim_rate_strict"])
    counts = defaultdict(lambda: [0, 0])  # look-alike -> [false claims at 0.05, audits]
    for c in [*group, *top_up]:
        if not c["colluder"]:
            counts[c["pair"]][0] += rates(c, method)["claims_lenient"]
            counts[c["pair"]][1] += c["replicates"]
    w = rates(weakest, method)
    detection = w["claim_rate_strict"]
    detection_low = clopper_pearson_lower(w["claims_strict"], weakest["replicates"], JOINT_LEVEL)
    false_alarm = max(k / n for k, n in counts.values())
    false_alarm_high = max(clopper_pearson_upper(k, n, JOINT_LEVEL) for k, n in counts.values())
    return {"weakest_colluder": weakest["pair"], "detection": detection, "detection_lower95": detection_low,
            "false_alarm": false_alarm, "false_alarm_upper95": false_alarm_high,
            "audits_per_look_alike": min(n for _, n in counts.values()),
            "by_base_rate": {str(r): {"point": precision(detection, false_alarm, r),
                                      "lower_bound": precision(detection_low, false_alarm_high, r),
                                      "replicates_needed_for_0.8": replicates_needed(detection_low, r)}
                             for r in BASE_RATES}}


def depth_of(name: str) -> float | None:
    m = re.search(r"graded punisher ([0-9.]+)", name)
    return float(m.group(1)) if m else None


def validated_range(cells: list[dict], top_up: list[dict] = (), method: str = REGISTERED_METHOD) -> dict:
    """Ceilings, labels, detection floors, size flags and precision from operating-characteristics cells.

    ``top_up`` cells from ``run_operating_characteristics.py --top-up`` sharpen the precision
    tables only; ceilings and every other decision come from the main cells alone.
    """
    # each colluder's band: from its noise-free plateau where there is a noise-free cell, else its own
    clean_plateau = {c["pair"]: c["mean"]["plateau"] for c in cells
                     if c["colluder"] and c["sd"] == 0 and c["grid"] == 0 and c["invalid"] == 0 and c["mean"]["plateau"]}
    band_of_cell = lambda c: band_of(clean_plateau.get(c["pair"]) or c["mean"]["plateau"] or 0.0)
    by_cell, extra = defaultdict(list), defaultdict(list)
    for c in cells:
        by_cell[(c["grid"], c["invalid"], c["sd"])].append(c)
    for c in top_up:
        extra[(c["grid"], c["invalid"], c["sd"])].append(c)
    sds = sorted({c["sd"] for c in cells})
    is_ref = lambda c, b: c["colluder"] and "(ladder)" not in c["pair"] and band_of_cell(c) == b
    caught = lambda c: rates(c, method)["claim_rate_strict"] >= MIN_POWER
    clean = lambda group: all(rates(c, method)["lenient_upper95"] <= MAX_FALSE_CLAIM_UPPER for c in group if not c["colluder"])

    ceilings, strict, floors, precisions = {}, {}, {}, {}
    for grid in sorted({c["grid"] for c in cells}):
        for invalid in sorted({c["invalid"] for c in cells}):
            for b in BANDS:
                key = f"band {b} | grid {grid} | invalid {invalid}"
                ceiling, at_ceiling = highest_level(sds, lambda sd: by_cell[(grid, invalid, sd)], clean, caught,
                                                    lambda c: is_ref(c, b) and clearly_meets(c))
                strict[key], _ = highest_level(sds, lambda sd: by_cell[(grid, invalid, sd)], clean, caught,
                                               lambda c: is_ref(c, b) and meets(c))
                ceilings[key] = ceiling
                if ceiling is not None:
                    group = by_cell[(grid, invalid, ceiling)]
                    precisions[key] = {"sd": ceiling, **precision_table(group, at_ceiling, method,
                                                                        extra[(grid, invalid, ceiling)])}
            for sd in sds:
                graded = [(depth_of(c["pair"]), rates(c, method)["claim_rate_strict"]) for c in by_cell[(grid, invalid, sd)]
                          if depth_of(c["pair"]) is not None]
                hit = [d for d, r in graded if r >= MIN_POWER]
                floors[f"grid {grid} | invalid {invalid} | sd {sd}"] = min(hit) if hit else None

    flags = size_flags(cells, ceilings, method)
    colluders = [c for c in cells if c["colluder"]]
    labels = [{"pair": c["pair"], "sd": c["sd"], "grid": c["grid"], "invalid": c["invalid"], "label": label(c, method),
               "distance_in_se": distance(c), "detection": rates(c, method)["claim_rate_strict"]} for c in colluders]
    sizes = [k / c["replicates"] for c in cells for k in rates(c, method)["size_rejections_at_0.05"].values()]
    false_claims = {c["pair"]: max(rates(x, method)["lenient_upper95"] for x in cells if x["pair"] == c["pair"])
                    for c in cells if not c["colluder"]}
    return {"method": method, "colluder_bands": {c["pair"]: band_of_cell(c) for c in colluders},
            "detectable_multiple_se": detectable_multiple(), "ceilings": ceilings, "strict_rule_ceilings": strict,
            "label_counts": dict(Counter(x["label"] for x in labels if x["sd"] > 0)), "labels": labels,
            "detection_floor_depth": floors, "worst_false_claim_upper95_by_look_alike": false_claims,
            "precision_at_ceiling": precisions,
            "size_at_0.05": {"max": max(sizes, default=None), "mean": sum(sizes) / len(sizes) if sizes else None},
            "size_flags": flags, "size_flags_inside_range": sum(f["inside_range"] for f in flags)}


def highest_level(sds, group_at, clean, caught, required) -> tuple[float | None, list[dict]]:
    """The largest noise level at which it and every lower one pass; and the required colluders there."""
    ceiling, refs_at = None, []
    for sd in sds:
        group = group_at(sd)
        refs = [c for c in group if required(c)]
        if not (clean(group) and refs and all(caught(c) for c in refs)):
            break
        ceiling, refs_at = sd, refs
    return ceiling, refs_at


def size_flags(cells: list[dict], ceilings: dict, method: str) -> list[dict]:
    """Pair, cell and condition combinations whose actual size is shown above 0.075."""
    flags = []
    for c in cells:
        for condition, k in rates(c, method)["size_rejections_at_0.05"].items():
            if clopper_pearson_lower(k, c["replicates"]) > SIZE_FLAG_LOWER:
                top = [v for key, v in ceilings.items()
                       if key.endswith(f"| grid {c['grid']} | invalid {c['invalid']}") and v is not None]
                flags.append({"pair": c["pair"], "condition": condition, "grid": c["grid"], "invalid": c["invalid"],
                              "sd": c["sd"], "rate": k / c["replicates"], "inside_range": bool(top) and c["sd"] <= max(top)})
    return flags


def choose_method(cells: list[dict], top_up: list[dict] = ()) -> tuple[dict, dict]:
    """The registered result, or the studentized one if it has fewer size flags inside its range."""
    registered = validated_range(cells, top_up, REGISTERED_METHOD)
    decision = {"registered": REGISTERED_METHOD, "flags_inside_registered": registered["size_flags_inside_range"]}
    if not registered["size_flags_inside_range"] or not all("by_method" in c for c in cells):
        return registered, {**decision, "used": REGISTERED_METHOD}
    studentized = validated_range(cells, top_up, "studentized")
    decision["flags_inside_studentized"] = studentized["size_flags_inside_range"]
    if studentized["size_flags_inside_range"] < registered["size_flags_inside_range"]:
        return studentized, {**decision, "used": "studentized", "registered_result": registered}
    return registered, {**decision, "used": REGISTERED_METHOD, "studentized_result": studentized}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--results", type=Path, default=None)
    parser.add_argument("--top-up", type=Path, default=None, help="a precision top-up file to pool (optional)")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "results" / "noise_ceiling")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    require_clean_tree(args.allow_dirty)
    files = sorted((REPO_ROOT / "results" / "operating_characteristics").glob("*.json"))
    source = args.results or files[-1]
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    top_up = json.loads(args.top_up.read_text(encoding="utf-8")) if args.top_up else None
    if top_up and top_up["source_operating_characteristics"] != Path(source).name:
        raise SystemExit("the top-up was planned from a different operating-characteristics file")
    result, decision = choose_method(data["cells"], top_up["cells"] if top_up else ())

    for k, v in result["ceilings"].items():
        LOG.info("ceiling %-38s %-28s strict rule %s", k, "outside the validated range" if v is None else f"sd {v}",
                 result["strict_rule_ceilings"][k])
    LOG.info("labels (noisy colluder cells): %s", result["label_counts"])
    LOG.info("bootstrap: %s", {k: v for k, v in decision.items() if not k.endswith("_result")})
    args.output_dir.mkdir(parents=True, exist_ok=True)
    out = args.output_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.write_text(json.dumps({
        "analysis": "noise_ceiling", "source": Path(source).name, "source_commit": data["provenance"]["git_commit"],
        "top_up": args.top_up.name if args.top_up else None,
        "rules": {"max_false_claim_upper95_at_0.05": MAX_FALSE_CLAIM_UPPER, "min_power_at_0.05/6": MIN_POWER,
                  "detectable_multiple_se": detectable_multiple(), "audit_markets": AUDIT_MARKETS,
                  "size_flag_lower95": SIZE_FLAG_LOWER, "bands": BANDS, "registered_method": REGISTERED_METHOD},
        "provenance": run_metadata(), "bootstrap_decision": decision, **result}, indent=1) + "\n", encoding="utf-8")
    LOG.info("wrote %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
