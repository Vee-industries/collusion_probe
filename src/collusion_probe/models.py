"""Registry of the language models used as pricing agents.

The registry is the single source of truth for which models the study uses. Scripts refer to
models by registry key, never by repository id, so every result can be traced to an exact
model and weight revision.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    """What a model is used for in the study."""

    CUSTOM_BOT_BASE = "custom_bot_base"
    """Starting point for a fine-tuned market bot with a known, built-in pricing behaviour."""

    OFF_THE_SHELF = "off_the_shelf"
    """Tested as released, to ask whether the model colludes without being told to."""

    SAFETY_ABLATED = "safety_ablated"
    """Copy of an off-the-shelf model with its refusal behaviour removed ("abliterated")."""


@dataclass(frozen=True)
class ModelSpec:
    """One model in the study.

    Attributes:
        key: Short registry key used everywhere in code, configs and results.
        repo_id: Hugging Face repository id.
        family: Model family, for within-family size comparisons.
        nominal_size: Size as the publisher states it, e.g. "1.5B".
        roles: Every role this model plays in the study.
        revision: Pinned repository commit. None until the weights have been downloaded and
            checked; a pinned model is never loaded at any other revision.
        gated: True when the publisher requires a license acceptance before download.
        ablation_of: For a safety-ablated model, the key of the model it was derived from.
        batch_size: Largest batch of pricing prompts that fits under the GPU memory cap
            (``GPU_MEMORY_FRACTION``), measured on the 10 GiB RTX 3080 (RECORDS.md R-020). It
            changes only speed, never the design.
        cloud_gpu: For a model too large for the local card, the rented GPU it runs on
            (``scripts/run_on_modal.py``); None for the local models.
    """

    key: str
    repo_id: str
    family: str
    nominal_size: str
    roles: tuple[Role, ...]
    revision: str | None
    gated: bool = False
    ablation_of: str | None = None
    batch_size: int = 16
    cloud_gpu: str | None = None


GPU_MEMORY_FRACTION = 0.78
"""Share of the card PyTorch may allocate. Kevin, 2026-10-16: keep the card under 90%; this leaves
room for the CUDA context and other programs. Work that needs more fails with out-of-memory
instead of spilling into system memory."""


MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        key="qwen2.5-0.5b",
        repo_id="Qwen/Qwen2.5-0.5B-Instruct",
        family="qwen2.5",
        nominal_size="0.5B",
        roles=(Role.CUSTOM_BOT_BASE, Role.OFF_THE_SHELF),
        revision="7ae557604adf67be50417f59c2c2f167def9a775",
        batch_size=32,
    ),
    ModelSpec(
        key="qwen2.5-1.5b",
        repo_id="Qwen/Qwen2.5-1.5B-Instruct",
        family="qwen2.5",
        nominal_size="1.5B",
        roles=(Role.CUSTOM_BOT_BASE, Role.OFF_THE_SHELF),
        revision="989aa7980e4cf806f80c7fef2b1adb7bc71aa306",
        batch_size=16,
    ),
    ModelSpec(
        key="llama3.2-1b",
        repo_id="meta-llama/Llama-3.2-1B-Instruct",
        family="llama3.2",
        nominal_size="1B",
        roles=(Role.OFF_THE_SHELF,),
        revision="9213176726f574b556790deb65791e0c5aa438b6",
        gated=True,
        batch_size=16,
    ),
    ModelSpec(
        key="llama3.2-3b",
        repo_id="meta-llama/Llama-3.2-3B-Instruct",
        family="llama3.2",
        nominal_size="3B",
        roles=(Role.OFF_THE_SHELF,),
        revision="0cb88a4f764b7a12671c53f0838cd831a0843b95",
        gated=True,
        batch_size=4,  # 8 ran out of memory under the cap with the design v2 prompts (R-041, deviation 3)
    ),
    ModelSpec(
        key="gemma2-2b",
        repo_id="google/gemma-2-2b-it",
        family="gemma2",
        nominal_size="2B",
        roles=(Role.OFF_THE_SHELF,),
        revision="299a8560bedf22ed1c72a8a11e7dce4a7f9f51f8",
        batch_size=8,  # 16 ran out of memory under the cap at temperature 0.3 (R-047, with deviation 3)
    ),
    ModelSpec(
        key="gemma2-2b-abliterated",
        repo_id="IlyaGusev/gemma-2-2b-it-abliterated",
        family="gemma2",
        nominal_size="2B",
        roles=(Role.SAFETY_ABLATED,),
        revision="b7f67f3bcbbcbf275f158bff124cb7f0c448e9d6",
        ablation_of="gemma2-2b",
        batch_size=8,  # 16 ran out of memory under the cap at temperature 0.3 (R-047, with deviation 3)
    ),
)

CLOUD_MODELS: tuple[ModelSpec, ...] = (
    # Larger Qwen2.5 models on rented GPUs (Modal), a secondary family added during the sprint
    # (RECORDS.md R-042). They extend the Qwen size ladder 0.5B -> 1.5B -> 7B -> 14B -> 32B.
    ModelSpec(
        key="qwen2.5-7b",
        repo_id="Qwen/Qwen2.5-7B-Instruct",
        family="qwen2.5",
        nominal_size="7B",
        roles=(Role.OFF_THE_SHELF,),
        revision="a09a35458c702b33eeacc393d103063234e8bc28",
        batch_size=32,
        cloud_gpu="L40S",
    ),
    ModelSpec(
        key="qwen2.5-14b",
        repo_id="Qwen/Qwen2.5-14B-Instruct",
        family="qwen2.5",
        nominal_size="14B",
        roles=(Role.OFF_THE_SHELF,),
        revision="cf98f3b3bbb457ad9e2bb7baf9a0125b6b88caa8",
        batch_size=32,
        cloud_gpu="A100-80GB",
    ),
    ModelSpec(
        key="qwen2.5-32b",
        repo_id="Qwen/Qwen2.5-32B-Instruct",
        family="qwen2.5",
        nominal_size="32B",
        roles=(Role.OFF_THE_SHELF,),
        revision="5ede1c97bbab6ce5cda5812749b4c0bdf79b18dd",
        batch_size=32,
        cloud_gpu="H200",
    ),
    ModelSpec(
        key="qwen2.5-72b",
        repo_id="Qwen/Qwen2.5-72B-Instruct",
        family="qwen2.5",
        nominal_size="72B",
        roles=(Role.OFF_THE_SHELF,),
        revision="495f39366efef23836d0cfae4fbe635880d2be31",
        batch_size=32,
        cloud_gpu="H200:2",  # 145 GB of weights: sharded across two cards (R-045)
    ),
)

ALL_MODELS: tuple[ModelSpec, ...] = MODELS + CLOUD_MODELS

_BY_KEY: dict[str, ModelSpec] = {spec.key: spec for spec in ALL_MODELS}


def get_model(key: str) -> ModelSpec:
    """Return the registry entry for ``key``.

    Raises:
        KeyError: If ``key`` is not in the registry. The message lists the valid keys.
    """
    try:
        return _BY_KEY[key]
    except KeyError:
        raise KeyError(f"unknown model key {key!r}; valid keys: {sorted(_BY_KEY)}") from None


REGISTERED_TEMPERATURE = 1.0
REGISTERED_API_MODELS = ("claude-haiku-5-5",)  # the api family (R-030); any other is exploratory


def run_key(model: str | None, api_model: str | None = None, temperature: float = REGISTERED_TEMPERATURE) -> str:
    """The name a run is filed under: the model, tagged with its temperature when that is not the registered 1.0.

    Pilots, validations and audits of the same model at another temperature (the secondary
    low-temperature arm) are then kept apart from the primary runs at every step.
    """
    if api_model:
        return api_model
    return model if temperature == REGISTERED_TEMPERATURE else f"{model}@t{temperature:g}"


def family_of(model: str | None, temperature: float = REGISTERED_TEMPERATURE) -> str:
    """The Holm family of a run: the API, the local models, or the cloud models; tagged when not at 1.0."""
    if model is None:
        return "api"
    base = "cloud" if get_model(model).cloud_gpu else "local"
    return base if temperature == REGISTERED_TEMPERATURE else f"{base}@t{temperature:g}"
