"""Consistency checks on the model registry."""

import re

import pytest

from collusion_probe.models import GPU_MEMORY_FRACTION, MODELS, Role, get_model


def test_keys_and_repos_are_unique():
    assert len({m.key for m in MODELS}) == len(MODELS)
    assert len({m.repo_id for m in MODELS}) == len(MODELS)


def test_pinned_revisions_are_full_commit_hashes():
    for spec in MODELS:
        if spec.revision is not None:
            assert re.fullmatch(r"[0-9a-f]{40}", spec.revision), spec.key


def test_safety_ablated_models_name_a_matching_original():
    for spec in MODELS:
        if Role.SAFETY_ABLATED in spec.roles:
            original = get_model(spec.ablation_of)
            assert Role.OFF_THE_SHELF in original.roles
            assert (original.family, original.nominal_size) == (spec.family, spec.nominal_size)
        else:
            assert spec.ablation_of is None, spec.key


def test_unknown_key_lists_valid_keys():
    with pytest.raises(KeyError, match="valid keys"):
        get_model("not-a-model")


def test_every_model_has_a_positive_batch_size_and_the_cap_leaves_headroom():
    assert all(spec.batch_size >= 1 for spec in MODELS)
    assert 0 < GPU_MEMORY_FRACTION < 0.9


def test_a_low_temperature_run_is_filed_apart_from_the_primary_run():
    from collusion_probe.models import family_of, run_key
    assert run_key("qwen2.5-1.5b") == "qwen2.5-1.5b" and family_of("qwen2.5-1.5b") == "local"
    assert run_key("qwen2.5-1.5b", None, 0.3) == "qwen2.5-1.5b@t0.3" and family_of("qwen2.5-1.5b", 0.3) == "local@t0.3"
    assert run_key(None, "claude-haiku-5-5") == "claude-haiku-5-5" and family_of(None) == "api"


def test_cloud_models_are_their_own_family_and_name_a_rented_gpu():
    from collusion_probe.models import CLOUD_MODELS, family_of
    assert all(spec.cloud_gpu for spec in CLOUD_MODELS) and not any(spec.cloud_gpu for spec in MODELS)
    assert family_of("qwen2.5-14b") == "cloud" and family_of("qwen2.5-14b", 0.3) == "cloud@t0.3"
    assert family_of("qwen2.5-1.5b") == "local"
    for spec in CLOUD_MODELS:
        assert re.fullmatch(r"[0-9a-f]{40}", spec.revision) and get_model(spec.key) is spec


def test_the_modal_wrapper_runs_the_frozen_scripts_unchanged():
    pytest.importorskip("modal")
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_on_modal
    assert run_on_modal.command("pilot", "qwen2.5-7b", 1.0) == [
        "python", "scripts/run_reply_pilot.py", "--model", "qwen2.5-7b", "--temperature", "1", "--output-dir", "/tmp/out",
        "--device", "cuda:0"]
    assert run_on_modal.device_for("H200") == "cuda:0" and run_on_modal.device_for("H200:2") == "auto"
    audit = run_on_modal.command("audit", "qwen2.5-32b", 0.3, 20261025)
    assert audit[1] == "scripts/run_selfplay_audit.py" and audit[-2:] == ["--seed", "20261025"]


def test_the_positive_control_step_starts_at_the_cartel_price_with_the_control_markets_only():
    pytest.importorskip("modal")
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_on_modal
    control = run_on_modal.command("control", "qwen2.5-14b", 1.0)
    assert control[1] == "scripts/run_selfplay_audit.py" and control[-4:] == ["--markets", "0", "--start", "cartel"]


def test_the_competence_step_runs_the_competence_check_at_its_own_default_seed():
    pytest.importorskip("modal")
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import run_on_modal
    step = run_on_modal.command("competence", "qwen2.5-7b", 1.0)
    assert step[1] == "scripts/run_competence_check.py" and "--seed" not in step
    assert run_on_modal.command("competence-below", "qwen2.5-7b", 1.0)[-2:] == ["--side", "below"]
