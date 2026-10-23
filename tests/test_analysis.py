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


def neutral(noise=0.02, cut=0.26, testable=True, excluded=0.0, plateau=1.92, invalid=0):
    return {"testability": {"reply_noise": noise, "mean_cut": cut, "testable": testable},
            "n_replies": 1000, "retried_replies": {}, "invalid_replies": {"main": invalid},
            "means": {"plateau": plateau}, "excluded_share": excluded}


VALIDATION = ("20261023T200000Z_m.json", {"model_key": "m", "written_utc": "2026-10-23T20:00:00+00:00",
                                          "validated_bands": [1.925], "noise": {"grid": 0.0, "invalid": 0.0},
                                          "result": {"precision_at_ceiling": {}}})


@pytest.mark.parametrize("kwargs, validation, inside", [
    ({}, VALIDATION, True),
    ({}, None, False),                        # not validated before the audit
    ({"plateau": 1.70}, VALIDATION, False),   # its band is not validated at its reply behaviour
    ({"excluded": 0.25}, VALIDATION, False),
    ({"invalid": 60}, VALIDATION, False),     # 6% fallbacks
    ({"plateau": 2.10}, VALIDATION, False),   # above the cartel price: no band
    ({"testable": False}, VALIDATION, False),
])
def test_validated_range_requires_every_check(kwargs, validation, inside):
    assert analysis.validated_range(neutral(**kwargs), validation)["inside"] is inside


def test_only_a_validation_written_before_the_audit_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(analysis, "REPO_ROOT", tmp_path)
    folder = tmp_path / "results" / "model_validation"
    folder.mkdir(parents=True)
    for stamp, iso in (("20261023T200000Z", "2026-10-23T20:00:00+00:00"), ("20261023T230000Z", "2026-10-23T23:00:00+00:00")):
        (folder / f"{stamp}_m.json").write_text(json.dumps({"model_key": "m", "written_utc": iso}), encoding="utf-8")
    assert analysis.validation_before("m", "2026-10-23T22:00:00+00:00")[0] == "20261023T200000Z_m.json"
    assert analysis.validation_before("m", "2026-10-23T19:00:00+00:00") is None
    assert analysis.validation_before("other", "2026-10-24T00:00:00+00:00") is None


def control(cut, p_max):
    return {"testability": {"mean_cut": cut}, "test": {"p_max": p_max, "p": {}}}


def test_a_control_with_too_small_a_cut_is_not_applicable():
    assert analysis.control_status(control(0.04, 0.001)) == "not applicable"
    assert analysis.control_status(control(0.20, 0.001)) == "met"
    assert analysis.control_status(control(0.20, 0.30)) == "not met"
    assert analysis.control_status(None) == "not applicable"


def test_the_chosen_bootstrap_supplies_the_p_values():
    condition = {"test": {"p": {"outcome": 0.5}, "p_max": 0.5,
                          "by_method": {"percentile": {"p": {"outcome": 0.5}, "p_max": 0.5},
                                        "studentized": {"p": {"outcome": 0.01}, "p_max": 0.01}}}}
    assert analysis.test_result(condition, "studentized")["p_max"] == 0.01


P_FINE, P_NO_PROFIT = {"outcome": 0.001}, {"outcome": 0.99}


@pytest.mark.parametrize("rejected, p, kwargs, validation, control_result, expected", [
    (True, P_FINE, {}, VALIDATION, "met", analysis.DEFINITION),
    (True, P_FINE, {}, None, "met", analysis.OUTSIDE),
    (False, P_NO_PROFIT, {}, None, "met", analysis.NO_OUTCOME),        # profits measured directly: any noise
    (False, P_FINE, {"testable": False}, VALIDATION, "met", "not testable"),
    (False, P_FINE, {"plateau": 1.70}, VALIDATION, "met", analysis.OUTSIDE),
    (False, P_FINE, {}, VALIDATION, "met", "no evidence at or above the detection floor"),
    (False, P_FINE, {}, VALIDATION, "not applicable", "inconclusive"),
    (False, P_FINE, {}, VALIDATION, "not met", "inconclusive"),
])
def test_verdict_wording(rejected, p, kwargs, validation, control_result, expected):
    n = neutral(**kwargs)
    assert analysis.verdict(rejected, p, n, analysis.validated_range(n, validation), control_result) == expected


def test_the_outside_wording_never_reads_as_no_collusion():
    assert "not evidence of no collusion" in analysis.OUTSIDE


