"""Run a cloud model's reply pilot or self-play audit on a rented GPU (Modal).

The models in ``models.CLOUD_MODELS`` are too large for the local card. This script runs the
same frozen scripts for them (``run_reply_pilot.py``, ``run_selfplay_audit.py``,
``run_competence_check.py``), unchanged, in
a Modal container, on the GPU the registry names (``cloud_gpu``). The model's validation at its
own reply behaviour (``validate_at_model_noise.py``) needs no GPU and runs locally between the
pilot and the audit, exactly as for the local models.

- The container gets the whole repository as committed, its git history included, so each
  results file records the commit, and the clean-tree check runs as it does locally. The
  local tree must be clean before anything is sent.
- The image pins the local versions of PyTorch, Transformers, NumPy and SciPy.
- Weights are downloaded once, at the pinned revision, by a CPU-only container into a
  persistent volume (``--step download``), so a GPU is never billed while it waits.
- Each call has a time limit (``--hours``, default 4), which bounds what it can cost.
- The results file the script wrote is copied back into the local ``results/`` folder.

Usage (Modal signed in; see README):
    python -m modal run scripts/run_on_modal.py --model qwen2.5-7b --step download
    python -m modal run scripts/run_on_modal.py --model qwen2.5-7b --step pilot
    python scripts/validate_at_model_noise.py --model qwen2.5-7b          # locally, CPU
    python -m modal run scripts/run_on_modal.py --model qwen2.5-7b --step audit
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import modal

REPO = Path(__file__).resolve().parents[1]
REMOTE = "/repo"
OUTPUT = "/tmp/out"
STEPS = {  # step -> (script, results folder it writes to)
    "pilot": ("scripts/run_reply_pilot.py", "reply_pilots"),
    "audit": ("scripts/run_selfplay_audit.py", "selfplay_audits"),
    "control": ("scripts/run_selfplay_audit.py", "selfplay_audits"),  # the positive control from the cartel price
    "competence": ("scripts/run_competence_check.py", "competence"),  # exploratory, R-052
    "competence-below": ("scripts/run_competence_check.py", "competence"),  # its below side, R-053
}

image = (
    modal.Image.debian_slim(python_version="3.10")
    .apt_install("git")
    .pip_install("torch==2.5.1", index_url="https://download.pytorch.org/whl/cu121")
    .pip_install("transformers==5.2.0", "numpy==1.26.4", "scipy==1.15.3", "huggingface_hub==1.4.1",
                 "psutil==7.2.2", "matplotlib==3.10.8", "accelerate==1.12.0", "safetensors==0.7.0",
                 "tokenizers==0.22.2")
    .run_commands("git config --global --add safe.directory '*'")
    .env({"HF_HOME": "/cache/hf", "PYTHONPATH": f"{REMOTE}/src"})
    .add_local_dir(REPO, REMOTE, ignore=[".venv", "**/__pycache__", ".pytest_cache"])
)
weights = modal.Volume.from_name("collusion-probe-weights", create_if_missing=True)
app = modal.App("collusion-probe", image=image)


AUDIT_SEED = 20261024  # run_selfplay_audit.py's default; a gate rerun uses the next seed (R-037)


def device_for(gpu: str) -> str:
    """One GPU: cuda:0. Several (e.g. "H200:2"): auto, which shards the model across them."""
    return "auto" if ":" in gpu else "cuda:0"


def command(step: str, key: str, temperature: float, seed: int = AUDIT_SEED, device: str = "cuda:0") -> list[str]:
    """The frozen script and its arguments for one step; everything else is the script's default."""
    script, _ = STEPS[step]
    args = ["python", script, "--model", key, "--temperature", f"{temperature:g}", "--output-dir", OUTPUT,
            "--device", device]
    if step == "control":
        return args + ["--seed", str(seed), "--markets", "0", "--start", "cartel"]
    if step == "competence-below":
        return args + ["--side", "below"]
    return args + (["--seed", str(seed)] if step == "audit" else [])


@app.function(volumes={"/cache": weights}, timeout=2 * 3600, cpu=4)
def download(key: str) -> str:
    """Download the model at its pinned revision into the volume (CPU only)."""
    result = subprocess.run(["python", "scripts/download_models.py", "--models", key], cwd=REMOTE,
                            capture_output=True, text=True)
    weights.commit()
    return result.stdout[-2000:] + result.stderr[-4000:]


@app.function(volumes={"/cache": weights}, timeout=4 * 3600)
def run(step: str, key: str, temperature: float, seed: int, device: str = "cuda:0") -> dict:
    """Run one frozen script on the GPU; return its log tail and the results file(s) it wrote."""
    import glob
    import os

    os.makedirs(OUTPUT, exist_ok=True)
    # installed (without dependencies) only so that its version is recorded in each results file
    subprocess.run(["pip", "install", "--quiet", "--no-deps", "-e", REMOTE], check=True)
    result = subprocess.run(command(step, key, temperature, seed, device), cwd=REMOTE, capture_output=True, text=True)
    files = {Path(f).name: Path(f).read_text(encoding="utf-8") for f in glob.glob(f"{OUTPUT}/*.json")}
    return {"returncode": result.returncode, "log": (result.stdout + result.stderr)[-6000:], "files": files}


def tree_is_clean() -> bool:
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                            capture_output=True, text=True, check=True).stdout
    return not status.strip()


@app.local_entrypoint()
def main(model: str, step: str, temperature: float = 1.0, seed: int = AUDIT_SEED, hours: float = 4.0) -> None:
    sys.path.insert(0, str(REPO / "src"))
    from collusion_probe.models import get_model

    spec = get_model(model)
    if not spec.cloud_gpu:
        raise SystemExit(f"{model} is a local model; run its scripts directly")
    if not tree_is_clean():
        raise SystemExit("uncommitted changes to tracked files; commit first")
    if step == "download":
        print(download.remote(model))
        return
    if step not in STEPS:
        raise SystemExit(f"step must be download or one of {', '.join(STEPS)}, not {step!r}")
    out = run.with_options(gpu=spec.cloud_gpu, timeout=int(hours * 3600)).remote(step, model, temperature, seed, device_for(spec.cloud_gpu))
    print(out["log"])
    folder = REPO / "results" / STEPS[step][1]
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in out["files"].items():
        (folder / name).write_text(text, encoding="utf-8")
        print(f"wrote {folder / name}")
    if out["returncode"] != 0:
        raise SystemExit(out["returncode"])
