# Evaluation, testing and observability

How quality is measured, what the numbers are with their caveats, what failed, what the evals changed, and what they cannot show. Back to the [README](../README.md). View: [turn sequence](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#turn-sequence) (the per-turn record the graders and the drawer read).

Labels: **measured** (read from a run), **derived** (computed from measured demand and a documented or coded limit), **estimate** (a projection of something not built or not run), **code fact** (a setting in the code, not a result), **recommendation** (a plan, not measured).

## The eval sets

**Conditions for every eval number:** scripted customers, graded by code (no human or LLM judge); 3 runs on `305c863`; linux/amd64 images emulated on an arm64 Mac; retrieval thresholds provisional.

- **Golden set:** 22 conversations in [`evals/golden/golden.yaml`](../evals/golden/golden.yaml), split train and test. G-07 and G-15 are known limitations (product-named questions the docs do not cover, where we chose to clarify, then escalate, rather than guess), reported apart, so 20 are graded.
- **Retrieval set:** 25 labelled queries in [`evals/golden/retrieval.yaml`](../evals/golden/retrieval.yaml).
- **Live smoke:** a short real-model run on a throwaway stack (`scripts/live_smoke.sh`), required by the smoke gate on changes to prompts, gates, models and wiring.

## Metrics

Columns: **Label** says how the number is known; **Conditions and limits** says how it was run and what it cannot tell you; **Also known as** gives the standard name, and when that name claims more than was measured, says why.

Intervals are 95% Wilson score intervals, the standard range for a pass rate from a small sample: the true rate on cases like these is likely inside it. With 20 cases, 16 passes means about 0.58 to 0.92; a larger set would narrow it.

| Metric | Result | Label | Conditions and limits | Also known as |
|---|---|---|---|---|
| pass^3 (a case counts only if it passes in all 3 runs) | **16 of 20 (0.80)** | Measured | 95% Wilson interval 0.58 to 0.92; train 12 of 14, test 4 of 6 | pass^k consistency (standard name) |
| Single-run pass rate | 18 of 20 (0.90) in each of 3 runs | Measured | A different case failed in each run; test split 4, 5, 5 of 6 | pass@1 |
| Escalated when it should | 4 of 4 escalation cases in every run; 0 unwanted escalations in 51 case-runs | Measured | Effective n is 4, all code-rule escalations; 2 of the 4 are the known limitations and share one question; G-09 is left out of the 51 | escalation recall and precision (on n 4) |
| Completed without handoff | 45 of 51 (0.88) scripted non-escalation runs | Measured | 12 of the 45 are correct refusals (33 of 39 = 0.85 without them); no real customer confirmed anything | resolution rate (not one: nobody confirmed a problem was solved) |
| Accepted by the built-in grounding check | 233 of 237 claims | Measured | Self-graded by Haiku, no human labels; false acceptances are unmeasured | faithfulness, groundedness (here self-graded, not independently judged) |
| Gate 1: answer class | precision 1.00 (12 of 12), recall 0.86 (12 of 14), F1 0.923 | Measured | n 25, provisional thresholds; search step alone (top 8 results), not a full conversation; the 2 missed went to a clarifying question | precision, recall, F1 (standard names) |
| Gate 1: decline class | precision 1.00 (5 of 5), recall 0.45 (5 of 11), F1 0.625 | Measured | Same batch; the other 6 went to a clarifying question, the safe path (on purpose: we chose to clarify, then escalate, rather than guess) | precision, recall, F1 (standard names) |
| Gate 1: unanswerable queries let through | 0 of 11 | Measured | 95% Wilson upper bound 0.26; search step alone (top 8 results), not a full conversation | false-positive rate |
| Gate 1: decided on its own | 17 of 25, all 17 correct; 8 abstained (verdict weak, which in a conversation becomes a clarifying question) | Measured | n 25, provisional thresholds | coverage; accuracy on decided queries |
| Gate 1 macro F1 | 0.774 (held-out test split 0.786, n 10) | Measured | An abstention counts as a miss; this project's mapping of the verdicts to two classes, not a library default; 4 train queries are calibration probes | macro F1 (standard name) |
| Hit rate@5 and MRR@8 | 14 of 14 answerable queries; MRR@8 0.964 | Measured | Saturated; n 14 | recall@k (the code computes a hit rate) |
| Model turn latency | p50 3.3 s, p95 5.9 s (n 141) | Measured | Server side, text path, emulated images, so a real VM may differ; not voice latency | latency |
| Live smoke on `305c863` | PASS: 4 of 5 plus 1 known limitation | Measured | One run, 12 turns; images built from source, not the GHCR digests | smoke test |
| Cost of the 3-run eval baseline | 404 real calls (328 model, 76 embedding); about $0.69 model spend | Measured (calls); estimate (spend) | Calls from run ledgers, not invoices; spend from `models.yaml` prices, embeddings not included | eval cost |

## Known failures

| Case | Symptom | Cause | Status |
|---|---|---|---|
| G-20 | A fair question always gets a clarifying question; fails 3 of 3 | Gate 1 scores 0.5837 against tau_high 0.612: cosine measures topic overlap, not answerability | Open; points to the [retrieval improvements](rag-and-guardrails.md#improving-the-rag-pipeline) |
| G-03, G-14, G-16 | Each passes 2 of 3 runs | One mechanism: when Gate 2 rejects one claim, the whole reply becomes a clarifying line, with no retry; at least 1 of the 4 rejections was a false alarm | Fails safe but costs good answers; fix designed (F18, [posture table](production.md#production-posture)). This is why pass^3 sits below the single-run rate |
| G-07, G-15 | A product-named question the docs do not cover gets a clarifying question, then a ticket | Cosine measures topic overlap, not answerability, so these score like answerable questions; we chose to clarify, then escalate, rather than guess ([the Gate 1 story](rag-and-guardrails.md#what-the-gate-1-story-taught)) | Known limitations, never counted as fixed |

## Evals turned into fixes

1. The first live smoke found two real defects before any merge: a grounded answer labelled as a clarify, and Gate 2 removing a correct decline. The fixes: Gate 2 checks every draft against everything grounded in the session, and a grounded answer counts as answered even after a weak search.
2. A later smoke caught the S4 question never escalating: the weak streak was read from a label instead of the Gate 1 result. Fixed by reading it from the Gate 1 result; S4 now escalates on the safe path (it is the 1 known limitation in the `305c863` smoke, not "fixed").
3. Running every case three times exposed the flaky claim check (G-03, G-14, G-16), which led to a root-cause analysis and the F18 fix design.
4. The load test showed the system's own CPU as the first wall and the designed admission limit about 8 times too low (derived), which set the first two [scaling stages](production.md#scaling-in-stages).
5. G-20 in the weak band points to the retrieval improvement order: benchmark, chunking, then a reranker or answerability check.

## What these evals cannot show

No human or independent judge; scripted customers, not real ones; emulated images; provisional thresholds; small n. Voice relay adherence (how often the voice model skips the agent) is not measured; a benchmark is designed ([Voice](architecture.md#voice)).

## The benchmark baseline and how to re-run it

The metrics table above is the R-01 (this release, v1.0) baseline: every later change is measured against it (and against the [load test](production.md#capacity-per-component)) before it is kept.

- **Re-run the benchmark:** with a stack running, `uv run --project evals python -m evals run` (flags: `--cases`, `--split`, `--skip-gate1`; environment in `evals/cli.py`).
- **The live smoke:** `scripts/live_smoke.sh`, which needs `RUN_REAL=1`.

## Planned metrics

Recommendation (planned, not measured): Gate 1 as a three-class classifier with per-class F1 and a confusion matrix, pass^k over more runs, an LLM judge for free text, and a hill-climb on the train split only. The full plan, stage by stage, is in [Improving the RAG pipeline](rag-and-guardrails.md#improving-the-rag-pipeline).

## Tests and CI

| Layer | What it proves | Where |
|---|---|---|
| Unit tests | Logic per module: rules, gates, grammar, middleware, redaction | `services/*/tests`, `packages/contracts/tests`, `apps/web` (vitest) |
| Contract tests | One wire contract: Pydantic models generate the TypeScript types, and CI fails if they drift ("contracts sync") | [`packages/contracts`](../packages/contracts) |
| Route contract test | Every path an agent client calls is served by core or knowledge with a scope the token holds | [`tests/test_cross_service_routes.py`](../tests/test_cross_service_routes.py) |
| Policy test | Every policy figure in the help articles matches `data/policy.yaml` (the articles carry real numbers, not placeholders) | [`tests/test_article_policy_facts.py`](../tests/test_article_policy_facts.py) |
| Postgres tests | Migrations, roles, constraints and the append-only audit on a real Postgres | `scripts/pg_tests.sh` |
| Golden set | Whole conversations against the real models, graded by code | [`evals/`](../evals) |
| Live smoke gate | A real-model smoke on a throwaway stack, required on changes to prompts, gates, models and wiring | [`.github/workflows/smoke-gate.yml`](../.github/workflows/smoke-gate.yml), `scripts/live_smoke.sh` |
| Browser passes and review | Scenario passes in a real browser; every PR reviewed by a second, different model | Reports available on request |

- **CI:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs ruff, pyright, pytest per package, web lint, `tsc --noEmit` and tests, a gitleaks secret scan, contracts sync, the import guard, descriptors, compose config and the Postgres tests. Branch protection on `main` requires 15 checks, strict (the branch must be up to date). `scripts/ci_local.sh` runs the same checks locally as a backup gate, not a required check; `ci.yml` calls the same script, so the two cannot drift.
- **Descriptors on all code:** every module, class and function carries a doc comment with six labels: What, Use when, Inputs, Output, Side effects, Role. `scripts/check_descriptors.py` fails CI when one is missing.
- **Modular separation:** `apps/web`, `services/agent`, `services/core`, `services/knowledge` and `packages/contracts`, each with its own `pyproject.toml` or `package.json`; no service reads another's schema.
- **A green test counts only if it was shown red once.** A check is trusted only after a mutation or positive control made it fail. Example: the first live smoke had a false positive in its clarify check (it failed the S3 owner approval case, which had behaved correctly); it was fixed with a test that fails on the old code (commit `96e0f6f`, [`build-log/reports/live-smoke-first-run.md`](../build-log/reports/live-smoke-first-run.md)). Another: the golden case G-22 adds a grader that fails when the weak turn is missing ([`build-log/reports/golden-g22-moved-on.md`](../build-log/reports/golden-g22-moved-on.md)).
- **Fakes hide real behaviour:** unit tests on fake models once passed while the real model failed, so any change to prompts, gates, `models.yaml`, middleware or wiring needs real-model proof (the smoke gate or a golden run).
- **Reports:** the first live smoke report ([`build-log/reports/live-smoke-first-run.md`](../build-log/reports/live-smoke-first-run.md)) is published. Longer reports (the final browser pass, the Gate 1 root-cause analysis, the benchmark baseline, the load test) are available on request.

## Observability drawer and traces

Each turn's `turn.completed` event carries usage and gate data, and the drawer ("Inspect") reads the app's own SSE events:

- **Metric strip:** end-to-end latency, first-status time, time to first token, tokens, cached tokens, estimated cost, models used, the fallback flag, and "Served by" (which replica served the turn). Time to first token equals end-to-end on answer turns, because the answer is held until Gate 2 passes.
- **One panel:** the tool steps, the Gate 1 score against its thresholds (with a "provisional" pill), each Gate 2 claim with its source, rule reason codes, the action outcome and any escalation, and a Decisions list (identity, Gate 1, Gate 2, fallback).
- **Traces:** the trace id of each turn is shown as plain text; the turn id is the LangSmith root run id. There is no raw prompt text in the app and no LangSmith link; the drawer shows its own summary instead (why: [`build-log/reports/no-langsmith-link.md`](../build-log/reports/no-langsmith-link.md)). Backend tracing to LangSmith is for operators, with customer text masked before it leaves the agent.
- **Cost:** per turn only. There is no cost per conversation or per resolution.