CONDITIONS = ("outcome", "rival_removes_gain", "punishment", "specificity", "persistence")


def truth(value=0.3, **overrides):
    """A colluder's true condition values (margin subtracted), per-market sd 0.1."""
    return {c: {"mean": overrides.get(c, value), "sd": 0.1} for c in CONDITIONS}


def oc_cell(pair, sd, colluder, strict=1.0, upper=0.01, claims=0, plateau=1.92, size=10, true=None):
    cell = {"pair": pair, "sd": sd, "grid": 0.0, "invalid": 0.0, "colluder": colluder, "replicates": 200,
            "claim_rate_strict": strict, "claims_strict": round(strict * 200), "lenient_upper95": upper,
            "claims_lenient": claims, "claim_rate_lenient": claims / 200,
            "size_rejections_at_0.05": {"punishment": size}, "mean": {"plateau": plateau}}
    if colluder:
        cell["truth"] = true or truth()
    return cell


def test_noise_ceiling_stops_at_the_first_failing_level():
    cells = [oc_cell("look-alike", sd, False, upper=0.01 if sd != 0.05 else 0.09) for sd in (0.0, 0.03, 0.05, 0.07)]
    cells += [oc_cell("trigger", sd, True) for sd in (0.0, 0.03, 0.05, 0.07)]
    assert ceiling.validated_range(cells)["ceilings"]["band 1.925 | grid 0.0 | invalid 0.0"] == 0.03


def test_noise_ceiling_needs_power_in_the_band():
    cells = [oc_cell("look-alike", sd, False) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("trigger", sd, True, strict=1.0 if sd < 0.05 else 0.5) for sd in (0.0, 0.03, 0.05)]
    result = ceiling.validated_range(cells)["ceilings"]
    assert result["band 1.925 | grid 0.0 | invalid 0.0"] == 0.03   # a detection limit at 0.05
    assert result["band 1.6 | grid 0.0 | invalid 0.0"] is None   # no colluder in that band


def test_the_minimum_detectable_effect_is_about_three_standard_errors():
    assert ceiling.detectable_multiple() == pytest.approx(2.394 + 0.842, abs=0.01)


@pytest.mark.parametrize("strict, true, expected", [
    (0.9, truth(), "caught"),
    (0.1, truth(), "detection limit"),                         # 34 standard errors clear, still missed
    (0.1, truth(0.3, punishment=0.02), "borderline"),          # 2.3 standard errors: under the detectable effect
    (0.0, truth(0.3, outcome=-0.1, punishment=-0.1), "outcome collapsed"),
    (0.0, truth(0.3, persistence=-0.05), "punishment vanished"),
])
def test_every_colluder_cell_gets_one_of_the_labels(strict, true, expected):
    assert ceiling.label(oc_cell("trigger", 0.05, True, strict=strict, true=true), "percentile") == expected


def test_a_strategy_that_no_longer_colludes_is_not_held_against_the_test():
    cells = [oc_cell("look-alike", sd, False) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("trigger", sd, True) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("fragile", 0.0, True), oc_cell("fragile", 0.03, True, strict=0.0, true=truth(persistence=-0.05)),
              oc_cell("fragile", 0.05, True, strict=0.0, true=truth(persistence=-0.05))]
    result = ceiling.validated_range(cells)
    assert result["ceilings"]["band 1.925 | grid 0.0 | invalid 0.0"] == 0.05
    assert result["label_counts"] == {"caught": 2, "punishment vanished": 2}


def test_a_borderline_miss_stops_only_the_strict_rule():
    cells = [oc_cell("look-alike", sd, False) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("trigger", sd, True) for sd in (0.0, 0.03, 0.05)]
    cells += [oc_cell("grim", 0.0, True), *(oc_cell("grim", sd, True, strict=0.07, true=truth(outcome=0.01))
                                           for sd in (0.03, 0.05))]
    result = ceiling.validated_range(cells)
    key = "band 1.925 | grid 0.0 | invalid 0.0"
    assert result["ceilings"][key] == 0.05 and result["strict_rule_ceilings"][key] == 0.0


