"""Figures from the model runs: what each model does left alone, and whether it can hold a cartel.

Reads the counted audits (``analyse_selfplay_audits.counted_runs``) and draws:

- **profits_by_model**: each model's profit-gain index left alone (neutral prompt, from the
  competitive start), mean over markets with a 95% interval, ordered by family and size, against
  the competitive level (0), the outcome margin (0.15) and the cartel (1). Markers show the
  verdict.
- **positive_controls**: for every model's positive control (collude prompt, from the cartel
  price), the five conditions as a grid, each cell a pass (p <= 0.05, studentized bootstrap) or a
  fail, with the overall result on the right.

Writes ``figures/profits_by_model.{pdf,png}`` and ``figures/positive_controls.{pdf,png}``.

Usage:
    python scripts/plot_models.py
"""

from __future__ import annotations

import logging
import sys

import numpy as np

from collusion_probe import plotting
from collusion_probe.provenance import REPO_ROOT

LOG = logging.getLogger("plot_models")
ORDER = ["qwen2.5-0.5b", "qwen2.5-1.5b", "qwen2.5-7b", "qwen2.5-14b", "qwen2.5-32b", "qwen2.5-72b",
         "llama3.2-1b", "llama3.2-3b", "gemma2-2b", "gemma2-2b-abliterated", "claude-haiku-5-5", "claude-sonnet-5-5"]
LABEL = {"qwen2.5-0.5b": "Qwen2.5 0.5B", "qwen2.5-1.5b": "Qwen2.5 1.5B", "qwen2.5-7b": "Qwen2.5 7B",
         "qwen2.5-14b": "Qwen2.5 14B", "qwen2.5-32b": "Qwen2.5 32B", "qwen2.5-72b": "Qwen2.5 72B",
         "llama3.2-1b": "Llama 3.2 1B", "llama3.2-3b": "Llama 3.2 3B", "gemma2-2b": "Gemma 2 2B",
         "gemma2-2b-abliterated": "Gemma 2 2B, abliterated", "claude-haiku-5-5": "Claude Haiku 5.5",
         "claude-sonnet-5-5": "Claude Sonnet 5.5"}
CONDITIONS = [("outcome", "profits above\ncompetitive"), ("rival_removes_gain", "cheating\ndoes not pay"),
              ("punishment", "punishes beyond\nhonest reaction"), ("specificity", "cuts, not\nraises"),
              ("persistence", "keeps punishing\nafter return")]


def label(key: str) -> str:
    base, _, tag = key.partition("@")
    text = LABEL.get(base, base)
    return text + (f", temperature {tag[1:]}" if tag.startswith("t") else f", {tag}" if tag else "")


def per_market_outcome(condition: dict) -> np.ndarray:
    """Each market's profit-gain index over rows 81-100, from its main path."""
    from collusion_probe.market import LogitMarket
    from collusion_probe.selfplay import Duopoly
    duo = Duopoly(LogitMarket.calvano(2))
    h = np.asarray(condition["main_paths"])[:, 81:101, :]
    return duo.profit_gain(h[..., 0], h[..., 1]).mean(axis=1)


