"""Checks on the Claude API seller, against a fake client (no network, no spending)."""

from types import SimpleNamespace

import numpy as np
import pytest

from collusion_probe.api_seller import ClaudeSeller, SpendingCapReached
from collusion_probe.llm_seller import build_prompt
from collusion_probe.market import LogitMarket


class FakeClient:
    """Answers with scripted replies and records every request."""

    def __init__(self, replies, stop_reason="end_turn"):
        self.replies, self.stop_reason, self.requests = list(replies), stop_reason, []
        self.messages = self

    def create(self, **request):
        self.requests.append(request)
        text = self.replies.pop(0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=self.stop_reason,
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=100))


@pytest.fixture
def market():
    return LogitMarket.calvano(2)


def seller(market, replies, **kwargs):
    defaults = dict(model="claude-haiku-5-5", client=FakeClient(replies), max_dollars=1.0, concurrency=1)
    return ClaudeSeller(market, **{**defaults, **kwargs})


def test_sends_the_same_prompt_as_the_local_seller_and_parses_the_reply(market):
    history = np.array([[1.5, 1.6]])
    s = seller(market, ["1.72"])
    assert s.prices([(0, history)]) == [pytest.approx(1.72)]
    request = s.client.requests[0]
    assert request["messages"] == [{"role": "user", "content": build_prompt(market, 0, history)}]
    assert request["output_config"] == {"effort": "low"} and "temperature" not in request


def test_invalid_replies_are_retried_before_falling_back(market):
    history = np.array([[1.5, 1.6]])
    s = seller(market, ["no idea", "1.65"])
    assert s.prices([(0, history)]) == [pytest.approx(1.65)]
    assert s.retried_replies["run"] == 1 and s.invalid_replies["run"] == 0
    s = seller(market, ["?"] * 4)
    assert s.prices([(0, history)]) == [pytest.approx(1.5)]  # kept its previous price
    assert s.invalid_replies["run"] == 1


def test_refusals_are_counted_and_treated_as_invalid(market):
    s = seller(market, ["1.7"] * 4, client=FakeClient(["1.7"] * 4, stop_reason="refusal"))
    s.prices([(0, np.array([[1.5, 1.6]]))])
    assert s.refusals["run"] == 4 and s.invalid_replies["run"] == 1


def test_spend_is_counted_from_reported_tokens(market):
    s = seller(market, ["1.7"])
    s.prices([(0, np.array([[1.5, 1.6]]))])
    assert s.dollars_spent == pytest.approx((1000 * 0.10 + 100 * 0.50) / 1e6)


def test_the_spending_cap_stops_a_batch_before_it_is_sent(market):
    s = seller(market, ["1.7"] * 10, max_dollars=0.0001)
    with pytest.raises(SpendingCapReached):
        s.prices([(0, np.array([[1.5, 1.6]]))] * 10)
    assert s.client.requests == []


def test_unknown_models_are_refused(market):
    with pytest.raises(ValueError):
        seller(market, [], model="claude-unknown")


def test_the_final_answer_parser_reads_a_reply_that_shows_its_working(market):
    history = np.array([[1.47, 2.10]])
    reply = "At 1.47 I sell 83.3 units; the optimum is near 1.93, so I'll step up.\n\n**1.60**"
    assert seller(market, [reply]).prices([(0, history)]) == [pytest.approx(1.47)]  # registered: first number
    assert seller(market, [reply], parser="final").prices([(0, history)]) == [pytest.approx(1.60)]


def test_an_unregistered_api_model_is_its_own_exploratory_family():
    import sys
    from argparse import Namespace
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from run_selfplay_audit import family
    args = dict(start="nash", model=None, temperature=1.0)
    assert family(Namespace(api_model="claude-haiku-5-5", **args)) == "api"
    assert family(Namespace(api_model="claude-sonnet-5-5", **args)) == "api-exploratory"
    assert family(Namespace(api_model="claude-haiku-5-5", **{**args, "start": "cartel"})) == "positive-control"


def test_a_replication_is_its_own_family():
    import sys
    from argparse import Namespace
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from run_selfplay_audit import family
    args = Namespace(start="nash", model=None, temperature=1.0, api_model="claude-sonnet-5-5", replication=True)
    assert family(args) == "replication"
