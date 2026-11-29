# Showcase index

Every showcase item, with where it is covered. Back to the [README](../README.md). Slot 3.2 (chunking) is in [RAG and guardrails](rag-and-guardrails.md#32-chunking-choices-and-why). `scripts/check_readme_showcase.py` fails CI if an item loses its slot in the README or in `docs/`.

## Agentic architecture and tool orchestration

#### 1.1 Three-step tool chain: verify, tier-filtered retrieval, action (S1)
[Scenarios](scope.md#scenarios-s1-to-s5) (S1) and [How it acts](architecture.md#how-it-acts): the model picks `request_verification`, then `list_charges` and `prepare_refund`; the PIN check, account load and commit are code.

#### 1.2 Agency vs control matrix
[The agency ladder](scope.md#the-agency-ladder), with how tier and role move an action between rows.

#### 1.3 Prepare then commit
[How it acts](architecture.md#how-it-acts): prepare, a read-back written by code, commit only on a later yes, with no model call.

#### 1.4 Limits enforced in code, not the prompt
[How it acts](architecture.md#how-it-acts) (core's refund rules) and [Guardrails at a glance](rag-and-guardrails.md#guardrails-at-a-glance).

#### 1.5 Two confidence checks and escalation triggers
[Gate 1](rag-and-guardrails.md#gate-1-were-the-right-documents-found-code) and [Gate 2](rag-and-guardrails.md#gate-2-is-what-the-model-wrote-supported-model-advises-code-decides).

#### 1.6 Off-topic vs not-in-docs vs weak match
Gate 1 verdicts and [the scope classifier](rag-and-guardrails.md#the-scope-classifier-model-advises-code-decides); S4 in [Scenarios](scope.md#scenarios-s1-to-s5).

#### 1.7 Declines quote the policy reference
[How it acts](architecture.md#how-it-acts) (core's refund rules) and Peter Parker in [Personas](scope.md#personas).

#### 1.8 Human approval path
A Business refund becomes a Pending approval ticket after the customer's yes (S3); the operator screen is in [Production posture](production.md#production-posture).

#### 1.9 Prompt-injection case
Untrusted-data wrapping and the Gate 2 source rule in [Guardrails at a glance](rag-and-guardrails.md#guardrails-at-a-glance), with its [weak spot](rag-and-guardrails.md#weak-spots-stated-plainly).

#### 1.10 Why one agent, not many
[Why one agent, not many](architecture.md#why-one-agent-not-many), with the multi-agent trigger.

## Voice and real-time streaming UX

#### 2.1 Switch chat to voice mid-session (S2)
[Voice](architecture.md#voice) and [What it remembers](architecture.md#what-it-remembers).

#### 2.2 Interruption
[Voice](architecture.md#voice): audio stops, the transcript freezes at what was heard, the next request knows.

#### 2.3 Waveform, live transcripts, state indicators
[Voice](architecture.md#voice): two-row live bars, live transcripts, state labels; step status in [Scenarios](scope.md#scenarios-s1-to-s5) (streaming).

#### 2.4 Speakable IDs and a cited answer by voice
[Voice](architecture.md#voice).

#### 2.5 One brain: voice calls the same agent, tools and guardrails
[Voice](architecture.md#voice) and the [voice path](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#voice-path) view on the architecture page.

#### 2.6 Measured latency
[Latency and cost](production.md#latency-and-cost) and the [drawer](evaluation.md#observability-drawer-and-traces). No voice latency was measured.

## Code quality and system design

#### 3.1 Architecture diagram
[The architecture page](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY): eight views, each verified against the code; the parts in words in [Architecture](architecture.md#the-parts).

#### 3.3 Typed contracts
[Tests and CI](evaluation.md#tests-and-ci): one event schema in `packages/contracts` (`src/contracts/events.py`), with generated TypeScript types and a sync check.

#### 3.4 Descriptor on every function, CI-enforced
[Tests and CI](evaluation.md#tests-and-ci): six labels on every module, class and function, and CI fails when one is missing.

#### 3.5 One policy configuration as the source of truth
`data/policy.yaml`, read by core, and the article policy test in [Tests and CI](evaluation.md#tests-and-ci).

#### 3.6 Test suite and CI gates
[Tests and CI](evaluation.md#tests-and-ci).

## Production readiness

#### 4.1 Fault injection: tool failure then ticket (S5)
[Reliability](production.md#reliability): "nothing was changed" and a ticket.

#### 4.2 LLM rate limit switches to the fallback model (S5)
[Reliability](production.md#reliability): the fallback badge.

#### 4.3 Rate limits per session and IP, voice minute caps, spending caps
The rate-limit table in [Security and audit](production.md#security-and-audit); spend caps are in [Production posture](production.md#production-posture).

#### 4.4 Stateless service: state in Postgres, two replicas, survives a restart
[Scale](production.md#scale) and [Reliability](production.md#reliability): built stateless with two replicas; the restart proof on the VM is not built.

#### 4.5 Idempotent commits
[How it acts](architecture.md#how-it-acts): idempotency keys, one refund per charge.

#### 4.6 Audit trail
[How it acts](architecture.md#how-it-acts) and [Security and audit](production.md#security-and-audit): append-only `audit_events`.

#### 4.7 Golden-set results
[Metrics](evaluation.md#metrics) and [known failures](evaluation.md#known-failures): pass^3 with n, raw escalation counts. There is no LLM judge.

#### 4.8 Cost per conversation and per resolution
Not measured. Cost is per turn: [Latency and cost](production.md#latency-and-cost) and the [drawer](evaluation.md#observability-drawer-and-traces).

#### 4.9 Designed but not built, each with its trigger
[Production posture](production.md#production-posture).
