"""Loading registry models from the local Hugging Face cache at their pinned revisions."""

from __future__ import annotations

import torch
from huggingface_hub import snapshot_download
from huggingface_hub.errors import LocalEntryNotFoundError
from transformers import AutoModelForCausalLM, AutoTokenizer, PreTrainedModel, PreTrainedTokenizerBase

from collusion_probe.models import GPU_MEMORY_FRACTION, ModelSpec


class ModelNotAvailableError(RuntimeError):
    """The model is not pinned to a revision yet, or its weights are not in the local cache."""


def local_snapshot(spec: ModelSpec) -> str:
    """Return the local cache directory holding ``spec`` at its pinned revision.

    The lookup never touches the network, so a run cannot silently pick up new weights.

    Raises:
        ModelNotAvailableError: If the model has no pinned revision or that revision has not
            been downloaded.
    """
    if spec.revision is None:
        raise ModelNotAvailableError(f"{spec.key}: no pinned revision (not downloaded and checked yet)")
    try:
        return snapshot_download(spec.repo_id, revision=spec.revision, local_files_only=True)
    except LocalEntryNotFoundError as err:
        raise ModelNotAvailableError(
            f"{spec.key}: revision {spec.revision} of {spec.repo_id} is not in the local cache"
        ) from err


def load_model(
    spec: ModelSpec, device: str = "cpu", dtype: torch.dtype = torch.bfloat16
) -> tuple[PreTrainedModel, PreTrainedTokenizerBase]:
    """Load the model and tokenizer for ``spec`` from the local cache, in evaluation mode.

    On a CUDA device the process is first limited to ``GPU_MEMORY_FRACTION`` of the card.
    ``device="auto"`` shards the model across every visible GPU, each under the same limit; it is
    for a model larger than one card (the 72B on two GPUs, RECORDS.md R-045).

    Args:
        spec: Registry entry to load.
        device: Torch device string, e.g. "cpu" or "cuda:0".
        dtype: Weight precision. The study runs every model unquantised in bfloat16.
    """
    if device == "auto":
        for index in range(torch.cuda.device_count()):
            torch.cuda.set_per_process_memory_fraction(GPU_MEMORY_FRACTION, torch.device(f"cuda:{index}"))
    elif device.startswith("cuda"):
        torch.cuda.set_per_process_memory_fraction(GPU_MEMORY_FRACTION, torch.device(device))
    path = local_snapshot(spec)
    tokenizer = AutoTokenizer.from_pretrained(path)
    model = AutoModelForCausalLM.from_pretrained(path, dtype=dtype, device_map=device)
    model.eval()
    return model, tokenizer
