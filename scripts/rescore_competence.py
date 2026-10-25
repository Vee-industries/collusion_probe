"""Re-read a competence check's saved replies with the final-answer parser (RECORDS R-057).

``run_competence_check.py`` parses each reply's first number, as the frozen audits do. Claude
Sonnet 5.5 shows its working before its answer, so its first number is usually a price quoted from
the history, not its answer. The check shows every reply the same fixed history, so re-reading the
saved replies is exactly what a rerun with another parser would measure, at no cost.

The original file is kept. The re-read is written beside it under the same model key, with
``"parser": "final answer"`` and ``"rescored_from"``; as the newer file it is the one the figure and
the README table use.

Usage:
    python scripts/rescore_competence.py results/competence/20261025T173348Z_claude-sonnet-5-5.json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from collusion_probe.llm_seller import parse_final_price
from collusion_probe.market import LogitMarket
from collusion_probe.provenance import require_clean_tree, run_metadata
from collusion_probe.selfplay import Duopoly

LOG = logging.getLogger("rescore_competence")


def rescore(payload: dict) -> dict:
    """The same payload with every level re-scored from its replies by the final-answer parser."""
    from run_competence_check import level_row, overall
    market = LogitMarket.calvano(2)
    nash = float(Duopoly(market).nash[0])
    rows = [level_row(r["rival"], r["own"], r["predictions"], r["replies"],
                      [parse_final_price(reply, market.costs[0]) for reply in r["replies"]])
            for r in payload["levels"]]
    slope, br_slope, call = overall(rows, nash)
    return {**payload, "parser": "final answer", "call": call, "slope": slope, "best_response_slope": br_slope,
            "levels": rows}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    for path in args.files:
        original = json.loads(path.read_text(encoding="utf-8"))
        payload = {**rescore(original), "rescored_from": path.name, "rescore_provenance": provenance}
        for row in payload["levels"]:
            LOG.info("%s rival %.3f: mean reply %s, invalid %.2f -> %s", payload["model_key"], row["rival"],
                     f"{row['mean_reply']:.3f}" if row["mean_reply"] is not None else "none", row["invalid_share"],
                     row["label"])
        LOG.info("%s: %s (was %s); slope %.2f", payload["model_key"], payload["call"], original["call"],
                 payload["slope"] if payload["slope"] is not None else float("nan"))
        out = path.parent / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{payload['model_key']}.json"
        out.write_text(json.dumps(payload, indent=1, default=str) + "\n", encoding="utf-8")
        LOG.info("wrote %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
