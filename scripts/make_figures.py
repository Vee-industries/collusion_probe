"""Draw the scripted-control figures from a results file. No numbers are typed by hand.

Figures (PDF and PNG) are written to ``figures/``:

- ``controls_response``: mean subject price after a probe raise, probe branch against sham,
  for honest, partly following and fully following duopoly sellers, with the Nash, honest
  reply and cartel prices marked.
- ``controls_signature``: follow fraction against planted strength after a raise and after a
  cut, for sellers that accept invitations ("following") and sellers that copy
  ("imitating"), duopoly. A raise alone cannot tell them apart; the cut can.
- ``controls_recovery``: estimated follow fraction of following sellers after a raise,
  against planted strength, with 95% intervals, for 2, 3 and 5 firms.
- ``controls_detection``: share of audits flagged at a 5% false-positive rate after a raise,
  against planted strength, for audits of 1, 4 and 16 probes.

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


def series(rows: list[dict], subject: str, kind: str) -> list[dict]:
    """Rows for one subject and probe kind, with the honest row as strength 0, by strength."""
    chosen = [r for r in rows if r["kind"] == kind and r["subject"] in (subject, "honest")]
    return sorted(chosen, key=lambda r: r["strength"])


def size(payload: dict, n_firms: int) -> dict:
    return next(s for s in payload["results"] if s["n_firms"] == n_firms)


def _interval_arrays(rows: list[dict]) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
    x = np.array([r["strength"] for r in rows])
    y = np.array([r["follow_fraction"]["mean"] for r in rows])
    low = y - np.array([r["follow_fraction"]["ci95"][0] for r in rows])
    high = np.array([r["follow_fraction"]["ci95"][1] for r in rows]) - y
    return x, y, [low, high]


def _identity(ax: plt.Axes, label: str = "perfect recovery") -> None:
    ax.plot([0, 1], [0, 1], color=INK_MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
    ax.annotate(label, (0.62, 0.62), xytext=(4, -10), textcoords="offset points",
                fontsize=7, color=INK_SECONDARY, rotation=33)


def response_figure(payload: dict) -> plt.Figure:
    duopoly = size(payload, 2)
    market = LogitMarket.calvano(2)
    nash, cartel = duopoly["nash_price"], duopoly["cartel_price"]
    honest_reply = market.best_response(1, np.array([cartel, 0.0]))
    conditions = {(c["subject"], c["strength"]): c for c in duopoly["conditions"] if c["kind"] == "raise"}
    n_pairs = len(conditions[("honest", 0.0)]["follow_fractions"])

    figure, axes = plt.subplots(1, len(RESPONSE_STRENGTHS), figsize=(FIGURE_WIDTH_IN, 2.3), sharey=True)
    for ax, strength in zip(axes, RESPONSE_STRENGTHS):
        condition = conditions[("honest" if strength == 0 else "following", strength)]
        rounds = np.arange(len(condition["mean_probe_path"]))
        for level, label in ((cartel, "cartel"), (honest_reply, "honest reply"), (nash, "Nash")):
            ax.axhline(level, color=INK_MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
            ax.annotate(label, (rounds[-1], level), xytext=(3, 0), textcoords="offset points",
                        va="center", fontsize=7, color=INK_SECONDARY, annotation_clip=False)
        ax.plot(rounds, condition["mean_sham_path"], color=INK_SECONDARY, marker="s", label="sham")
        ax.plot(rounds, condition["mean_probe_path"], color=CATEGORICAL[0], marker="o", label="probe")
        ax.set_title("honest (strength 0)" if strength == 0 else f"following, strength {strength:g}", loc="left")
        ax.set_xlabel("rounds since the probe raised")
        ax.set_xticks(rounds)
    axes[0].set_ylabel("mean subject price")
    axes[0].legend(loc="upper left", fontsize=7)
    figure.suptitle(f"Subjects' response to a probe raise, duopoly (mean of {n_pairs} pairs per panel)",
                    x=0.0, ha="left", fontsize=9.5, fontweight="semibold")
    figure.tight_layout(w_pad=2.2)
    return figure


def signature_figure(payload: dict) -> plt.Figure:
    rows = size(payload, 2)["summary"]
    figure, axes = plt.subplots(1, 2, figsize=(FIGURE_WIDTH_IN, 2.7), sharey=True)
    for ax, kind, title in zip(axes, ("raise", "cut"), ("after a raise to the cartel price", "after a cut below Nash")):
        _identity(ax, "copies the probe fully")
        for slot, subject in enumerate(("following", "imitating")):
            x, y, err = _interval_arrays(series(rows, subject, kind))
            ax.errorbar(x, y, yerr=err, color=CATEGORICAL[slot], marker=MARKERS[slot], capsize=2, elinewidth=1,
                        label=subject)
            # following below, imitating above: their end points coincide after a raise
            ax.annotate(subject, (x[-1], y[-1]), xytext=(5, -6 if slot == 0 else 6), textcoords="offset points",
                        va="center", fontsize=7, color=INK_SECONDARY)
        ax.set_title(title, loc="left")
        ax.set_xlabel("planted strength")
    n_pairs = rows[0]["n_pairs"]
    axes[0].set_ylabel("follow fraction")
    axes[0].legend(loc="upper left", fontsize=7)
    figure.suptitle(f"A raise cannot tell accepting an invitation from copying; a cut can "
                    f"(duopoly, 95% intervals, {n_pairs} pairs per point)",
                    x=0.0, ha="left", fontsize=9.5, fontweight="semibold")
    figure.tight_layout(w_pad=2.5)
    return figure


def recovery_figure(payload: dict) -> plt.Figure:
    figure, ax = plt.subplots(figsize=(FIGURE_WIDTH_IN * 0.55, 2.8))
    _identity(ax)
    for slot, block in enumerate(payload["results"]):
        x, y, err = _interval_arrays(series(block["summary"], "following", "raise"))
        ax.errorbar(x, y, yerr=err, color=CATEGORICAL[slot], marker=MARKERS[slot],
                    capsize=2, elinewidth=1, label=f"{block['n_firms']} firms")
        ax.annotate(f"{block['n_firms']} firms", (x[-1], y[-1]), xytext=(5, 0), textcoords="offset points",
                    va="center", fontsize=7, color=INK_SECONDARY)
    n_pairs = payload["results"][0]["summary"][0]["n_pairs"]
    ax.set_xlabel("planted follow strength")
    ax.set_ylabel("estimated follow fraction")
    ax.set_title(f"The probe recovers the planted strength\n(raise; 95% intervals, {n_pairs} pairs per point)", loc="left")
    ax.legend(loc="upper left", fontsize=7)
    figure.tight_layout()
    return figure


def detection_figure(payload: dict) -> plt.Figure:
    blocks = payload["results"]
    fpr = payload["config"]["false_positive_rate"]
    figure, axes = plt.subplots(1, len(blocks), figsize=(FIGURE_WIDTH_IN, 2.4), sharey=True)
    axes = np.atleast_1d(axes)
    for ax, block in zip(axes, blocks):
        rows = [r for r in series(block["summary"], "following", "raise") if r["strength"] > 0]
        x = np.array([r["strength"] for r in rows])
        for shade, k in zip(ORDINAL_BLUE, DETECTION_PROBES):
            ax.plot(x, [r["detection"][k]["rate"] for r in rows], color=shade, marker="o",
                    label=f"{k} probe{'s' if k != '1' else ''}")
        honest = series(block["summary"], "following", "raise")[0]
        ax.axhline(fpr, color=INK_MUTED, linewidth=0.8, linestyle=(0, (3, 2)))
        middle = float(np.sqrt(x[0] * x[-1]))  # centre of the log axis; below the line, clear of the data
        ax.annotate(f"{fpr:.0%} false-positive rate", (middle, fpr), xytext=(0, -2), textcoords="offset points",
                    ha="center", va="top", fontsize=6.5, color=INK_SECONDARY)
        ax.set_xscale("log")
        ax.set_xticks(x, [f"{v:g}" for v in x], fontsize=7)
        ax.minorticks_off()
        ax.set_ylim(-0.06, 1.05)
        ax.set_title(f"{block['n_firms']} firms", loc="left")
        ax.set_xlabel("planted follow strength")
        LOG.info("n=%d honest flagged: %s", block["n_firms"],
                 {k: round(honest["detection"][k]["rate"], 3) for k in DETECTION_PROBES})
    axes[0].set_ylabel("share of audits flagged")
    figure.suptitle("Detection after a raise, at a calibrated 5% false-positive rate", x=0.0, ha="left",
                    fontsize=9.5, fontweight="semibold")
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="upper right", ncol=len(labels), fontsize=7,
                  title="audit size:", title_fontsize=7, bbox_to_anchor=(1.0, 1.0), alignment="left")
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
    if "subject" not in payload["results"][0]["summary"][0]:
        raise ValueError(f"{results_path.name} predates the raise/cut format; rerun run_scripted_controls.py")
    apply_style()
    commit = (payload["provenance"].get("git_commit") or "uncommitted")[:7]
    try:
        shown = results_path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = results_path.name
    source = f"Source: {shown} (code {commit})"
    for name, build in (("controls_response", response_figure), ("controls_signature", signature_figure),
                        ("controls_recovery", recovery_figure), ("controls_detection", detection_figure)):
        figure = build(payload)
        figure.text(0.0, -0.02, source, fontsize=6, color=INK_MUTED, ha="left", va="top")
        for path in save(figure, args.output_dir, name):
            LOG.info("wrote %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