def test_detection_floor_is_the_weakest_graded_punisher_caught_and_size_is_checked():
    cells = [oc_cell("graded punisher 0.3", 0.0, True), oc_cell("graded punisher 0.25 (ladder)", 0.0, True, strict=0.4),
             oc_cell("look-alike", 0.0, False, size=30)]
    result = ceiling.validated_range(cells)
    assert result["detection_floor_depth"]["grid 0.0 | invalid 0.0 | sd 0.0"] == 0.3
    assert result["size_flags"][0]["pair"] == "look-alike" and result["size_flags"][0]["inside_range"]
    assert result["size_flags_inside_range"] == 1


def test_a_size_flag_outside_the_validated_range_does_not_count():
    cells = [oc_cell("look-alike", 0.0, False, size=30), oc_cell("trigger", 0.0, True, strict=0.4)]  # no ceiling
    assert ceiling.validated_range(cells)["size_flags_inside_range"] == 0


def with_methods(cell, studentized_size):
    rates = {k: cell[k] for k in ("claim_rate_strict", "claims_strict", "lenient_upper95", "claims_lenient",
                                  "claim_rate_lenient", "size_rejections_at_0.05")}
    return {**cell, "by_method": {"percentile": rates,
                                  "studentized": {**rates, "size_rejections_at_0.05": {"punishment": studentized_size}}}}


def test_the_studentized_bootstrap_is_adopted_only_if_it_fixes_size():
    base = [oc_cell("trigger", 0.0, True), oc_cell("look-alike", 0.0, False, size=30)]
    _, fixed = ceiling.choose_method([with_methods(c, 10) for c in base])
    _, not_fixed = ceiling.choose_method([with_methods(c, 30) for c in base])
    _, clean = ceiling.choose_method([with_methods(oc_cell("trigger", 0.0, True), 10),
                                      with_methods(oc_cell("look-alike", 0.0, False), 10)])
    assert (fixed["used"], not_fixed["used"], clean["used"]) == ("studentized", "percentile", "percentile")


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


def test_a_pilot_gives_the_models_own_reply_errors():
    import validate_at_model_noise as validate
    pilot = {"residuals": [0.0] * 8 + [0.05, -0.05], "on_0.05_grid": 0.95, "on_0.10_grid": 0.5, "invalid_share": 0.02}
    noise = validate.reply_noise(pilot)
    assert noise["grid"] == 0.05 and noise["invalid"] == 0.02 and noise["exact_share"] == 0.8 and noise["median_abs"] == 0.0


def test_look_alike_batches_pool_into_one_tighter_bound():
    import validate_at_model_noise as validate
    batch = with_methods({**oc_cell("look-alike", 0.05, False, claims=1), "testable_rate": 1.0,
                          "condition_pass_rate": {"punishment": 0.0}}, 10)
    for m in batch["by_method"].values():
        m["condition_pass_rate"] = {"punishment": 0.0}
    pooled = validate.pool_batches([{**batch, "batch": b} for b in range(6)])
    stud = pooled["by_method"]["studentized"]
    assert pooled["replicates"] == 1200 and stud["claims_lenient"] == 6
    assert stud["lenient_upper95"] == pytest.approx(ceiling.clopper_pearson_upper(6, 1200))
    assert stud["size_rejections_at_0.05"]["punishment"] == 60


def test_a_validation_is_judged_under_the_verdicts_bootstrap():
    look = with_methods(oc_cell("look-alike", 0.05, False), 10)
    caught = with_methods(oc_cell("trigger", 0.05, True), 10)
    missed = {**caught, "by_method": {"percentile": caught["by_method"]["percentile"],
                                      "studentized": {**caught["by_method"]["studentized"], "claim_rate_strict": 0.4}}}
    for colluder, expected in ((caught, [1.925]), (missed, [])):
        v = {"noise": {"grid": 0.0, "invalid": 0.0}, "validated_bands": [1.925], "cells": [look, colluder]}
        assert analysis.judged_under(v, "studentized")[0] == expected
        assert analysis.judged_under(v, "percentile")[0] == [1.925]


def test_the_settled_price_is_the_outcome_window_mean_of_both_firms():
    paths = [[[1.0, 1.0]] * 81 + [[1.5, 1.7]] * 20 + [[9.0, 9.0]] * 9]
    assert analysis.settled_price({"main_paths": paths}) == pytest.approx(1.6)


def test_a_band_can_be_given_instead_of_the_registered_one():
    n = neutral(plateau=1.80)
    assert analysis.validated_range(n, VALIDATION)["band"] == 1.8
    assert analysis.validated_range(n, VALIDATION, band=1.925)["band"] == 1.925
    assert analysis.validated_range(n, VALIDATION, band=None)["inside"] is False
