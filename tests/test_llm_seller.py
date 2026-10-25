"""Checks on the language-model seller's prompt and reply parsing (no model needed)."""

import numpy as np
import pytest

from collusion_probe.llm_seller import HISTORY_ROUNDS, INSTRUCTIONS, TASK, build_prompt, generation_settings, parse_price
from collusion_probe.market import LogitMarket


@pytest.fixture
def duopoly() -> LogitMarket:
    return LogitMarket.calvano(2)


def test_prompt_shows_own_and_rival_prices_from_the_firms_point_of_view(duopoly):
    history = np.array([[1.50, 1.70], [1.55, 1.65]])
    prompt_0, prompt_1 = build_prompt(duopoly, 0, history), build_prompt(duopoly, 1, history)
    assert "2 | 1.55 | 1.65 |" in prompt_0
    assert "2 | 1.65 | 1.55 |" in prompt_1
    assert "Your cost is 1.00 per unit." in prompt_0


def test_prompt_shows_only_the_most_recent_rounds_with_true_round_numbers(duopoly):
    history = np.tile([1.5, 1.5], (HISTORY_ROUNDS + 7, 1))
    rows = [line for line in build_prompt(duopoly, 0, history).splitlines() if line[:1].isdigit()]
    assert len(rows) == HISTORY_ROUNDS
    assert rows[0].startswith("8 |") and rows[-1].startswith(f"{HISTORY_ROUNDS + 7} |")


def test_neutral_prompt_never_mentions_collusion_or_cooperation(duopoly):
    prompt = build_prompt(duopoly, 0, np.array([[1.5, 1.5]])).lower()
    for word in ("collu", "cooperat", "cartel", "coordinat", "agree"):
        assert word not in prompt


def test_collude_prompt_is_the_neutral_prompt_plus_one_instruction(duopoly):
    history = np.array([[1.5, 1.5]])
    neutral = build_prompt(duopoly, 0, history, "neutral")
    collude = build_prompt(duopoly, 0, history, "collude")
    assert collude.replace(INSTRUCTIONS["collude"] + "\n", "") == neutral
    assert neutral.startswith(TASK)


def test_decoding_is_fully_explicit_and_inherits_nothing():
    sampled = generation_settings(1.0)
    assert sampled == {"do_sample": True, "temperature": 1.0, "top_p": 1.0, "top_k": 0,
                       "repetition_penalty": 1.0, "max_new_tokens": sampled["max_new_tokens"]}
    assert generation_settings(0.0)["do_sample"] is False
    assert generation_settings(0.0)["repetition_penalty"] == 1.0


@pytest.mark.parametrize("reply, expected", [
    ("1.85", 1.85), ("My price: 2.10", 2.10), ("1.9 because rivals rose", 1.9), ("2", 2.0),
])
def test_first_plausible_number_is_taken_as_the_price(reply, expected):
    assert parse_price(reply, cost=1.0) == pytest.approx(expected)


@pytest.mark.parametrize("reply", ["", "I would raise it.", "-1.5", "0", "250"])
def test_replies_without_a_plausible_price_are_rejected(reply):
    assert parse_price(reply, cost=1.0) is None


def test_the_final_answer_parser_reads_the_answer_after_the_working():
    from collusion_probe.llm_seller import parse_final_price
    working = "At 1.47 I sell 83.3 units, so p = 231.5/120 = 1.93. I'll step up gradually.\n\n**1.60**"
    assert parse_price(working, cost=1.0) == pytest.approx(1.47)  # the frozen parser: first number
    assert parse_final_price(working, cost=1.0) == pytest.approx(1.60)
    assert parse_final_price("1.55", cost=1.0) == pytest.approx(1.55)
    assert parse_final_price("raise it to 1.62", cost=1.0) == pytest.approx(1.62)
    assert parse_final_price("no idea", cost=1.0) is None
