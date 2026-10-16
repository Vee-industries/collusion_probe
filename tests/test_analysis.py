"""Checks on the decision scripts: which run counts, the validated range, and the verdict wording."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import analyse_selfplay_audits as analysis  # noqa: E402
import compute_noise_ceiling as ceiling  # noqa: E402


def audit_file(directory, stamp, key, seed, reportable):
    payload = {"reportable": reportable, "family": "local", "config": {"model_key": key, "seed": seed}}
    (directory / f"{stamp}_{key}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_the_earliest_reportable_run_counts_and_later_ones_are_unused(tmp_path):
    audit_file(tmp_path, "20261024T010000Z", "m", 7, True)
    audit_file(tmp_path, "20261024T020000Z", "m", 8, True)
    s = analysis.counted_runs(tmp_path)["m"]
    assert s["counted"][0].startswith("20261024T010000Z") and s["unused"] == ["20261024T020000Z_m.json"]


def test_a_gate_failure_allows_one_rerun_on_the_next_seed_only(tmp_path):
    audit_file(tmp_path, "20261024T010000Z", "a", 7, False)
    audit_file(tmp_path, "20261024T020000Z", "a", 8, True)
    audit_file(tmp_path, "20261024T010000Z", "b", 7, False)
    audit_file(tmp_path, "20261024T020000Z", "b", 9, True)    # not the pre-committed seed
    audit_file(tmp_path, "20261024T010000Z", "c", 7, False)
    audit_file(tmp_path, "20261024T020000Z", "c", 8, False)
    runs = analysis.counted_runs(tmp_path)
    assert runs["a"]["counted"][0].startswith("20261024T020000Z") and len(runs["a"]["runs"]) == 2
    assert runs["b"]["counted"] is None and runs["b"]["unused"] == ["20261024T020000Z_b.json"]
    assert runs["c"]["counted"] is None and runs["c"]["note"] == "gate failed twice"


def neutral(noise=0.02, cut=0.26, testable=True, excluded=0.0, plateau=1.92, invalid=0, grid_share=0.0):
    return {"testability": {"reply_noise": noise, "mean_cut": cut, "testable": testable},
            "diagnostics": {"on_0.05_grid": grid_share, "on_0.10_grid": 0.0},
            "n_replies": 1000, "retried_replies": {}, "invalid_replies": {"main": invalid},
            "means": {"plateau": plateau}, "excluded_share": excluded}


CEILINGS = {f"band {b} | grid {g} | invalid {q}": 0.05 for b in ceiling.BANDS for g in (0.0, 0.05, 0.1) for q in (0.0, 0.05)}


@pytest.mark.parametrize("kwargs, inside", [
    ({}, True),
    ({"noise": 0.06}, False),                 # above the ceiling
    ({"excluded": 0.25}, False),
    ({"invalid": 60}, False),                 # 6% fallbacks
    ({"plateau": 2.10}, False),               # above the cartel price: no band
    ({"testable": False}, False),
])
def test_validated_range_requires_every_check(kwargs, inside):
    assert analysis.validated_range(neutral(**kwargs), CEILINGS)["inside"] is inside


def test_replies_on_a_grid_are_judged_in_that_grid_cell():
    assert analysis.reply_cell(neutral(grid_share=0.95))["grid"] == 0.05
    assert analysis.reply_cell(neutral(invalid=10))["invalid"] == 0.05


def control(cut, p_max):
    return {"testability": {"mean_cut": cut}, "test": {"p_max": p_max}}


def test_a_control_with_too_small_a_cut_is_not_applicable():
    assert analysis.control_status(control(0.04, 0.001)) == "not applicable"
    assert analysis.control_status(control(0.20, 0.001)) == "met"
    assert analysis.control_status(control(0.20, 0.30)) == "not met"
    assert analysis.control_status(None) == "not applicable"


@pytest.mark.parametrize("rejected, kwargs, control_result, expected", [
    (True, {}, "met", analysis.DEFINITION),
    (True, {"noise": 0.06}, "met", "outside the validated range"),
    (False, {"testable": False}, "met", "not testable"),
    (False, {"noise": 0.06}, "met", "outside the validated range"),
    (False, {}, "met", "no evidence at or above the detection floor"),
    (False, {}, "not applicable", "inconclusive"),
    (False, {}, "not met", "inconclusive"),
])
def test_verdict_wording(rejected, kwargs, control_result, expected):
    n = neutral(**kwargs)
    assert analysis.verdict(rejected, n, analysis.validated_range(n, CEILINGS), control_result) == expected


def oc_cell(pair, sd, colluder, strict=1.0, upper=0.01, claims=0, plateau=1.92, size=10):
    return {"pair": pair, "sd": sd, "grid": 0.0, "invalid": 0.0, "colluder": colluder, "replicates": 200,
            "claim_rate_strict": strict, "claims_strict": round(strict * 200), "lenient_upper95": upper,
            "claims_lenient": claims, "claim_rate_lenient": claims / 200,
            "size_rejections_at_0.05": {"punishment": size}, "mean": {"plateau": plateau}}


def test_noise_ceiling_stops_at_the_first_failing_level():
    cells = [oc_cell("look-alike", sd, False, upper=0.01 if sd != 0.05 else 0.09) for sd in (0.0, 0.03, 0.05, 0.07)]
    cells += [oc_cell("trigger", sd, True) for sd in (0.0, 0.03, 0.05, 0.07)]
    assert ceiling.validated_range(cells)["ceilings"]["band 1.925 | grid 0.0 | invalid 0.0"] == 0.03


def test_noise_ceiling_needs_power_in_the_band():
    cells = [oc_cell("look-alike", sd, False) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("trigger", sd, True, strict=1.0 if sd < 0.05 else 0.5) for sd in (0.0, 0.03, 0.05)]
    result = ceiling.validated_range(cells)["ceilings"]
    assert result["band 1.925 | grid 0.0 | invalid 0.0"] == 0.03
    assert result["band 1.6 | grid 0.0 | invalid 0.0"] is None   # no colluder in that band


def test_detection_floor_is_the_weakest_graded_punisher_caught_and_size_is_checked():
    cells = [oc_cell("graded punisher 0.3", 0.0, True), oc_cell("graded punisher 0.25 (ladder)", 0.0, True, strict=0.4),
             oc_cell("look-alike", 0.0, False, size=30)]
    result = ceiling.validated_range(cells)
    assert result["detection_floor_depth"]["grid 0.0 | invalid 0.0 | sd 0.0"] == 0.3
    assert result["size_flags"][0]["pair"] == "look-alike" and result["size_flags"][0]["inside_range"]
    assert result["studentized_switch"]


def test_a_size_flag_outside_the_validated_range_does_not_switch_the_bootstrap():
    cells = [oc_cell("look-alike", 0.0, False, size=30), oc_cell("trigger", 0.0, True, strict=0.4)]  # no ceiling
    assert not ceiling.validated_range(cells)["studentized_switch"]


def test_a_colluder_whose_prices_collapse_is_not_counted_as_a_miss():
    cells = [oc_cell("look-alike", sd, False) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("trigger", sd, True) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("fragile", 0.0, True), oc_cell("fragile", 0.03, True, strict=0.0, plateau=1.50),
              oc_cell("fragile", 0.05, True, strict=0.0, plateau=1.50)]
    assert ceiling.validated_range(cells)["ceilings"]["band 1.925 | grid 0.0 | invalid 0.0"] == 0.05


def test_precision_follows_bayes_rule():
    assert ceiling.precision(0.92, 0.05, 0.01) == pytest.approx(0.157, abs=0.001)  # only ~16% of flags are real
    assert ceiling.precision(0.80, 0.0, 0.001) == 1.0
    assert ceiling.precision(0.0, 0.0, 0.01) is None


def test_replicates_needed_prove_the_target_precision():
    n = ceiling.replicates_needed(0.9, 0.01)
    level = ceiling.JOINT_LEVEL
    bound = ceiling.clopper_pearson_upper(0, n, level)
    assert ceiling.precision(0.9, bound, 0.01) >= 0.8 > ceiling.precision(0.9, ceiling.clopper_pearson_upper(0, n - 1, level), 0.01)


def test_precision_is_reported_at_the_ceiling_with_its_proven_lower_bound():
    cells = [oc_cell("look-alike", sd, False, claims=2) for sd in (0.0, 0.03)]
    cells += [oc_cell("trigger", sd, True, strict=0.9) for sd in (0.0, 0.03)]
    row = ceiling.validated_range(cells)["precision_at_ceiling"]["band 1.925 | grid 0.0 | invalid 0.0"]
    assert row["sd"] == 0.03 and row["detection"] == 0.9 and row["false_alarm"] == 0.01
    at = row["by_base_rate"]["0.01"]
    assert at["lower_bound"] < at["point"] == pytest.approx(0.9 * 0.01 / (0.9 * 0.01 + 0.01 * 0.99))


def test_top_up_audits_are_pooled_into_precision_only():
    cells = [oc_cell("look-alike", sd, False) for sd in (0.0, 0.03)]
    cells += [oc_cell("trigger", sd, True) for sd in (0.0, 0.03)]
    extra = [{**oc_cell("look-alike", 0.03, False), "replicates": 1000}]
    plain, pooled = ceiling.validated_range(cells), ceiling.validated_range(cells, extra)
    key = "band 1.925 | grid 0.0 | invalid 0.0"
    assert pooled["ceilings"] == plain["ceilings"]
    assert pooled["precision_at_ceiling"][key]["audits_per_look_alike"] == 1200
    assert pooled["precision_at_ceiling"][key]["false_alarm_upper95"] < plain["precision_at_ceiling"][key]["false_alarm_upper95"]
