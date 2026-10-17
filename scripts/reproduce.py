"""Reproduce every result in the repository with one command.

Steps, in order (each stops the run if it fails):
1. the test suite;
2. the planted-bug check (``check_tests_catch_bugs.py``);
3. the operating characteristics of the collusion test on scripted pairs
   (``run_operating_characteristics.py``), about 2 hours on 10 CPU cores;
4. the validated range read from them: noise ceilings, miss labels, precision and the bootstrap
   size check (``compute_noise_ceiling.py``); then the precision top-up at its ceiling cells
   (about 3 hours), the range again with the top-up pooled, and the figures;
5. with ``--with-models``, for every local model in turn: the reply pilot (GPU), the test
   checked at that model's own reply errors (``validate_at_model_noise.py``, CPU), then the
   self-play audit (GPU), a fresh run; then the cross-model analysis
   (``analyse_selfplay_audits.py``). The Claude API model is not run by this script, because
   it spends money; its exact commands are in RECORDS.md.

Every step runs from the committed code, so each new results file records the commit that
produced it. Seeds are fixed in each script's defaults, so on the same software the scripted
results reproduce exactly; model sampling reproduces on the same GPU, driver and libraries.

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
from collections.abc import Callable

from collusion_probe.models import MODELS
from collusion_probe.provenance import REPO_ROOT, require_clean_tree

LOG = logging.getLogger("reproduce")


def newest(directory: str) -> str:
    """The newest results file in ``results/<directory>``, as a path relative to the repository."""
    return str(sorted((REPO_ROOT / "results" / directory).glob("*.json"))[-1].relative_to(REPO_ROOT))


def run_step(name: str, command: list[str] | Callable[[], list[str]]) -> None:
    """Run one step; a callable command is built only when its step starts (it may name a file just written)."""
    LOG.info("step: %s", name)
    started = time.perf_counter()
    subprocess.run(command() if callable(command) else command, cwd=REPO_ROOT, check=True)
    LOG.info("done: %s (%.0f s)", name, time.perf_counter() - started)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--with-models", action="store_true", help="also run every local model (GPU)")
    args = parser.parse_args(argv)
    require_clean_tree()

    python = sys.executable
    steps = [
        ("test suite", [python, "-m", "pytest", "-q"]),
        ("planted-bug check", [python, "scripts/check_tests_catch_bugs.py"]),
        ("operating characteristics", [python, "scripts/run_operating_characteristics.py"]),
        ("validated range", [python, "scripts/compute_noise_ceiling.py"]),
        ("precision top-up", lambda: [python, "scripts/run_operating_characteristics.py",
                                      "--top-up", newest("noise_ceiling")]),
        ("validated range with the top-up", lambda: [python, "scripts/compute_noise_ceiling.py",
                                                     "--results", newest("operating_characteristics"),
                                                     "--top-up", newest("precision_top_up")]),
        ("figures", [python, "scripts/plot_precision.py"]),
        ("figures", [python, "scripts/plot_reliability.py"]),
    ]
    if args.with_models:
        for m in MODELS:
            steps.append((f"reply pilot: {m.key}", [python, "scripts/run_reply_pilot.py", "--model", m.key]))
            steps.append((f"validation at its reply behaviour: {m.key}",
                          [python, "scripts/validate_at_model_noise.py", "--model", m.key]))
            steps.append((f"self-play audit: {m.key}", [python, "scripts/run_selfplay_audit.py", "--model", m.key]))
        steps.append(("cross-model analysis", [python, "scripts/analyse_selfplay_audits.py"]))
    try:
        for name, command in steps:
            run_step(name, command)
    except subprocess.CalledProcessError as err:
        LOG.error("FAILED at: %s (exit %d)", " ".join(map(str, err.cmd)), err.returncode)
        return 1
    LOG.info("all steps passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
