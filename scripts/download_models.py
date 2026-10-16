"""Download registry models from Hugging Face into the local cache and report the resolved revision.

Only the files needed to run a model in ``transformers`` are fetched (config, tokenizer and
safetensors weights); publisher extras such as Meta's ``original/`` checkpoint are skipped.

For a model already pinned in the registry, that exact revision is downloaded. For an unpinned
model, the current ``main`` revision is downloaded and printed so it can be pinned in
``src/collusion_probe/models.py`` before the model is used in any experiment.

Gated models need the license accepted on the Hugging Face model page by the account this
machine is logged in as.

Usage:
    python scripts/download_models.py --models llama3.2-1b llama3.2-3b
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from huggingface_hub import snapshot_download

from collusion_probe.models import MODELS, get_model

LOG = logging.getLogger("download_models")

ALLOW_PATTERNS = ["*.json", "*.safetensors", "tokenizer*", "*.model", "*.txt"]
IGNORE_PATTERNS = ["original/*"]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--models", nargs="+", default=[spec.key for spec in MODELS], metavar="KEY",
        help="registry keys to download (default: every model in the registry)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)
    specs = [get_model(key) for key in args.models]
    for spec in specs:
        path = Path(snapshot_download(
            spec.repo_id, revision=spec.revision, allow_patterns=ALLOW_PATTERNS,
            ignore_patterns=IGNORE_PATTERNS,
        ))
        resolved = path.name
        if spec.revision is None:
            LOG.info("%s: downloaded main at %s; pin this revision in models.py", spec.key, resolved)
        else:
            LOG.info("%s: present at pinned revision %s", spec.key, resolved)
    return 0


if __name__ == "__main__":
    sys.exit(main())
