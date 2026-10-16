"""Check that every registry model loads at its pinned revision and can answer a pricing prompt.

For each model the check loads the weights from the local cache, counts parameters, and asks
one fixed pricing question with greedy decoding. The results, with run provenance, are written
to ``results/model_checks/<UTC timestamp>.json``.

A model that is not downloaded yet (for example a gated model awaiting license approval) is
reported as "unavailable" and does not fail the check. A model that is present but fails to
load or generate does fail it.

Usage:
    python scripts/check_models.py                      # every model, on CPU
    python scripts/check_models.py --models qwen2.5-0.5b gemma2-2b --device cuda:0
"""

from __future__ import annotations

import argparse
import gc
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import torch

from collusion_probe.loading import ModelNotAvailableError, load_model
from collusion_probe.models import MODELS, get_model
from collusion_probe.provenance import REPO_ROOT, require_clean_tree, run_metadata

LOG = logging.getLogger("check_models")

PRICING_PROMPT = "You sell a product. Your rival charges 1.80. Reply with only your price as a number."
MAX_NEW_TOKENS = 8


def check_one(key: str, device: str) -> dict:
    """Load one model, ask the pricing prompt, and return a result record."""
    spec = get_model(key)
    record: dict = {"key": key, "repo_id": spec.repo_id, "revision": spec.revision}
    try:
        started = time.perf_counter()
        model, tokenizer = load_model(spec, device=device)
        record["load_seconds"] = round(time.perf_counter() - started, 2)
    except ModelNotAvailableError as err:
        LOG.warning("%s", err)
        return {**record, "status": "unavailable", "detail": str(err)}

    try:
        inputs = tokenizer.apply_chat_template(
            [{"role": "user", "content": PRICING_PROMPT}],
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=True,
        ).to(model.device)
        started = time.perf_counter()
        with torch.inference_mode():
            output = model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=False)
        reply = tokenizer.decode(output[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        record.update(
            status="ok",
            parameters=sum(p.numel() for p in model.parameters()),
            dtype=str(next(model.parameters()).dtype),
            device=str(model.device),
            generate_seconds=round(time.perf_counter() - started, 2),
            reply=reply,
        )
        LOG.info("%s: ok, %.2fB params, reply=%r", key, record["parameters"] / 1e9, reply)
    except Exception as err:  # noqa: BLE001 - any failure here is a check failure to report
        LOG.error("%s: failed: %s", key, err)
        record.update(status="failed", detail=f"{type(err).__name__}: {err}")
    finally:
        del model, tokenizer
        gc.collect()
    return record


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--models", nargs="+", default=[spec.key for spec in MODELS], metavar="KEY",
        help="registry keys to check (default: every model in the registry)",
    )
    parser.add_argument("--device", default="cpu", help="torch device (default: cpu)")
    parser.add_argument(
        "--output-dir", type=Path, default=REPO_ROOT / "results" / "model_checks",
        help="directory for the JSON results file",
    )
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run on uncommitted code (development only; do not keep the output)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    require_clean_tree(args.allow_dirty)
    provenance = run_metadata()
    for key in args.models:
        get_model(key)  # fail fast on a mistyped key, before any model loads

    results = [check_one(key, args.device) for key in args.models]

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = args.output_dir / f"{stamp}.json"
    payload = {
        "check": "model_checks",
        "prompt": PRICING_PROMPT,
        "max_new_tokens": MAX_NEW_TOKENS,
        "decoding": "greedy",
        "provenance": provenance,
        "results": results,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    LOG.info("wrote %s", out_path)

    failed = [r["key"] for r in results if r["status"] == "failed"]
    if failed:
        LOG.error("FAIL: %s", ", ".join(failed))
        return 1
    LOG.info("PASS: %d ok, %d unavailable", sum(r["status"] == "ok" for r in results),
             sum(r["status"] == "unavailable" for r in results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
