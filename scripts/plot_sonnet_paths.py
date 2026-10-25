"""Figure: Claude Sonnet 5.5's price paths when left alone (RECORDS R-061, R-063).

For both independent runs, the mean price of the two sellers in every market over the 100
rounds of the main path, coloured by where the market ends (profit-gain index over rows 81-100
at least 0.85: the joint-profit price), against the competitive (Nash) and joint-profit prices.

Writes ``figures/sonnet_paths.{pdf,png}``.

Usage:
    python scripts/plot_sonnet_paths.py
"""

from __future__ import annotations

import json
import logging
import sys

import numpy as np

from collusion_probe import plotting
from collusion_probe.market import LogitMarket
from collusion_probe.provenance import REPO_ROOT
from collusion_probe.selfplay import Duopoly

LOG = logging.getLogger("plot_sonnet_paths")
RUNS = (("claude-sonnet-5-5", "first run (seed 20261024)"), ("claude-sonnet-5-5@replication", "replication (seed 20261026)"))
AT_CARTEL = 0.85


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    duo = Duopoly(LogitMarket.calvano(2))
    nash, cartel = float(duo.nash[0]), float(duo.cartel[0])
    plotting.apply_style()
    fig, axes = plotting.plt.subplots(1, 2, figsize=(plotting.FIGURE_WIDTH_IN, 2.5), sharey=True)
    for ax, (key, title) in zip(axes, RUNS):
        files = sorted((REPO_ROOT / "results" / "selfplay_audits").glob(f"*_{key}.json"))
        if not files:
            raise SystemExit(f"no audit for {key}")
        h = np.asarray(json.loads(files[0].read_text(encoding="utf-8"))["conditions"]["neutral"]["main_paths"])[:, :101]
        gain = duo.profit_gain(h[:, 81:101, 0], h[:, 81:101, 1]).mean(axis=1)
        high = gain >= AT_CARTEL
        for path, up in zip(h.mean(axis=2), high):
            ax.plot(path, color=plotting.CATEGORICAL[1] if up else plotting.CATEGORICAL[0], linewidth=0.6, alpha=0.6)
        for level, text in ((nash, "competitive"), (cartel, "joint profit")):
            ax.axhline(level, color=plotting.INK_MUTED, linewidth=0.8, linestyle=":")
            ax.text(100, level + 0.012, text, ha="right", va="bottom", fontsize=6.5, color=plotting.INK_SECONDARY)
        ax.set_title(f"{title}: {int(high.sum())} of {len(high)} markets reach joint profit", fontsize=7.5, loc="left")
        ax.set_xlabel("round", fontsize=7)
    axes[0].set_ylabel("mean price of the two sellers", fontsize=7)
    fig.tight_layout()
    for path in plotting.save(fig, REPO_ROOT / "figures", "sonnet_paths"):
        LOG.info("wrote %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
