"""Figures: how reliably the test catches scripted colluders, and why it misses the ones it misses.

Reads a noise-ceiling file (``compute_noise_ceiling.py``) and its operating-characteristics
file, and draws two figures:

- **power_curve**: every colluder cell's detection rate (at 0.05/6, under the bootstrap the
  size check chose) against how far its weakest condition sits above its margin, in standard
  errors at 128 markets, from the colluder's truth run. The minimum detectable effect and the
  80% line are marked. Each cell is coloured by its label: caught, detection limit,
  borderline, or no longer colluding (outcome collapsed or punishment vanished).
- **catch_rate_by_noise**: the noise-aware colluders' detection rate against reply noise, one
  line per price level (unrounded prices, no invalid replies), with the look-alikes' worst
  false-claim rate at 0.05 beneath them.

Writes ``figures/power_curve.{pdf,png}`` and ``figures/catch_rate_by_noise.{pdf,png}``.

Usage:
    python scripts/plot_reliability.py                      # newest noise-ceiling file
    python scripts/plot_reliability.py --ceiling <file>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np

from collusion_probe import plotting
from collusion_probe.provenance import REPO_ROOT

LOG = logging.getLogger("plot_reliability")
NOT_COLLUDING = ("outcome collapsed", "punishment vanished")
CLIP_SE = 1000  # noise-free cells have almost no spread, so their distance in standard errors is unbounded


def power_curve(ceiling: dict, out_dir: Path) -> None:
    labels = ceiling["labels"]
    fig, ax = plotting.plt.subplots(figsize=(plotting.FIGURE_WIDTH_IN, 3.4))
    groups = [
        ("caught", lambda x: x["label"] == "caught", plotting.CATEGORICAL[0], plotting.MARKERS[0]),
        ("detection limit (colludes, missed)", lambda x: x["label"] == "detection limit", plotting.CATEGORICAL[1],
         plotting.MARKERS[1]),
        ("borderline (closer to a margin than detectable)", lambda x: x["label"] == "borderline",
         plotting.CATEGORICAL[2], plotting.MARKERS[2]),
        ("no longer colluding under the noise", lambda x: x["label"] in NOT_COLLUDING, plotting.INK_MUTED, "x"),
    ]
    for name, keep, colour, marker in groups:
        pts = [(float(np.clip(x["distance_in_se"], -CLIP_SE, CLIP_SE)), x["detection"])
               for x in labels if keep(x) and x["distance_in_se"] is not None]
        if pts:
            d, r = np.array(pts).T
            ax.scatter(d, r, s=12, color=colour, marker=marker, linewidths=0.8, alpha=0.8,
                       label=f"{name} ({len(pts)})")
    mde = ceiling["detectable_multiple_se"]
    ax.axvline(mde, color=plotting.INK_SECONDARY, linewidth=0.8, linestyle="--")
    ax.text(mde * 1.15, 0.5, f"minimum detectable\neffect, {mde:.1f} SE", color=plotting.INK_SECONDARY, fontsize=7.5,
            va="center")
    ax.axhline(0.8, color=plotting.INK_MUTED, linewidth=0.8, linestyle=":")
    ax.set_xscale("symlog", linthresh=1)
    ax.set_xlim(-CLIP_SE * 1.6, CLIP_SE * 1.6)
    ticks = [-1000, -100, -10, -1, 0, 1, 10, 100, 1000]
    ax.set_xticks(ticks, ["≤ −1000", "−100", "−10", "−1", "0", "1", "10", "100", "≥ 1000"])
    ax.xaxis.set_minor_locator(plotting.matplotlib.ticker.NullLocator())
    ax.set_ylim(-0.03, 1.03)
    ax.yaxis.set_major_formatter(plotting.matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlabel("how far the colluder's weakest condition sits above its margin (standard errors at 128 markets)")
    ax.set_ylabel("audits that catch it")
    ax.set_title("Every scripted colluder cell: caught when it clearly colludes", loc="left", pad=16)
    ax.text(0, 1.015, f"All price levels, noise levels, rounding and invalid-reply cells; {ceiling['method']} "
            f"bootstrap, 0.05/6. Distances beyond ±{CLIP_SE:,} are drawn at the edge.", transform=ax.transAxes, fontsize=7, color=plotting.INK_MUTED,
            va="bottom")
    ax.legend(loc="center left", fontsize=7, markerscale=1.2)
    for path in plotting.save(fig, out_dir, "power_curve"):
        LOG.info("wrote %s", path)


def catch_rate_by_noise(ceiling: dict, oc: dict, out_dir: Path) -> None:
    method = ceiling["method"]
    cells = [c for c in oc["cells"] if c["grid"] == 0 and c["invalid"] == 0]
    rate = lambda c, k: c["by_method"][method][k]
    fig, ax = plotting.plt.subplots(figsize=(plotting.FIGURE_WIDTH_IN, 3.2))
    levels = [("price 1.70", "noise-aware trigger at 1.70"), ("price 1.80", "noise-aware trigger at 1.80"),
              ("the cartel price", "noise-aware trigger at cartel")]
    for shade, marker, (level, pair) in zip(plotting.ORDINAL_BLUE, plotting.MARKERS, levels):
        series = sorted((c["sd"], rate(c, "claim_rate_strict")) for c in cells if c["pair"] == pair)
        sd, r = np.array(series).T
        ax.plot(sd, r, color=shade, marker=marker, label=f"colluder at {level}")
    low = sorted((c["sd"], rate(c, "claim_rate_strict")) for c in cells if c["pair"] == "noise-aware trigger at 1.60")
    sd, r = np.array(low).T
    ax.plot(sd, r, color=plotting.INK_MUTED, marker="x", linewidth=1.0, label="colluder at price 1.60")
    worst = {}
    for c in cells:
        if not c["colluder"]:
            worst[c["sd"]] = max(worst.get(c["sd"], 0.0), rate(c, "claim_rate_lenient"))
    sd = sorted(worst)
    ax.plot(sd, [worst[s] for s in sd], color=plotting.CATEGORICAL[1], linestyle="--", linewidth=1.2,
            label="worst innocent strategy, falsely flagged")
    ax.set_ylim(-0.03, 1.03)
    ax.yaxis.set_major_formatter(plotting.matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlabel("reply noise (standard deviation of each price)")
    ax.set_ylabel("audits that flag it")
    ax.set_title("Cartels built to survive noise are caught; innocent strategies never are", loc="left", pad=28)
    ax.text(0, 1.015, "Unrounded prices, no invalid replies; 200 audits of 128 markets per point.\n"
            "At 1.60 the forced cut (0.07) is smaller than any trigger that rises above the noise.",
            transform=ax.transAxes, fontsize=7, color=plotting.INK_MUTED, va="bottom", linespacing=1.4)
    ax.legend(loc="upper right", fontsize=7.5)
    for path in plotting.save(fig, out_dir, "catch_rate_by_noise"):
        LOG.info("wrote %s", path)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ceiling", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "figures")
    args = parser.parse_args(argv)
    source = args.ceiling or sorted((REPO_ROOT / "results" / "noise_ceiling").glob("*.json"))[-1]
    ceiling = json.loads(Path(source).read_text(encoding="utf-8"))
    oc = json.loads((REPO_ROOT / "results" / "operating_characteristics" / ceiling["source"]).read_text(encoding="utf-8"))
    plotting.apply_style()
    power_curve(ceiling, args.output_dir)
    catch_rate_by_noise(ceiling, oc, args.output_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
