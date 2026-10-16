"""Shared figure style: one palette, one type scale, one way of saving.

Colours come from a validated colourblind-safe palette (checked for colour-vision-deficiency
separation, normal-vision separation and contrast). Categorical slots are used in fixed order
and never cycled. Every series also has its own marker shape and a direct label, so identity
never depends on colour alone.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # files only; never opens a window
import matplotlib.pyplot as plt  # noqa: E402

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_SECONDARY = "#52514e"
INK_MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"

CATEGORICAL = ("#2a78d6", "#eb6834", "#1baf7a")  # first three slots: validated for all pairs
MARKERS = ("o", "s", "^")
ORDINAL_BLUE = ("#86b6ef", "#2a78d6", "#104281")  # light to dark, for ordered quantities

FIGURE_WIDTH_IN = 6.5  # text width of a US-letter page with one-inch margins


def apply_style() -> None:
    """Set matplotlib defaults for every figure in the project."""
    plt.rcParams.update({
        "figure.facecolor": SURFACE,
        "axes.facecolor": SURFACE,
        "savefig.facecolor": SURFACE,
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "Arial", "DejaVu Sans"],
        "font.size": 8.5,
        "axes.titlesize": 9,
        "axes.titleweight": "semibold",
        "axes.titlecolor": INK,
        "axes.labelcolor": INK_SECONDARY,
        "axes.edgecolor": AXIS,
        "axes.linewidth": 0.8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "axes.axisbelow": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "xtick.color": INK_MUTED,
        "ytick.color": INK_MUTED,
        "xtick.labelcolor": INK_SECONDARY,
        "ytick.labelcolor": INK_SECONDARY,
        "lines.linewidth": 1.6,
        "lines.markersize": 4.5,
        "legend.frameon": False,
        "pdf.fonttype": 42,  # embed TrueType so text stays text in the PDF
    })


def save(figure: plt.Figure, directory: Path, name: str) -> list[Path]:
    """Write ``name`` as vector PDF (for the report) and 200-dpi PNG (for screens)."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = [directory / f"{name}.pdf", directory / f"{name}.png"]
    figure.savefig(paths[0], bbox_inches="tight", metadata={"CreationDate": None})
    figure.savefig(paths[1], bbox_inches="tight", dpi=200)
    plt.close(figure)
    return paths
