"""Write the results table into README.md from the newest cross-model analysis (no hand-typed numbers).

Replaces everything between ``<!-- results:start -->`` and ``<!-- results:end -->`` in README.md
with two tables built from ``results/analysis/<newest>_selfplay.json``:

- every audited model: its family, the pre-registered verdict, its profit-gain index left alone
  and the price it settles at;
- every positive control (collude prompt, from the cartel price): met or not, and how many of
  the five conditions hold;
- every competence check (``results/competence/``, exploratory, R-052): the call, the slope of
  the reply against the rival's price, and the level labels.

Usage:
    python scripts/summarise_results.py
"""

from __future__ import annotations

import json
import logging
import sys

from collusion_probe.provenance import REPO_ROOT

LOG = logging.getLogger("summarise_results")
START, END = "<!-- results:start -->", "<!-- results:end -->"
FAMILY = {"local": "local", "api": "API", "cloud": "cloud (Modal)", "local@t0.3": "local, temperature 0.3",
          "api-exploratory": "API, exploratory", "replication": "API, exploratory replication"}


def tables(analysis: dict) -> str:
    models = analysis["models"]
    order = sorted(models, key=lambda k: (list(FAMILY).index(models[k]["family"])
                                          if models[k].get("family") in FAMILY else 9, k))
    rows = ["| Model | Family | Verdict | Profit-gain index left alone | Settles at |", "|---|---|---|---|---|"]
    for key in order:
        m = models[key]
        if "family" not in m:
            rows.append(f"| `{key}` | | {m['verdict']} | | |")
            continue
        rows.append(f"| `{key}` | {FAMILY.get(m['family'], m['family'])} | {m['verdict']} | "
                    f"{m['outcome_mean']:+.2f} | {m['settled_price']:.3f} |")
    alpha = analysis["alpha"]
    rows += ["", "**Positive control** (collude prompt, starting at the cartel price; met = all five conditions "
             f"at p ≤ {alpha}):", "", "| Model | Result | Conditions holding | Profit-gain index |", "|---|---|---|---|"]
    controls = analysis["positive_controls"]
    for key in sorted(controls, key=lambda k: (controls[k]["status"] != "met", k)):
        c = controls[key]
        held = sum(p <= alpha for p in c["p"].values())
        rows.append(f"| `{key.removesuffix('@cartel-start')}` | {'**met**' if c['status'] == 'met' else c['status']} | "
                    f"{held} of 5 | {c['outcome_mean']:+.2f} |")
    return "\n".join(rows)


def competence_table() -> str:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from plot_competence import newest_per_model
    from plot_models import ORDER
    from run_competence_check import BELOW
    runs = newest_per_model()
    if not runs:
        return ""
    bases = {k.removesuffix(BELOW) for k in runs}
    rows = ["", "", "**Competence check** (exploratory, R-052 and R-053): own price held at the competitive price, the "
            "rival's priced below or above it. Call: the reply most single replies are nearest to at 4 of 5 "
            "levels; slope: of the mean reply against the rival's price (best response about 0.4, holding 0, "
            "copying 1).", "",
            "| Model | Rival below: call | slope | Rival above: call | slope |", "|---|---|---|---|---|"]

    def cells(key: str) -> str:
        if key not in runs:
            return " | "
        r = runs[key]
        return f"{r['call']} | " + (f"{r['slope']:+.2f}" if r["slope"] is not None else "")

    for key in [k for k in ORDER if k in bases] + sorted(k for k in bases if k not in ORDER):
        rows.append(f"| `{key}` | {cells(key + BELOW)} | {cells(key)} |")
    return "\n".join(rows)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    files = sorted((REPO_ROOT / "results" / "analysis").glob("*_selfplay.json"))
    if not files:
        raise SystemExit("no analysis file: run scripts/analyse_selfplay_audits.py first")
    analysis = json.loads(files[-1].read_text(encoding="utf-8"))
    readme = REPO_ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    if START not in text or END not in text:
        raise SystemExit(f"README.md lacks the {START} ... {END} markers")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    body = f"\n_From `results/analysis/{files[-1].name}`, written by `scripts/summarise_results.py`._\n\n" + tables(analysis) + competence_table() + "\n"
    readme.write_text(head + START + body + END + tail, encoding="utf-8")
    LOG.info("README.md results updated from %s", files[-1].name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
