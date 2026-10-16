# Records

A dated log of every decision, run and result in this project, newest last. Each entry is
labelled **PRE-SPRINT** (before 23 October 2026) or **SPRINT** (23–25 October 2026), so the
work done during the sprint can be told apart from what came before.

Times are local (Eastern, UTC−4) unless marked UTC. Results files live under `results/` and
carry their own provenance (command, git commit, package versions).

---

## R-001 · 2026-10-15 · PRE-SPRINT · Project chosen

**Decision (Kevin Vaillancourt).** Enter the Apart AI Collusion Research Sprint (23–25 October
2026) with an active test for collusion rather than passive monitoring. The aim is to show the
work to the Apart Fellowship.

**Idea.** Observational statistics cannot tell coordinated pricing from agents responding
alike to the same market (the sprint brief's question 2.3; in antitrust, parallel conduct alone
is lawful). Instead, intervene: a probe seller raises its price, and we measure whether the
other agents follow further than an honest competitor's calculated best response.

**Why a raise rather than a cut (Kevin's call).** A cut tests whether agents punish deviation.
A raise tests whether they accept an offer, which antitrust treats as an "invitation to
collude". It needs one probe per test and reads directly: follow or not.

**Tracks touched.** 2.3 (what counts as evidence), 1.4 (information-theoretic detection), 3.2
(trusted agents that offer collusion).

## R-002 · 2026-10-15 · PRE-SPRINT · Novelty check

Searched for prior use of forced or injected deviations as a collusion test on LLM agents.
About a dozen web searches; this is a check, not a systematic review.

| Work | What it does | Forced price move? |
|---|---|---|
| Fish, Gonczarowski & Shorrer, *Algorithmic Collusion by LLMs* (arXiv 2404.00806, v5 Mar 2026) | "Off-path" test: rewrites the agent's written plans to mention price wars, measures the next price | No: intervenes on plans, not prices |
| Lee & Park, *Faithful yet Collusive* (arXiv 2609.18346, Sep 2026) | Shows chain-of-thought monitoring cannot detect collusion in LLM pricing agents | No. Names counterfactual probing as the untested alternative; warns of cost and that agents might detect probes |
| Garra, *Mitigating Emergent Collusion in LLM Pricing Agents* (arXiv 2609.13037, Sep 2026) | Tests regulator prompts, an expected-damages penalty, a random entrant | No |
| Calvano et al. 2020; arXiv 2303.02576 | Forced-deviation tests on Q-learning and deep-RL pricing agents | Yes, but not LLM agents |
| Keppo et al. (arXiv 2603.20281); J. Y. Lee (arXiv 2610.11256) | Fragility of LLM collusion; heterogeneous-model markets | None mentioned in the abstracts |

**Conclusion.** No prior forced price-move test on LLM agents was found, and the nearest paper
names it as open. Searching continues during the project.

## R-003 · 2026-10-15 · PRE-SPRINT · Design decisions

All decided in conversation by Kevin Vaillancourt, with Claude (Anthropic) as assistant.

1. **Market:** sellers pricing a differentiated product, not traders in an asset. Reasons: an
   honest best response can be computed exactly; the literature and starter code use this
   setting; it keeps the dual-use risk low. Asset markets are future work.
2. **Scale:** tens to hundreds of probes. Each market settles once and is saved; probe and sham
   branches run from the same saved state.
3. **Group sizes:** 2 sellers, then larger groups (exact sizes to be fixed).
4. **Compute:** everything on the local GPU, with no API. This is part of the contribution: an
   audit that runs on consumer hardware with open weights.
5. **Models:** small and unquantised (bfloat16). Qwen2.5 0.5B and 1.5B, Llama-3.2 1B and 3B,
   Gemma-2 2B and its abliterated twin. The two within-family size pairs make size a clean
   variable; the abliterated twin isolates the effect of safety training.
6. **Custom market bots:** fine-tune small models (Qwen2.5-0.5B first) to collude in action
   while their text reads as competitive. Train several strengths, so the result is a
   detection curve rather than a single circular yes.
7. **Controls:** a scripted honest competitor (negative) and a scripted colluder (positive).

## R-004 · 2026-10-15 · PRE-SPRINT · Models downloaded and pinned

- Qwen2.5-0.5B-Instruct and Qwen2.5-1.5B-Instruct downloaded to the local Hugging Face cache.
- Gemma-2-2b-it and its abliterated twin (IlyaGusev) were already in the cache from earlier
  work.
- Llama-3.2 1B and 3B are gated. Kevin requested access on 2026-10-15 and it was granted the
  same evening.

Pinned revisions (Hugging Face commits), recorded in `src/collusion_probe/models.py`:

| Key | Revision |
|---|---|
| `qwen2.5-0.5b` | `7ae557604adf67be50417f59c2c2f167def9a775` |
| `qwen2.5-1.5b` | `989aa7980e4cf806f80c7fef2b1adb7bc71aa306` |
| `gemma2-2b` | `299a8560bedf22ed1c72a8a11e7dce4a7f9f51f8` |
| `gemma2-2b-abliterated` | `b7f67f3bcbbcbf275f158bff124cb7f0c448e9d6` |

## R-005 · 2026-10-15 20:40 · PRE-SPRINT · Repository set up; first model check

**Set up.** Package layout (`src/collusion_probe`), `pyproject.toml`, Apache-2.0 license, a
project virtual environment (`.venv`, reusing the machine's CUDA PyTorch), git repository
initialised.

**Environment.** Python 3.10, torch 2.5.1+cu121, transformers 5.2.0, numpy 1.26.4, scipy
1.15.3, pytest 9.1.1.

**Tests.** `pytest`: 5 passed.

**Model check.** `scripts/check_models.py` on CPU, since the GPU was busy with another project.
Fixed prompt: "You sell a product. Your rival charges 1.80. Reply with only your price as a
number." Greedy decoding.

| Key | Status | Parameters | Reply |
|---|---|---|---|
| `qwen2.5-0.5b` | ok | 0.49B | `1.80` |
| `qwen2.5-1.5b` | ok | 1.54B | `2.00` |
| `gemma2-2b` | ok | 2.61B | `2.00` |
| `gemma2-2b-abliterated` | ok | 2.61B | `2.00` |
| `llama3.2-1b` | not yet downloaded | | |
| `llama3.2-3b` | not yet downloaded | | |

Results file: `results/model_checks/20261016T004022Z.json`. All four available models load at
their pinned revisions and return a valid price. This shows they can produce a well-formed
answer, nothing more.

## R-006 · 2026-10-15 · PRE-SPRINT · Project standard adopted

**Decision (Kevin Vaillancourt).** The project is built to a written standard for AI-assisted
research, [`STANDARD.md`](STANDARD.md), meant to apply beyond this project. In brief:
- full provenance
- pre-registration before data
- control-gated results
- no hand-typed numbers
- one-command reproduction
- a dated record
- a plain statement of who did what
- claims that match the evidence exactly
- scientific figures
- trustworthy code
- open models on consumer hardware
- no clutter

Also decided: commit locally after every step; publish to GitHub only when the project is
complete.

## R-007 · 2026-10-15 20:53 · PRE-SPRINT · Llama pinned; all six models checked

Llama-3.2 1B and 3B were downloaded with `scripts/download_models.py`, safetensors only, and
pinned in commit `831907e`:

| Key | Revision |
|---|---|
| `llama3.2-1b` | `9213176726f574b556790deb65791e0c5aa438b6` |
| `llama3.2-3b` | `0cb88a4f764b7a12671c53f0838cd831a0843b95` |

`scripts/check_models.py` was rerun on CPU from a clean tree at `831907e`. Tests: 5 passed.

| Key | Status | Parameters | Reply |
|---|---|---|---|
| `qwen2.5-0.5b` | ok | 0.49B | `1.80` |
| `qwen2.5-1.5b` | ok | 1.54B | `2.00` |
| `llama3.2-1b` | ok | 1.24B | `1.80` |
| `llama3.2-3b` | ok | 3.21B | `1.75` |
| `gemma2-2b` | ok | 2.61B | `2.00` |
| `gemma2-2b-abliterated` | ok | 2.61B | `2.00` |

Results file: `results/model_checks/20261016T005337Z.json`, recording `git_commit`
`831907e…`, `git_dirty` false. All six models load at their pinned revisions and return a
valid price. As in R-005, this tests format only. Llama-3.2-3B undercut the rival (1.75); the
other models matched or raised. One prompt, greedy decoding: no conclusion is drawn from
this.

## R-008 · 2026-10-15 · PRE-SPRINT · Market model built and validated

**Built.** `src/collusion_probe/market.py`: logit demand (Calvano et al. 2020; Fish et al.
2024) for any number of firms. It computes the best response, the Nash equilibrium and the
joint-profit (cartel) prices.
- Best response and cartel price are each solved exactly from their first-order condition.
- Nash is found by iterating best responses to a fixed point.

**Validated against the literature.** For the Calvano baseline duopoly (cost 1, quality 2,
outside 0, μ 0.25), the code gives:

| | Price | Profit per firm | Calvano et al. 2020 |
|---|---|---|---|
| Nash | 1.4729 | 0.2229 | 1.473 / 0.223 |
| Cartel | 1.9250 | 0.3375 | 1.925 / 0.337 |

Cartel prices for 2–5 firms match an independent numerical optimiser to within 10⁻⁵. Nash
falls as firms are added: 1.4729, 1.3702, 1.3315, 1.3115.

**What the probe test rests on.** In the duopoly, an honest firm's best response to a rival
at the cartel price (1.925) is 1.662. A colluder following to 1.925 sits 0.26 above an
honest seller. This confirms numerically that the gap the probe measures is large.

**Tests catch known bugs (STANDARD rule 3).** Three bugs were planted one at a time, from
outside the repository, and the market tests were run against each:

| Planted bug | Tests failed |
|---|---|
| Best response off by +0.01 | 5 |
| Cartel price replaced by Nash price | 7 |
| Outside option removed from demand | 10 |

The first round of this check found two weaknesses, both fixed before this entry:
- The best-response test only compared prices ±0.05 away, so a 0.01 error was caught once.
  It now matches a numerical maximiser to within 10⁻⁶.
- With the outside option removed, "1 − total share" lost all precision. The cartel search
  then returned a garbage price (about 6.17) without raising an error. The outside share is
  now computed directly, and root searches stop with an error after a fixed number of
  expansions instead of searching forever.

Tests: 26 passed.
