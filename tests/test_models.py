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
