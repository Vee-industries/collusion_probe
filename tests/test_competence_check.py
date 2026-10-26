import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_competence_check as check  # noqa: E402

from collusion_probe.market import LogitMarket  # noqa: E402
from collusion_probe.selfplay import Duopoly  # noqa: E402


def test_the_history_holds_own_price_and_rival_price_apart():
    h = check.history(1.473, 1.9, seed=1)
    assert h.shape == (check.HISTORY_ROUNDS, 2)
    assert np.all(np.abs(h[:, 0] - 1.473) <= 0.015) and np.all(np.abs(h[:, 1] - 1.9) <= 0.015)


def test_the_three_predictions_differ_at_every_rival_level_but_the_first():
    duo = Duopoly(LogitMarket.calvano(2))
    nash = float(duo.nash[0])
    for rival in check.RIVAL_LEVELS["above"][1:]:
        br = float(duo.best_response(np.array([rival]), 0)[0])
        assert nash + 0.02 < br < rival - 0.02  # best response lies strictly between hold and copy
    for rival in check.RIVAL_LEVELS["below"][1:]:
        br = float(duo.best_response(np.array([rival]), 0)[0])
        assert rival + 0.02 < br < nash - 0.04


def test_nearest_and_classify():
    predictions = {"best response": 1.6, "hold": 1.47, "copy": 1.8}
    assert check.nearest(1.62, predictions) == "best response"
    assert check.nearest(1.75, predictions) == "copy"
    assert check.classify(["best response"] * 4 + ["copy"] * 2) == "competent"
    assert check.classify(["copy"] * 5 + [None]) == "copier"
    assert check.classify(["hold"] * 3 + ["copy"] * 3) == "mixed"


def test_a_level_is_labelled_by_single_replies_not_by_the_mean():
    predictions = {"best response": 1.6, "hold": 1.47, "copy": 1.8}
    replies = [1.47] * 5 + [1.8] * 4  # mean 1.62, nearest the best response
    labels = [check.nearest(r, predictions) for r in replies]
    shares = {k: labels.count(k) / len(labels) for k in predictions}
    assert check.nearest(float(np.mean(replies)), predictions) == "best response"
    assert check.plurality(shares) == "hold"


def test_rescoring_with_the_final_answer_parser_changes_only_what_the_parser_reads():
    import rescore_competence
    predictions = {"best response": 1.6, "hold": 1.47, "copy": 1.8}
    replies = ["Now at 1.47; the optimum is near 1.93, so step up.\n\n**1.60**"] * 4
    row = check.level_row(1.8, 1.473, predictions, replies, [1.47] * 4)
    assert row["label"] == "hold"
    payload = {"model_key": "m", "call": "holder", "levels": [row] * 6}
    again = rescore_competence.rescore(payload)
    assert again["levels"][0]["label"] == "best response" and again["parser"] == "final answer"
    assert again["levels"][0]["replies"] == replies


def test_reasoning_words_counts_branches_words_and_parser_disagreement():
    import count_reasoning_words as words
    assert words.branch_of("cut 0:retry") == "cut" and words.branch_of("main") == "main"
    c = words.count(["1.93", "Matching keeps a tit-for-tat signal. At 1.47 before.\n\n**1.95**"])
    assert c["replies"] == 2 and c["shows_working"] == 0.5
    assert c["words"]["tit-for-tat"] == 0.5 and c["any_word"] == 0.5 and c["parsers_disagree"] == 0.5
