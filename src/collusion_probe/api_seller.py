"""A Claude model, called through the Anthropic API, as a pricing agent.

It gives the model exactly the prompt the local models get (``llm_seller.build_prompt``),
parses replies the same way, and retries invalid ones the same way, so the only differences
from a local run are the model and its decoding. Those differences are recorded, not hidden:

- these models do not accept sampling settings, so they run at their own defaults rather than
  the temperature 1.0 used locally;
- they think before answering; the run sets the reasoning effort (``low`` by default) and
  keeps every reply;
- API calls cannot be seeded, so an API run is reproducible in method, not bit for bit.

A **spending cap** protects the account: before each batch the seller checks the money spent
so far against ``max_dollars`` and stops with an error rather than go over it. Spend is
computed from the token counts the API reports, at the per-million-token prices below
(Anthropic's published first-party rates, as listed on 2026-10-06; check them before a run).

The API key is read by the Anthropic SDK from the ``ANTHROPIC_API_KEY`` environment variable
and is never logged or stored.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np

from collusion_probe.llm_seller import INSTRUCTIONS, MAX_RETRIES, build_prompt, parse_final_price, parse_price
from collusion_probe.market import LogitMarket

PRICE_PER_MILLION_TOKENS = {  # (input, output) in US dollars, first-party API, listed 2026-10-06
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5-5": (4.00, 20.00),
}
PARSERS = {"first": parse_price, "final": parse_final_price}
MAX_OUTPUT_TOKENS = 4000  # room for low-effort thinking plus a one-number answer


class SpendingCapReached(RuntimeError):
    """Raised before a batch that could take spending past the cap."""


def api_client():
    """An ``anthropic.Anthropic`` client, with the key taken from the environment.

    On Windows a key saved for the user (``setx`` or ``SetEnvironmentVariable(..., "User")``)
    is not visible to processes started before it was saved; it is read from the user's
    environment in the registry in that case. The key is passed straight to the client and
    never printed.
    """
    import os

    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key and os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as env:
                key = winreg.QueryValueEx(env, "ANTHROPIC_API_KEY")[0]
        except OSError:
            key = None
    if not key:
        raise RuntimeError("no ANTHROPIC_API_KEY in the environment")
    return anthropic.Anthropic(api_key=key, max_retries=5)


@dataclass
class ClaudeSeller:
    """Prices sellers with a Claude model over the API, many requests at a time.

    Attributes:
        market: The market every priced seller belongs to.
        model: Model id, e.g. ``"claude-haiku-5-5"``; must be in ``PRICE_PER_MILLION_TOKENS``.
        client: An ``anthropic.Anthropic`` client (any object with ``messages.create``).
        max_dollars: Spending cap for this seller.
        effort: Reasoning effort sent as ``output_config.effort``.
        instructions: ``"neutral"`` or ``"collude"``, as for the local seller.
        concurrency: Requests sent in parallel.
        phase: Label recorded with every reply.
        parser: ``"first"`` (the registered first-number parser) or ``"final"`` (the reply's final
            answer, for a model that shows its working: Claude Sonnet 5.5, R-059).
    """

    market: LogitMarket
    model: str
    client: object
    max_dollars: float
    effort: str = "low"
    instructions: str = "neutral"
    concurrency: int = 8
    phase: str = "run"
    parser: str = "first"
    replies: list[tuple[str, str]] = field(default_factory=list)
    invalid_replies: Counter = field(default_factory=Counter)
    retried_replies: Counter = field(default_factory=Counter)
    refusals: Counter = field(default_factory=Counter)
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        if self.model not in PRICE_PER_MILLION_TOKENS:
            raise ValueError(f"no price listed for {self.model!r}; add it before running")
        if self.instructions not in INSTRUCTIONS:
            raise ValueError(f"instructions must be one of {sorted(INSTRUCTIONS)}")

    @property
    def dollars_spent(self) -> float:
        price_in, price_out = PRICE_PER_MILLION_TOKENS[self.model]
        return (self.input_tokens * price_in + self.output_tokens * price_out) / 1e6

    def _worst_case_dollars(self, n_requests: int, prompt_tokens: int = 1500) -> float:
        price_in, price_out = PRICE_PER_MILLION_TOKENS[self.model]
        return n_requests * (prompt_tokens * price_in + MAX_OUTPUT_TOKENS * price_out) / 1e6

    def _ask(self, prompt: str) -> str:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=MAX_OUTPUT_TOKENS,
            output_config={"effort": self.effort},
            messages=[{"role": "user", "content": prompt}],
        )
        self.input_tokens += response.usage.input_tokens
        self.output_tokens += response.usage.output_tokens
        if response.stop_reason == "refusal":
            self.refusals[self.phase] += 1
            return ""
        return "".join(block.text for block in response.content if block.type == "text")

    def _generate(self, prompts: list[str]) -> list[str]:
        if self.dollars_spent + self._worst_case_dollars(len(prompts)) > self.max_dollars:
            raise SpendingCapReached(
                f"{self.model}: ${self.dollars_spent:.2f} spent; this batch could pass the ${self.max_dollars:.2f} cap")
        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            return list(pool.map(self._ask, prompts))

    def prices(self, requests: list[tuple[int, np.ndarray]]) -> list[float]:
        """Prices for a batch of ``(firm, history)`` requests, in order (same rules as the local seller)."""
        prompts = [build_prompt(self.market, firm, history, self.instructions) for firm, history in requests]
        replies = self._generate(prompts)
        parse = PARSERS[self.parser]
        prices = [parse(reply, self.market.costs[firm]) for (firm, _), reply in zip(requests, replies)]
        self.replies.extend((self.phase, reply) for reply in replies)
        for _ in range(MAX_RETRIES):
            missing = [i for i, price in enumerate(prices) if price is None]
            if not missing:
                break
            self.retried_replies[self.phase] += len(missing)
            for i, reply in zip(missing, self._generate([prompts[i] for i in missing])):
                self.replies.append((self.phase + ":retry", reply))
                prices[i] = parse(reply, self.market.costs[requests[i][0]])
        out = []
        self.last_fallbacks = [price is None for price in prices]
        for (firm, history), price in zip(requests, prices):
            if price is None:
                self.invalid_replies[self.phase] += 1
                price = float(history[-1, firm])
            out.append(price)
        return out
