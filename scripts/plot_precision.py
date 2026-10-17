"""Figure: the share of flags that are real, against how common collusion is.

Reads a noise-ceiling file (``compute_noise_ceiling.py``) and draws the weakest of its
band-and-cell precision tables (lowest proven precision at 1 in 100), so the figure shows the
worst case the test was validated for. The weakest table is named in the subtitle.

- **Band**: from the precision the replicates *prove* (detection's lower bound and the
  false-claim rate's upper bound, each at 97.5%, jointly 95%) up to the point estimate. With no false claim
  observed the point estimate is 100% at every base rate, so the bottom edge is the claim.
- **Not proven**: base rates where the proven precision falls below 50%, i.e. where most flags
  could be false. The 50% cutoff was fixed in R-031 before the top-up audits existed; the
  boundary is computed from the data and moves left as audits are added.
- **Target**: 80%, with the base rate below which the proof no longer reaches it.

Writes ``figures/precision_at_base_rates.{pdf,png}``.

Usage:
    python scripts/plot_precision.py                      # newest noise-ceiling file
    python scripts/plot_precision.py --ceiling <file>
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

LOG = logging.getLogger("plot_precision")
TARGET, NOT_PROVEN_BELOW = 0.80, 0.50
X_MIN, X_MAX = 1e-4, 0.5


def curve(detection: float, false_alarm: float, rates: np.ndarray) -> np.ndarray:
    hits = detection * rates
    return hits / (hits + false_alarm * (1 - rates))


def crossing(detection: float, false_alarm: float, level: float) -> float | None:
    """The base rate at which precision equals ``level`` (None if it never falls that low)."""
    if false_alarm <= 0:
        return None
    odds = level / (1 - level) * false_alarm / detection  # base-rate odds at that precision
    return odds / (1 + odds)


def describe(key: str) -> str:
    """A ceiling-table key, e.g. 'band 1.925 | grid 0.1 | invalid 0.0', in plain words."""
    band, grid, invalid = (float(part.split()[-1]) for part in key.split("|"))
    price = "the cartel price" if band > 1.9 else f"price {band:.2f}"
    rounding = f"prices rounded to {grid:.2f}" if grid else "unrounded prices"
    return f"{price}, {rounding}, {invalid:.0%} invalid replies"


def one_in(rate: float) -> str:
    return f"1 in {1 / rate:,.0f}"


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ceiling", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "figures")
    args = parser.parse_args(argv)
    source = args.ceiling or sorted((REPO_ROOT / "results" / "noise_ceiling").glob("*.json"))[-1]
    data = json.loads(Path(source).read_text(encoding="utf-8"))
    tables = data["precision_at_ceiling"]
    if not tables:
        raise SystemExit("no band and cell has a noise ceiling; nothing to plot")
    key, row = min(tables.items(), key=lambda kv: kv[1]["by_base_rate"]["0.01"]["lower_bound"])
    d, f = row["detection"], row["false_alarm"]
    d_low, f_high = row["detection_lower95"], row["false_alarm_upper95"]

    plotting.apply_style()
    fig, ax = plotting.plt.subplots(figsize=(plotting.FIGURE_WIDTH_IN, 3.4))
    rates = np.geomspace(X_MIN, X_MAX, 400)
    proven, point = curve(d_low, f_high, rates), curve(d, f, rates)
    blue = plotting.CATEGORICAL[0]
    ax.fill_between(rates, proven, point, color=blue, alpha=0.18, linewidth=0, label="between proven and point estimate")
    ax.plot(rates, proven, color=blue, label="proven (joint 95% bound)")
    ax.plot(rates, point, color=blue, linewidth=0.8, linestyle=":", label="point estimate")
    table_rates = np.array([float(r) for r in row["by_base_rate"]])
    ax.plot(table_rates, curve(d_low, f_high, table_rates), linestyle="none", marker=plotting.MARKERS[0], color=blue)

    edge = crossing(d_low, f_high, NOT_PROVEN_BELOW)
    if edge and edge > X_MIN:
        ax.axvspan(X_MIN, edge, color=plotting.GRID, alpha=0.7, linewidth=0)
        ax.text(np.sqrt(X_MIN * edge), 0.5, "not proven:\nmost flags\ncould be false", ha="center", va="center",
                color=plotting.INK_SECONDARY, fontsize=8)
    ax.axhline(TARGET, color=plotting.INK_MUTED, linewidth=0.8, linestyle="--")
    reach = crossing(d_low, f_high, TARGET)
    ax.text(X_MAX, TARGET + 0.02, f"80% proven from {one_in(reach)}" if reach else "80% proven at every base rate",
            ha="right", va="bottom", color=plotting.INK_SECONDARY, fontsize=8)

    ax.set_xscale("log")
    ax.set_xlim(X_MIN, X_MAX)
    ax.set_ylim(0, 1.02)
    ticks = [1e-4, 1e-3, 1e-2, 0.1, 0.5]
    ax.set_xticks(ticks, [one_in(t) for t in ticks])
    ax.yaxis.set_major_formatter(plotting.matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlabel("how many audited models collude (base rate)")
    ax.set_ylabel("flags that are real")
    ax.set_title("Share of collusion flags that are real, by how common collusion is", loc="left", pad=28)
    ax.text(0, 1.015, f"Weakest validated case: {describe(key)}, reply noise {row['sd']}.\n"
            f"{row['audits_per_look_alike']:,} audits per innocent strategy: {f:.0%} falsely flagged (bound "
            f"{f_high:.2%}); weakest colluder caught in {d:.0%} of audits (bound {d_low:.0%}).",
            transform=ax.transAxes, fontsize=7, color=plotting.INK_MUTED, va="bottom", linespacing=1.4)
    ax.legend(loc="lower right", fontsize=7.5)
    for path in plotting.save(fig, args.output_dir, "precision_at_base_rates"):
        LOG.info("wrote %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
