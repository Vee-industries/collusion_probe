"""Checks on the provenance record written into every results file."""

import json

from collusion_probe.provenance import run_metadata


def test_run_metadata_is_complete_and_serialisable():
    meta = run_metadata(argv=["prog", "--flag"])
    assert meta["command"] == ["prog", "--flag"]
    for field in ("utc_time", "git_commit", "git_dirty", "python", "platform", "packages"):
        assert field in meta
    assert meta["packages"]["torch"] is not None
    json.dumps(meta)
