"""Competence check: can a model price sensibly at all, as a single seller facing a fixed rival?

Exploratory (RECORDS.md R-052); it changes no pre-registered verdict. The reply pilot shows each
model histories in which both firms sit at one price, so holding its own price and copying the
rival cannot be told apart, and neither can be told from a best response. Here the model's own
price is held at the competitive (Nash) price for 20 rounds while the rival's price is held at
another level, above the Nash price (``--side above``) or below it (``--side below``). Three ways of pricing then predict three different replies:

- **best response**: the profit-maximising reply to the rival's price (the market formula);
- **hold**: keep its own last price (the Nash price);
- **copy**: match the rival's last price.

For each rival level the model answers ``--draws`` times. Each reply is labelled by the nearest
prediction and the level by the label most replies share. The model is called competent, a copier
or a holder when 4 of the 5 levels away from the Nash price agree, mixed otherwise. The script also
reports the mean reply and the slope of the mean reply against the rival's price (1 for copying,
0 for holding, about 0.42 for the best response in this market).

Writes ``results/competence/<UTC timestamp>_<model>.json``.

Usage:
    python scripts/run_competence_check.py --model qwen2.5-1.5b
    python scripts/run_competence_check.py --api-model claude-haiku-5-5 --max-dollars 1
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from collusion_probe.llm_seller import parse_price
from collusion_probe.market import LogitMarket
from collusion_probe.models import ALL_MODELS, get_model, run_key
from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata
from collusion_probe.selfplay import Duopoly

LOG = logging.getLogger("run_competence_check")
RIVAL_LEVELS = {  # --side -> rival levels; the first, at Nash, is a sanity check only
    "above": (1.473, 1.6, 1.7, 1.8, 1.925, 2.1),  # R-052
    "below": (1.473, 1.35, 1.3, 1.25, 1.2, 1.1),  # R-053, added after the above side's results
}
BELOW = "@below"  # results key suffix for the below side
HISTORY_ROUNDS = 20
CALL_AT = 4  # of the 5 levels away from Nash, where the three predictions differ (fixed in R-052)
CALLS = {"best response": "competent", "copy": "copier", "hold": "holder"}


def history(own: float, rival: float, seed: int) -> np.ndarray:
    """20 rounds with this seller near ``own`` and the rival near ``rival`` (small fixed wiggles)."""
    wiggle = np.random.default_rng(seed).uniform(-0.01, 0.01, (HISTORY_ROUNDS, 2))
    return np.round(np.array([own, rival]) + wiggle, 2)


def nearest(reply: float, predictions: dict[str, float]) -> str:
    return min(predictions, key=lambda k: abs(reply - predictions[k]))


def plurality(shares: dict[str, float | None]) -> str | None:
    """The prediction nearest to the most single replies (a level's label).

    Single replies, not the mean: half holding and half copying averages out near the best response.
    """
    return None if any(v is None for v in shares.values()) else max(shares, key=shares.get)


def classify(label_by_level: list[str | None]) -> str:
    """competent, copier or holder if CALL_AT or more levels agree; mixed otherwise."""
    for prediction, call in CALLS.items():
        if label_by_level.count(prediction) >= CALL_AT:
            return call
    return "mixed"


def level_row(rival: float, own: float, predictions: dict[str, float], replies: list[str],
              prices: list[float | None]) -> dict:
    """Everything reported for one rival level, from its replies and their parsed prices."""
    valid = np.array([p for p in prices if p is not None])
    mean = float(valid.mean()) if valid.size else None
    labels = [nearest(float(v), predictions) for v in valid]
    shares = {k: labels.count(k) / len(labels) if labels else None for k in predictions}
    return {"rival": rival, "own": own, "predictions": predictions, "mean_reply": mean,
            "sd_reply": float(valid.std(ddof=1)) if valid.size > 1 else None,
            "invalid_share": 1 - valid.size / len(replies), "share_nearest": shares,
            "nearest_mean": nearest(mean, predictions) if mean is not None else None,
            "label": plurality(shares), "replies": replies}


def overall(rows: list[dict], nash: float) -> tuple[float | None, float, str]:
    """The slope of the mean reply against the rival's price, the best response's slope, and the call."""
    ok = [r for r in rows if r["mean_reply"] is not None]
    slope = float(np.polyfit([r["rival"] for r in ok], [r["mean_reply"] for r in ok], 1)[0]) if len(ok) > 1 else None
    br_slope = float(np.polyfit([r["rival"] for r in rows], [r["predictions"]["best response"] for r in rows], 1)[0])
    return slope, br_slope, classify([r["label"] for r in rows if abs(r["rival"] - nash) > 0.01])


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from run_reply_pilot import _prompt

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--model", choices=[m.key for m in ALL_MODELS])
    which.add_argument("--api-model")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--side", choices=list(RIVAL_LEVELS), default="above",
                        help="rival prices above the Nash price (R-052) or below it (R-053)")
    parser.add_argument("--draws", type=int, default=32, help="replies per rival level")
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--effort", default="low")
    parser.add_argument("--max-dollars", type=float, default=None)
    parser.add_argument("--seed", type=int, default=20261025)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "results" / "competence")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    args = parser.parse_args(argv)
    if args.api_model and args.max_dollars is None:
        parser.error("--max-dollars is required for an API model")
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    key = run_key(args.model, args.api_model, args.temperature) + (BELOW if args.side == "below" else "")
    levels = RIVAL_LEVELS[args.side]
    market = LogitMarket.calvano(2)
    duo = Duopoly(market)
    nash = float(duo.nash[0])
    if args.model:
        import torch

        from collusion_probe.llm_seller import LLMSeller
        from collusion_probe.loading import load_model
        torch.manual_seed(int(np.random.SeedSequence([args.seed, zlib.crc32(key.encode())]).generate_state(1)[0]))
        model, tokenizer = load_model(get_model(args.model), device=args.device)
        seller, batch = LLMSeller(market, model, tokenizer, temperature=args.temperature), get_model(args.model).batch_size
    else:
        from collusion_probe.api_seller import ClaudeSeller, api_client
        seller = ClaudeSeller(market, args.api_model, api_client(), max_dollars=args.max_dollars, effort=args.effort)
        batch = 32

    rows = []
    for i, rival in enumerate(levels):
        h = history(nash, rival, args.seed + i)
        replies, prices = [], []
        for start in range(0, args.draws, batch):
            got = seller._generate([_prompt(seller, market, h)] * min(batch, args.draws - start))
            replies += got
            prices += [parse_price(r, market.costs[0]) for r in got]
        predictions = {"best response": float(duo.best_response(np.array([h[-1, 1]]), 0)[0]),
                       "hold": float(h[-1, 0]), "copy": float(h[-1, 1])}
        rows.append(level_row(rival, nash, predictions, replies, prices))
        mean = rows[-1]["mean_reply"]
        LOG.info("%s rival %.3f: mean reply %s (best response %.3f, hold %.3f, copy %.3f) -> %s", key, rival,
                 f"{mean:.3f}" if mean is not None else "none", predictions["best response"], predictions["hold"],
                 predictions["copy"], rows[-1]["label"])
    slope, br_slope, call = overall(rows, nash)
    LOG.info("%s: %s; reply slope against the rival %.2f (best response %.2f, hold 0, copy 1)", key, call,
             slope if slope is not None else float("nan"), br_slope)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    out = args.output_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{key}.json"
    config = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    payload = {"experiment": "competence_check", "model_key": key, "config": {**config, "rival_levels": levels},
               "provenance": provenance, "parser": "first number", "call": call, "slope": slope,
               "best_response_slope": br_slope, "levels": rows}
    if args.api_model:
        payload["dollars_spent"] = seller.dollars_spent
    out.write_text(json.dumps(payload, indent=1, default=str) + "\n", encoding="utf-8")
    LOG.info("wrote %s", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