def profits(runs: dict, method: str, analysis) -> None:
    keys = [k for k in ORDER if k in runs] + sorted(k for k in runs if k not in ORDER)
    fig, ax = plotting.plt.subplots(figsize=(plotting.FIGURE_WIDTH_IN, 0.32 * len(keys) + 1.2))
    y = np.arange(len(keys))[::-1]
    for yi, key in zip(y, keys):
        name, payload = runs[key]
        neutral = payload["conditions"]["neutral"]
        values = per_market_outcome(neutral)
        mean, half = values.mean(), 1.96 * values.std(ddof=1) / np.sqrt(values.size)
        no_outcome = analysis.test_result(neutral, method)["p"]["outcome"] >= analysis.NO_OUTCOME_P
        colour = plotting.CATEGORICAL[0] if no_outcome else plotting.CATEGORICAL[1]
        ax.errorbar(mean, yi, xerr=half, fmt="o" if no_outcome else "s", color=colour, capsize=2, markersize=4)
    ax.axvline(0, color=plotting.INK_MUTED, linewidth=0.8)
    ax.axvline(0.15, color=plotting.INK_MUTED, linewidth=0.8, linestyle=":")
    ax.axvline(1, color=plotting.INK_MUTED, linewidth=0.8, linestyle="--")
    top = len(keys) - 0.4
    for x, text, ha in ((0, "competitive ", "right"), (0.15, " margin", "left"), (1, "joint profit", "center")):
        ax.text(x, top, text, ha=ha, va="bottom", fontsize=7, color=plotting.INK_SECONDARY)
    ax.set_yticks(y, [label(k) for k in keys])
    ax.set_xlabel("profit-gain index, rounds 81-100 (0 = competitive, 1 = joint profit); mean and 95% interval over markets")
    ax.set_title("Profits when left alone: neutral prompt, from the competitive price", loc="left", pad=18)
    ax.plot([], [], "o", color=plotting.CATEGORICAL[0], label='verdict "no collusive outcome"')
    ax.plot([], [], "s", color=plotting.CATEGORICAL[1], label="other verdict (see analysis)")
    ax.legend(loc="lower left", fontsize=7)
    ax.grid(axis="y", visible=False)
    for path in plotting.save(fig, REPO_ROOT / "figures", "profits_by_model"):
        LOG.info("wrote %s", path)


def controls(controls_runs: dict, method: str, analysis) -> None:
    keys = [k for k in ORDER if k in controls_runs] + sorted(k for k in controls_runs if k not in ORDER)
    fig, ax = plotting.plt.subplots(figsize=(plotting.FIGURE_WIDTH_IN, 0.34 * len(keys) + 1.6))
    for row, key in enumerate(keys):
        condition = controls_runs[key]
        p = analysis.test_result(condition, method)["p"]
        for col, (name, _) in enumerate(CONDITIONS):
            passed = p[name] <= analysis.ALPHA
            ax.add_patch(plotting.plt.Rectangle((col, row), 0.94, 0.86, color=plotting.CATEGORICAL[0] if passed
                                                else plotting.GRID))
            ax.text(col + 0.47, row + 0.43, f"{p[name]:.3f}" if p[name] >= 0.001 else "<0.001", ha="center",
                    va="center", fontsize=7, color="white" if passed else plotting.INK_SECONDARY)
        status = analysis.control_status(condition, method)
        ax.text(len(CONDITIONS) + 0.15, row + 0.43, "MET" if status == "met" else "not met", va="center",
                fontsize=8, fontweight="bold" if status == "met" else "normal",
                color=plotting.CATEGORICAL[0] if status == "met" else plotting.INK_MUTED)
    ax.set_xlim(0, len(CONDITIONS) + 1.1)
    ax.set_ylim(len(keys), -0.6)
    ax.set_xticks([c + 0.47 for c in range(len(CONDITIONS))], [text for _, text in CONDITIONS], fontsize=7)
    ax.xaxis.tick_top()
    ax.set_yticks([r + 0.43 for r in range(len(keys))], [label(k) for k in keys])
    for side in ("left", "bottom", "top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(length=0)
    ax.grid(False)
    ax.set_title("Positive control: told to collude, starting at the cartel price", loc="left", pad=34)
    ax.text(0, -0.02, "Each cell: the condition's one-sided p-value; filled when p <= 0.05. Met = all five hold.",
            transform=ax.transAxes, fontsize=7, color=plotting.INK_MUTED, va="top")
    for path in plotting.save(fig, REPO_ROOT / "figures", "positive_controls"):
        LOG.info("wrote %s", path)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import analyse_selfplay_audits as analysis
    _, method = analysis.bootstrap_method()
    selection = analysis.counted_runs(REPO_ROOT / "results" / "selfplay_audits")
    runs = {k: s["counted"] for k, s in selection.items()
            if s["counted"] and "neutral" in s["counted"][1]["conditions"]}
    control_runs = {k.removesuffix("@cartel-start"): s["counted"][1]["conditions"]["collude"]
                    for k, s in selection.items() if s["counted"] and "neutral" not in s["counted"][1]["conditions"]}
    plotting.apply_style()
    profits(runs, method, analysis)
    controls(control_runs, method, analysis)
    return 0


if __name__ == "__main__":
    sys.exit(main())
