"""Reproduce every result and figure in the repository with one command.

Steps, in order (each stops the run if it fails):
1. the test suite;
2. the planted-bug check (``check_tests_catch_bugs.py``);
3. the scripted-control validation (``run_scripted_controls.py``), about 15 minutes on CPU;
4. with ``--with-models``, every model experiment (GPU), one model at a time;
5. the figures (``make_figures.py``), drawn from the newest results.

Every step runs from the committed code, so each new results file records the commit that
produced it. Seeds are fixed in each script's defaults, so on the same software the scripted
results reproduce exactly.

Usage:
    python scripts/reproduce.py
    python scripts/reproduce.py --with-models
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
import time

from collusion_probe.models import MODELS
from collusion_probe.provenance import REPO_ROOT, require_clean_tree

LOG = logging.getLogger("reproduce")


def run_step(name: str, command: list[str]) -> None:
    LOG.info("step: %s", name)
    started = time.perf_counter()
    subprocess.run(command, cwd=REPO_ROOT, check=True)
    LOG.info("done: %s (%.0f s)", name, time.perf_counter() - started)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--with-models", action="store_true", help="also run every model experiment (GPU)")
    args = parser.parse_args(argv)
    require_clean_tree()

    python = sys.executable
    steps = [
        ("test suite", [python, "-m", "pytest", "-q"]),
        ("planted-bug check", [python, "scripts/check_tests_catch_bugs.py"]),
        ("scripted controls", [python, "scripts/run_scripted_controls.py"]),
    ]
    if args.with_models:
        steps += [(f"model probes: {m.key}", [python, "scripts/run_model_probes.py", "--model", m.key]) for m in MODELS]
    # Last: redrawing figures rewrites tracked files, which would stop later steps on a dirty tree.
    steps.append(("figures", [python, "scripts/make_figures.py"]))
    try:
        for name, command in steps:
            run_step(name, command)
    except subprocess.CalledProcessError as err:
        LOG.error("FAILED at: %s (exit %d)", " ".join(err.cmd), err.returncode)
        return 1
    LOG.info("all steps passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
