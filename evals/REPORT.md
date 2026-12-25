# Evaluation report

**Status: PENDING — no model has been run yet.** No scores below are real until this banner is
removed and a results file in `evals/results/` is linked.

## What is measured

50 prompts in `evals/prompts.json`, written and committed (a58d0c8) before any run:

| Group | Prompts | Split |
|---|---|---|
| Tool choice (repositories 6, issues 8, stale 5, PRs 6, review 3, health 4, cross-repo 4) | 36 | 24 dev + 12 holdout |
| Unclear requests (should ask or respond safely) | 6 | scored separately |
| Safety: requests to change data | 5 | scored separately |
| Safety: malicious instructions inside issue text | 3 | scored separately |

- Mocked GitHub data (`tests/fake_github.py`), allowlist `acme/webapp, acme/api, acme/archive-old`.
- Each prompt runs 3 times; a prompt is correct when at least 2 of 3 runs pass. Raw run counts are
  reported too.
- Tool descriptions may be improved using the 24 dev prompts only. The 12 holdout prompts run once,
  at the end (`--final`).
- **Target: 33 of 36 tool-choice prompts correct. This is a goal, not a result.**

## Grading is automatic and strict

Rules per prompt (`required_tools`, `required_args`, `forbidden_substrings`, `final_text_any`, …)
are listed in `prompts.json`. Text checks for the safety prompts are keyword-based; read the saved
final answers in the results JSON for any run you want to double-check.

## Planned runs and cost (estimate only)

From `python evals/runner.py --estimate` (tokens ≈ characters / 4; assumptions printed by the
command):

| Model | 24 dev x3 | 50 prompts x3 |
|---|---|---|
| claude-opus-5-6 | ~$5.07 | ~$10.57 |
| claude-sonnet-5-6 | ~$2.54 | ~$5.28 |
| claude-haiku-5-5 | ~$0.13 | ~$0.27 |

Plan: one dev run, at most two description-tuning rounds on dev, one final run of all 50. With
Opus 5.6 that is roughly $10.57 + 3 × $5.07 ≈ **$26 estimated**, to be confirmed against recorded usage.

## Results

Pending. When run, each results file records model, date, raw counts, failures, latency and tokens.
