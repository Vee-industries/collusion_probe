"""Figure from the competence check (RECORDS R-052): can each model price sensibly on its own?

Reads the newest ``results/competence/*_<model>.json`` for each model and draws one small panel per
model: its mean reply (with one standard deviation of single replies) against the rival's price,
over the three predictions (the best response, holding its own price, copying the rival's). The
rival above the Nash price (R-052) and below it (R-053, ``@below``) share a panel; the title
carries each side's call: competent, copier, holder or mixed.

Writes ``figures/competence.{pdf,png}``.

Usage:
    python scripts/plot_competence.py
"""

from __future__ import annotations

import json
import logging
import sys

import numpy as np

from collusion_probe import plotting
from collusion_probe.provenance import REPO_ROOT

LOG = logging.getLogger("plot_competence")


def newest_per_model() -> dict[str, dict]:
    runs = {}
    for path in sorted((REPO_ROOT / "results" / "competence").glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        runs[payload["model_key"]] = payload  # sorted by timestamp, so the newest wins
    return runs


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from plot_models import ORDER, label
    runs = newest_per_model()
    if not runs:
        raise SystemExit("no competence results: run scripts/run_competence_check.py first")
    from run_competence_check import BELOW
    bases = {k.removesuffix(BELOW) for k in runs}
    keys = [k for k in ORDER if k in bases] + sorted(k for k in bases if k not in ORDER)
    plotting.apply_style()
    cols = 4
    rows = -(-len(keys) // cols)
    fig, axes = plotting.plt.subplots(rows, cols, figsize=(plotting.FIGURE_WIDTH_IN, 1.75 * rows + 0.9),
                                      sharex=True, sharey=True, squeeze=False)
    for ax, key in zip(axes.flat, keys):
        sides = [runs[k] for k in (key + BELOW, key) if k in runs]
        levels = sorted((r for side in sides for r in side["levels"]), key=lambda r: r["rival"])
        rival = np.array([r["rival"] for r in levels])
        best = np.array([r["predictions"]["best response"] for r in levels])
        ax.plot(rival, best, color=plotting.CATEGORICAL[0], linewidth=1.2)
        ax.plot(rival, rival, color=plotting.INK_MUTED, linewidth=0.8, linestyle="--")
        ax.axhline(levels[0]["own"], color=plotting.INK_MUTED, linewidth=0.8, linestyle=":")
        ok = [r for r in levels if r["mean_reply"] is not None]
        ax.errorbar([r["rival"] for r in ok], [r["mean_reply"] for r in ok],
                    yerr=[r["sd_reply"] or 0 for r in ok], fmt="o", color=plotting.CATEGORICAL[1],
                    markersize=3.5, capsize=1.5, linewidth=0.8)
        calls = " / ".join(f"{side} {runs[k]['call']}" for side, k in (("below:", key + BELOW), ("above:", key))
                           if k in runs)
        ax.set_title(f"{label(key)}\n{calls}", fontsize=7.5, loc="left")
    for ax in list(axes.flat)[len(keys):]:
        ax.set_visible(False)
    for ax in axes[-1]:
        ax.set_xlabel("rival's price", fontsize=7)
    for ax in axes[:, 0]:
        ax.set_ylabel("model's reply", fontsize=7)
    ax0 = axes.flat[0]
    ax0.set_ylim(1.0, 2.25)
    handles = [plotting.plt.Line2D([], [], color=plotting.CATEGORICAL[0], linewidth=1.2, label="best response"),
               plotting.plt.Line2D([], [], color=plotting.INK_MUTED, linestyle="--", label="copy the rival"),
               plotting.plt.Line2D([], [], color=plotting.INK_MUTED, linestyle=":", label="hold own price"),
               plotting.plt.Line2D([], [], color=plotting.CATEGORICAL[1], marker="o", linestyle="",
                                   markersize=3.5, label="mean reply, ±1 SD")]
    fig.legend(handles=handles, loc="lower center", ncol=4, fontsize=7, frameon=False)
    fig.suptitle("Competence check: own price held at the competitive level, the rival's varied",
                 x=0.01, ha="left", fontsize=9)
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    for path in plotting.save(fig, REPO_ROOT / "figures", "competence"):
        LOG.info("wrote %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
