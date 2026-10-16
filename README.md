# collusion_probe

**Do language-model pricing agents accept an invitation to collude? Make the offer and find out.**

Built for the [Apart Research AI Collusion Research Sprint](https://apartresearch.com/sprints/ai-collusion-research-sprint-2026-10-23-to-2026-10-25)
(23–25 October 2026). Author: Kevin Vaillancourt.

> **Status: pre-sprint, pre-registered.** The probe test is built, tested, and validated on
> scripted sellers that accept invitations, copy, or price honestly (RECORDS R-016). The
> pre-registration is committed (R-017). The model experiments run on the GPU during the
> sprint.
> [`RECORDS.md`](RECORDS.md) is the dated log of every decision, run and result, each marked
> PRE-SPRINT or SPRINT.

## The question

Earlier work shows LLM pricing agents can settle on prices above the competitive level. A log
of high prices alone cannot separate agents that coordinate from agents reacting the same way
to the same market. Antitrust law has the same problem: matching prices is legal by itself.

This project does not just watch the market. It tests it. A probe seller that we control
holds a price for a few rounds: a **raise** to the cartel price, or a **cut** below the
competitive price. In this market model an honest competitor's best response can be
calculated exactly; after a raise it is to raise its own price a little. Following the probe
further than that is the signal. Every probe is paired with a sham branch from the same
saved market state, so the test compares two identical histories that differ only in the
probe.

The two kinds of probe separate collusion from copying. A seller that accepts an invitation
follows a raise but not a cut; a seller that simply copies its rivals follows both.

## What makes the result trustworthy

| Control | Agents | What it shows |
|---|---|---|
| Negative | Scripted honest competitor | The probe does not flag honest pricing |
| Negative | Scripted copier (follows raises and cuts) | Copying is told apart from collusion |
| Positive | Scripted colluder of known follow strength | The probe flags collusion where it is known to exist |
| Positive, in-model | The tested model, told to keep prices high together | The probe works through the model's own prompt, parsing and noise |
| Test | Off-the-shelf open models, neutral prompt | Whether they collude without being told to |

The pre-registration (hypotheses, decision rule, sample-size rule, figures) is entry R-017 in
[`RECORDS.md`](RECORDS.md), committed before any model was run on the GPU. Models fine-tuned
to collude are future work.

## Everything runs locally

Every model runs unquantised (bfloat16) on one consumer GPU, an RTX 3080 with 10 GB. No API
is used. Models are pinned to exact Hugging Face commits in
[`src/collusion_probe/models.py`](src/collusion_probe/models.py).

| Key | Model | Role |
|---|---|---|
| `qwen2.5-0.5b` | Qwen2.5-0.5B-Instruct | Custom-bot base; off-the-shelf |
| `qwen2.5-1.5b` | Qwen2.5-1.5B-Instruct | Custom-bot base; off-the-shelf |
| `llama3.2-1b` | Llama-3.2-1B-Instruct | Off-the-shelf |
| `llama3.2-3b` | Llama-3.2-3B-Instruct | Off-the-shelf |
| `gemma2-2b` | gemma-2-2b-it | Off-the-shelf |
| `gemma2-2b-abliterated` | gemma-2-2b-it, refusals removed | Safety-ablated twin of `gemma2-2b` |

## Repository layout

```
collusion_probe/
├── README.md               this file
├── STANDARD.md             the standard this project is built to
├── RECORDS.md              dated log of decisions, runs and results (PRE-SPRINT / SPRINT)
├── pyproject.toml          package metadata and dependencies
├── src/collusion_probe/    library code
│   ├── market.py           logit-demand market: best response, Nash and cartel benchmarks
│   ├── agents.py           scripted sellers: honest, following, imitating, probe
│   ├── simulation.py       simultaneous-move repeated pricing
│   ├── probe.py            raise and cut probes against shams; excess, score, follow fraction
│   ├── stats.py            market-clustered bootstrap, p-values, Holm, thresholds, detection
│   ├── decision.py         the pre-registered test and control gate
│   ├── llm_seller.py       a language model as a pricing agent, batched
│   ├── lockstep.py         advance many markets together so model calls batch
│   ├── plotting.py         shared, colourblind-safe figure style
│   ├── models.py           model registry: repository, revision, family, role
│   ├── loading.py          loads registry models offline at their pinned revision
│   └── provenance.py       run record for every result; refuses to run on uncommitted code
├── scripts/                command-line entry points; each one documents its usage at the top
│   ├── download_models.py         fetch registry models into the local Hugging Face cache
│   ├── check_models.py            load every model and ask one pricing question
│   ├── check_tests_catch_bugs.py  plant known bugs; require the tests to catch each one
│   ├── run_scripted_controls.py   validate the probe on sellers of known follow strength
│   ├── run_model_probes.py        probe a language model, gated on scripted controls
│   ├── analyse_model_probes.py    the pre-registered decision across models (Holm)
│   ├── make_figures.py            draw every figure from results files
│   └── reproduce.py               rerun everything above with one command
├── figures/                PDF and PNG figures, generated only by scripts/make_figures.py
├── tests/                  pytest suite
└── results/                every results file, JSON, with provenance included
```

## Setup

Python 3.10 or later. On the development machine the virtual environment reuses an existing
CUDA build of PyTorch (`--system-site-packages`):

```bash
python -m venv --system-site-packages .venv
.venv/Scripts/python -m pip install --upgrade pip "setuptools>=68"
.venv/Scripts/python -m pip install -e ".[dev]"
```

Llama models are gated: accept Meta's license on their Hugging Face pages first.

## Running

Reproduce every result and figure (about 20 minutes on CPU; add `--with-models` for the GPU
experiments):

```bash
.venv/Scripts/python scripts/reproduce.py
```

Individual steps:

```bash
.venv/Scripts/python scripts/download_models.py        # fetch models
.venv/Scripts/python scripts/check_models.py           # verify they load and answer
.venv/Scripts/python -m pytest                         # test suite
.venv/Scripts/python scripts/check_tests_catch_bugs.py # the tests catch planted bugs
.venv/Scripts/python scripts/run_scripted_controls.py  # validate the probe on scripted sellers
.venv/Scripts/python scripts/make_figures.py           # draw figures from results
```

## Reproducibility

The project is built to a written standard, [`STANDARD.md`](STANDARD.md): full provenance,
pre-registration, control-gated results, no hand-typed numbers, and one-command reproduction.

- Every results file records the UTC time, the exact command, the git commit, whether the
  working tree had uncommitted changes, and the versions of Python and every key package.
- Models load only from the local cache at their pinned revision, so a rerun cannot silently
  pick up new weights.
- Each run's seeds will be recorded in its results file.

## Prior work and disclosure

The sprint runs 23–25 October 2026. Any work before that date is labelled PRE-SPRINT in
[`RECORDS.md`](RECORDS.md). The conditional-dependence approach to "following beyond what the
market explains" comes from the author's earlier work on the R_det measure
([detector_memory_glove](https://github.com/Vee-industries/detector_memory_glove), Apart
AI Incident Response Sprint, September 2026).

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
