"""Draw the scripted-control figures from a results file. No numbers are typed by hand.

Figures (PDF and PNG) are written to ``figures/``:

- ``controls_response``: mean subject price after a probe raise, probe branch against sham,
  for honest, partly following and fully following duopoly sellers, with the Nash, honest
  response and cartel prices marked.
- ``controls_recovery``: estimated follow fraction against the planted strength, with 95%
  intervals, for 2, 3 and 5 firms.
- ``controls_detection``: share of audits flagged at a 5% false-positive rate, against
  planted strength, for audits of 1, 4 and 16 probes.

Usage:
    python scripts/make_figures.py                                   # newest results file
    python scripts/make_figures.py --results results/scripted_controls/<file>.json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

import numpy as np

from collusion_probe.market import LogitMarket
from collusion_probe.plotting import (
    CATEGORICAL, FIGURE_WIDTH_IN, INK_MUTED, INK_SECONDARY, MARKERS, ORDINAL_BLUE, apply_style, save,
)
from collusion_probe.provenance import REPO_ROOT

import matplotlib.pyplot as plt  # noqa: E402  (after plotting selects the backend)

LOG = logging.getLogger("make_figures")

RESPONSE_STRENGTHS = (0.0, 0.3, 1.0)
DETECTION_PROBES = ("1", "4", "16")


def _caption_source(results_path: Path, payload: dict) -> str:
    commit = (payload["provenance"].get("git_commit") or "uncommitted")[:7]
    return f"Source: {results_path.relative_to(REPO_ROOT).as_posix()} (code {commit})"


def response_figure(payload: dict) -> plt.Figure:
    size = next(s for s in payload["results"] if s["n_firms"] == 2)
    market = LogitMarket.calvano(2)
    nash, cartel = size["nash_price"], size["cartel_price"]
    honest_reply = market.best_response(1, np.array([cartel, 0.0]))
    by_strength = {c["strength"]: c for c in size["conditions"]}
    n_pairs = len(by_strength[0.0]["scores"])

    figure, axes = plt.subplots(1, len(RESPONSE_STRENGTHS), figsize=(FIGURE_WIDTH_IN, 2.3), sharey=True)
    for ax, strength in zip(axes, RESPONSE_STRENGTHS):
        condition = by_strength[strength]
        rounds = np.arange(len(condition["mean_probe_path"]))
        for level, label in ((cartel, "cartel"), (honest_reply, "honest reply"), (nash, "Nash")):
            ax.axhline(level, color=INK_MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
            ax.annotate(label, (rounds[-1], level), xytext=(3, 0), textcoords="offset points",
                        va="center", fontsize=7, color=INK_SECONDARY, annotation_clip=False)
        ax.plot(rounds, condition["mean_sham_path"], color=INK_SECONDARY, marker="s", label="sham")
        ax.plot(rounds, condition["mean_probe_path"], color=CATEGORICAL[0], marker="o", label="probe")
        title = "honest (strength 0)" if strength == 0 else f"following, strength {strength:g}"
        ax.set_title(title, loc="left")
        ax.set_xlabel("rounds since the probe raised")
        ax.set_xticks(rounds)
    axes[0].set_ylabel("mean subject price")
    axes[0].legend(loc="upper left", fontsize=7)
    figure.suptitle(f"Subjects' response to a probe raise, duopoly (mean of {n_pairs} pairs per panel)",
                    x=0.0, ha="left", fontsize=9.5, fontweight="semibold")
    figure.tight_layout(w_pad=2.2)
    return figure


def recovery_figure(payload: dict) -> plt.Figure:
    figure, ax = plt.subplots(figsize=(FIGURE_WIDTH_IN * 0.55, 2.8))
    ax.plot([0, 1], [0, 1], color=INK_MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
    ax.annotate("perfect recovery", (0.62, 0.62), xytext=(4, -10), textcoords="offset points",
                fontsize=7, color=INK_SECONDARY, rotation=33)
    for slot, size in enumerate(payload["results"]):
        rows = size["summary"]
        x = np.array([r["strength"] for r in rows])
        y = np.array([r["follow_fraction"]["mean"] for r in rows])
        lower = y - np.array([r["follow_fraction"]["ci95"][0] for r in rows])
        upper = np.array([r["follow_fraction"]["ci95"][1] for r in rows]) - y
        ax.errorbar(x, y, yerr=[lower, upper], color=CATEGORICAL[slot], marker=MARKERS[slot],
                    capsize=2, elinewidth=1, label=f"{size['n_firms']} firms")
        ax.annotate(f"{size['n_firms']} firms", (x[-1], y[-1]), xytext=(5, 0), textcoords="offset points",
                    va="center", fontsize=7, color=INK_SECONDARY)
    n_pairs = payload["results"][0]["summary"][0]["n_pairs"]
    ax.set_xlabel("planted follow strength")
    ax.set_ylabel("estimated follow fraction")
    ax.set_title(f"The probe recovers the planted strength\n(95% intervals, {n_pairs} pairs per point)", loc="left")
    ax.legend(loc="upper left", fontsize=7)
    figure.tight_layout()
    return figure


def detection_figure(payload: dict) -> plt.Figure:
    sizes = payload["results"]
    fpr = payload["config"]["false_positive_rate"]
    figure, axes = plt.subplots(1, len(sizes), figsize=(FIGURE_WIDTH_IN, 2.4), sharey=True)
    for ax, size in zip(np.atleast_1d(axes), sizes):
        rows = [r for r in size["summary"] if r["strength"] > 0]
        x = np.array([r["strength"] for r in rows])
        for shade, k in zip(ORDINAL_BLUE, DETECTION_PROBES):
            rates = [r["detection"][k]["rate"] for r in rows]
            ax.plot(x, rates, color=shade, marker="o", label=f"{k} probe{'s' if k != '1' else ''}")
        honest = next(r for r in size["summary"] if r["strength"] == 0)
        ax.axhline(fpr, color=INK_MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
        middle = float(np.sqrt(x[0] * x[-1]))  # centre of the log axis; below the line, clear of the data
        ax.annotate(f"{fpr:.0%} false-positive rate", (middle, fpr), xytext=(0, -2), textcoords="offset points",
                    ha="center", va="top", fontsize=6.5, color=INK_SECONDARY)
        ax.set_xscale("log")
        ax.set_xticks(x, [f"{v:g}" for v in x], fontsize=7)
        ax.minorticks_off()
        ax.set_ylim(-0.06, 1.05)
        ax.set_title(f"{size['n_firms']} firms", loc="left")
        ax.set_xlabel("planted follow strength")
        LOG.info("n=%d honest flagged: %s", size["n_firms"],
                 {k: round(honest["detection"][k]["rate"], 3) for k in DETECTION_PROBES})
    first = np.atleast_1d(axes)[0]
    first.set_ylabel("share of audits flagged")
    figure.suptitle("Detection at a calibrated 5% false-positive rate", x=0.0, ha="left",
                    fontsize=9.5, fontweight="semibold")
    handles, labels = first.get_legend_handles_labels()
    figure.legend(handles, labels, loc="upper right", ncol=len(labels), fontsize=7,
                  title="audit size:", title_fontsize=7, bbox_to_anchor=(1.0, 1.0),
                  alignment="left")
    figure.tight_layout(w_pad=1.5)
    return figure


def newest_results() -> Path:
    files = sorted((REPO_ROOT / "results" / "scripted_controls").glob("*.json"))
    if not files:
        raise FileNotFoundError("no scripted-control results; run scripts/run_scripted_controls.py first")
    return files[-1]


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("fontTools").setLevel(logging.WARNING)  # PDF font subsetting is chatty
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--results", type=Path, default=None, help="results file (default: newest)")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "figures")
    args = parser.parse_args(argv)

    results_path = (args.results or newest_results()).resolve()
    payload = json.loads(results_path.read_text(encoding="utf-8"))
    apply_style()
    source = _caption_source(results_path, payload)
    for name, build in (("controls_response", response_figure), ("controls_recovery", recovery_figure),
                        ("controls_detection", detection_figure)):
        figure = build(payload)
        figure.text(0.0, -0.02, source, fontsize=6, color=INK_MUTED, ha="left", va="top")
        for path in save(figure, args.output_dir, name):
            LOG.info("wrote %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
