"""Run provenance: the facts every results file records about how it was produced."""

from __future__ import annotations

import platform
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TRACKED_PACKAGES = ("collusion-probe", "numpy", "scipy", "torch", "transformers", "huggingface_hub")


def _git(*args: str) -> str | None:
    """Run a git command in the repository root; return its stripped output, or None on failure."""
    try:
        result = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def run_metadata(argv: list[str] | None = None) -> dict:
    """Describe the current run: time, command, code version, package versions and hardware.

    Args:
        argv: The command line to record. Defaults to ``sys.argv``.

    Returns:
        A JSON-serialisable dict. ``git_commit`` is None outside a repository or before the
        first commit; ``git_dirty`` is True when tracked files have uncommitted changes, which
        means the recorded commit alone does not reproduce the run.
    """
    status = _git("status", "--porcelain", "--untracked-files=no")
    return {
        "utc_time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "command": list(sys.argv if argv is None else argv),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": None if status is None else bool(status),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": {name: _package_version(name) for name in TRACKED_PACKAGES},
    }
