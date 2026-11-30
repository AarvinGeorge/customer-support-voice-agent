# Customer support agent: streaming chat and live voice, grounded answers, code-enforced actions

A customer support agent for a fictional B2B SaaS company. A customer can chat (streamed over SSE) or talk (live voice) with one agent. The agent verifies who the customer is, answers only from the company's help articles through a retrieval-augmented generation (RAG) pipeline, and takes mock account actions such as refunds under rules held in code, not in the prompt. A retrieved answer must pass a retrieval confidence check (Gate 1), and every draft the model writes must pass a claim-by-claim grounding check (Gate 2) before it is shown. Chat and voice call the same stateless agent service, so tools, guardrails and session memory are identical in both. An in-app drawer shows what happened on each turn.

**Status (29 Nov 2026):** R-01 (this release, v1.0) is live at **https://quillstack-by-aarvingeorge.guildmaster.si**, deployed 29 Nov 2026 19:58 UTC as release `r-01` (commit `4e2641a`), running the exact images CI built and tested, pulled by digest ([`scripts/deploy/DEPLOY.md`](scripts/deploy/DEPLOY.md)). The deploy smoke passed on the live URL (every service ready, one real chat turn).

**Loom walkthrough:** link added when recorded.

**Architecture:** [the architecture page](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY) has eight views, each independently verified against the code (four at commit `58e9693`, four at `305c863`): [system context](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#system-context), [agent internals](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#agent-internals), [turn sequence](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#turn-sequence), [state and memory](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#state-and-memory), [voice path](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#voice-path), [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline), [core service](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#core-service) and [frontend and API](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#frontend-and-api).

## Headline results

Each result carries one of three labels:
- **Measured:** read from a run.
- **Derived:** computed from measured demand and a documented or coded limit.
- **Estimate:** a projection of something not built or not run.

The docs also use **code fact** (a setting in the code, not a result) and **recommendation** (a plan, not measured).

| Result | Label | Conditions and limits | Also known as |
|---|---|---|---|
| **pass^3: 16 of 20 golden cases pass in all three runs (0.80)** | Measured | 95% Wilson interval 0.58 to 0.92; scripted customers, graded by code, 3 runs, emulated images, provisional thresholds | pass^k consistency (standard name) |
| **Gate 1: answer precision 1.00 (12 of 12), recall 0.86 (12 of 14); decline precision 1.00 (5 of 5), recall 0.45 (5 of 11); macro F1 0.774** | Measured | 25 labelled queries on the search step alone (top 8 results), not a full conversation; 0 of 11 unanswerable queries let through (95% Wilson upper bound 0.26); an abstention counts as a miss; the low decline recall is on purpose (when unsure, it asks a clarifying question) | precision, recall, F1 (standard names) |
| **Right chunk in the top 5 for 14 of 14 answerable queries; MRR@8 0.964** | Measured | n 14, saturated | recall@k (the code computes a hit rate@5) |
| **The grounding check (Gate 2) accepted 233 of 237 claims** | Measured | Self-graded by Haiku, no human labels; false acceptances are unmeasured | faithfulness, groundedness (here self-graded, not independently judged) |
| **Escalated in 4 of 4 escalation cases in every run; 0 unwanted escalations in 51 case-runs** | Measured | Only 4 distinct cases, all code-rule escalations; 2 are the known limitations and share one question | escalation recall and precision (on n 4) |
| **About 22 turns/s on two agent replicas, 200 concurrent conversations, 0 errors** | Measured | On a laptop against a mocked model; never a VM number | throughput |
| **About $0.007 per turn** | Measured | 20 real-model turns, concurrency 1 to 3 | cost per turn |

Every quality metric in full: [docs/evaluation.md](docs/evaluation.md). Capacity and cost: [docs/production.md](docs/production.md#capacity-per-component).

## Try it

- **Live URL:** https://quillstack-by-aarvingeorge.guildmaster.si. A reviewer needs the access code, which is sent with the submission. Locally, set your own (see [Run locally](#run-locally)).
- **Pick a persona** on the landing page and press **Start**: it pre-fills that persona's account ID in the verification card, but nobody is signed in until the PIN is checked. **Start a conversation** opens one with an empty card. The PINs shown are demo data, on purpose.
- **Five scenarios to try:** a refund inside the Pro limits (S1), switching that conversation to voice (S2), a member and then an owner asking for a Business refund (S3), off-topic and not-in-the-docs questions (S4), and the demo fault switch (S5). Personas and scenarios: [docs/scope.md](docs/scope.md).

## What you see in the app

The app shows its work, so a customer can see what is happening and a reviewer can see why. In the order a customer meets them:
- **Seeded customers** on the landing page, each with a Start button and a demo PIN to copy.
- **A step trail** under each reply: a live line while the agent works, then a one-line summary that opens to every step.
- **Answers with their source:** held until each claim is checked, with a link to the help article section.
- **A verification card** in the chat: the PIN goes to the account service, never to the model.
- **A read-back card** before any change: amount, invoice, date and the rule, written by code, with Confirm and Cancel and a 10-minute expiry.
- **An inspector drawer** for every turn: timings, cost, each step and tool call, both checks claim by claim, and demo switches that make a call fail on purpose.
- **Voice in the same conversation:** a voice dock with live captions, mute and stop speaking; talking over the agent stops its audio at once.

A walkthrough with screenshots: [docs/web-app.md](docs/web-app.md).

## How it works

### Architecture: stateless replicas behind Caddy

- Caddy is the only public service. It serves the Next.js web app on `/` and round-robins `/api` across two identical agent replicas.
- The agent service is stateless: session state lives in Postgres keyed by session id, so either replica serves any turn. A Redis lock serialises turns within one conversation only.
- Core (identity, accounts, refund rules, tickets, audit) and knowledge (search, Gate 1) are internal FastAPI services with scoped tokens and their own Postgres schemas.
- Models are configuration in [`data/models.yaml`](data/models.yaml): each model is a named role, so swapping one is a config change.

View: [system context](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#system-context). Detail: [docs/architecture.md](docs/architecture.md).

### RAG: ingest, query time, generation

**The problem it solves:** a support agent that answers from memory invents policy. RAG (retrieval-augmented generation: look up the help articles first, then answer only from what was found) keeps answers tied to the articles, and two gates check that the lookup and the answer hold up.

- **Ingest (offline, on each deploy; only changed articles are re-embedded):**
  - Each help article is split at its headings, one section per chunk (a piece the search can return and the agent can cite), with no overlap.
  - The target is 150 to 400 tokens (pieces of words). The 10 articles give 81 chunks, most shorter than the target (median 69 tokens), because the articles are written one rule per section ([chunking choices and why](docs/rag-and-guardrails.md#32-chunking-choices-and-why)).
  - A fixed context header is added, and each chunk is embedded (`text-embedding-3-small`: turned into a list of numbers that captures its meaning) and stored with a full-text index.
- **Query time (every question):**
  - **Search:** the query and the customer's own words are embedded in one request. A vector search (pgvector: by meaning) and a keyword search (Postgres full-text: by exact words) run in parallel, both filtered by plan tier in code.
  - **Fuse:** Reciprocal Rank Fusion (RRF, k = 60: merges the two lists by rank position) picks the top 5 chunks.
  - **Gate 1 decides trust:** code compares the best cosine (a score of how close two texts are in meaning) among those 5 with two provisional thresholds. That gives `pass`, `weak` (one clarifying question) or `none`. A failed search is `error` (escalate, no guess) and a missing calibration is `uncalibrated` (treated as weak).
  - **Two numbers, two jobs:** the RRF score picks what the model reads; the cosine decides whether to trust it.
- **Generation (every answer):**
  - The model drafts from those chunks.
  - Gate 2, a small verifier model, lists each claim and its source. Code accepts a claim only if its source is real evidence, and fails closed (an error counts as a fail).
  - The answer is held until Gate 2 passes, so a customer never sees a sentence that is later withdrawn.
- **Evaluation measures every stage:** retrieval hit rate@5 and MRR, Gate 1 precision, recall and F1, the grounding check, and pass^3 ([Headline results](#headline-results)).

View: [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline). Detail, and how each stage would be improved (idea, today, helps with, trade-off): [docs/rag-and-guardrails.md](docs/rag-and-guardrails.md#improving-the-rag-pipeline).

### Guardrails: code, a model advising code, or a prompt

**The problem it solves:** this agent can refund money and read account details, and a model can be talked into things. If the rules lived only in the prompt, one clever message could get past them. So the model never holds the keys, and each guardrail says which of three things enforces it.

- **Code** (plain program logic the model cannot change):
  - identity, tool visibility (the model sees only the tools allowed in this state), rate limits, refund rules and audit;
  - prepare then commit: there is no commit tool, and an action runs only on an explicit yes in a later turn;
  - idempotency (a retried change takes effect once);
  - the PIN never enters the model's context in chat.
- **A model advises, code decides:** Gate 2 and the scope classifier. Code turns their answers into fixed outcomes and fails closed (when a check breaks, code takes the safe path, never the risky one).
- **A prompt:** only the voice relay ("pass every question to the agent"). Nothing in code forces it, so it is a known problem:
  - a skipped relay could speak an unchecked answer;
  - the damage is limited: the voice prompt holds no policy facts, the model sees only this caller's conversation, and its only tool is the relay;
  - how often it happens is not measured;
  - the proposed fix is Gate 3, a relay gate ([Voice](docs/architecture.md#voice)).

View: [agent internals](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#agent-internals) and [core service](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#core-service). Detail: [docs/rag-and-guardrails.md](docs/rag-and-guardrails.md#guardrails-at-a-glance).

### Memory: four types

- **Working:** the conversation thread and LangGraph checkpoints in Postgres, shared by chat and voice.
- **Semantic:** account facts read from core at verification and refreshed every verified turn.
- **Episodic:** committed actions, open tickets and a live pending action, at account level, in core.
- **Procedural:** a fixed prompt, `data/policy.yaml` and the escalation rules, in git; deliberately not learned.

View: [state and memory](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#state-and-memory). Detail: [docs/architecture.md](docs/architecture.md#what-it-remembers).

### Voice: one brain

- OpenAI Realtime is the ears and mouth. It is told to relay every question (a prompt rule, not enforced in code) through one tool, `ask_support_agent`, to the same agent code as chat: same tools, gates, memory and lock. Scope, policy and identity are decided by the agent, as in chat; the voice model is only told to relay.
- Audio goes straight from the browser to OpenAI over WebRTC with a short-lived client secret the agent mints.
- Interruption stops the audio at once and freezes the transcript at what was heard (proven in one live run). Verification uses the card, never a spoken PIN.

View: [voice path](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#voice-path). Detail: [docs/architecture.md](docs/architecture.md#voice).

### Evals: graded by code, run three times

- 22 golden conversations (20 graded, 2 known limitations) and 25 labelled retrieval queries, against the real models.
- pass^3 counts a case only if it passes in all three runs, so flaky cases show up.
- A live smoke gate is required on changes to prompts, gates, models and wiring; a check is trusted only after it was shown red once.

View: [turn sequence](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#turn-sequence) (the record the graders read). Detail: [docs/evaluation.md](docs/evaluation.md).

## Trade-offs

| Decision | Alternative rejected | Cost accepted | Why |
|---|---|---|---|
| Hold the answer until Gate 2 passes; stream only the steps | Stream tokens as the model writes | A few seconds of "checking"; time to first token equals end-to-end on answer turns | A customer never sees a sentence that a later check withdraws |
| Ask rather than guess: weak retrieval gets one clarifying question, then a ticket | Answer on any match | Some answerable questions get a clarifying question (G-20) | Never invent an answer; by design about a quarter of the answerable calibration questions score weak |
| A fixed Notion snapshot of the help articles | Live Notion sync | An edit reaches the agent only after re-export and re-ingest | Articles written in Notion, exported once to a fixed copy for CI and evals |
| A thin slice, the rest designed with triggers | Build everything partly | No operator screen, A2, A4 or live sync in v1 | One path working end to end in the time available |
| A stateless agent, state in Postgres | Sticky sessions with in-process state | A database read and a Redis lock on every turn | Either replica serves any turn; chat and voice share one session |
| Provider dependence, with a fallback writer | A second provider for every role | Embeddings and voice have no second provider | Every model is a swappable role in one config file |

All decisions and the departures from the standard approach: [docs/architecture.md](docs/architecture.md#key-decisions-and-trade-offs).

## What's next

All recommendations, not measured; each is measured against the R-01 baseline before it is kept.

- **Gate 3, a voice relay gate:** after a missed relay, force the next voice response to go to the agent, then return to natural mode; measured first ([Voice](docs/architecture.md#voice)).
- **RAG improvements,** in this order: a proper benchmark, chunking tuning, a reranker, a stronger embedding model ([comparison table](docs/rag-and-guardrails.md#improving-the-rag-pipeline)).
- **F18:** re-check a rejected claim once, or drop only the unsupported sentence, instead of replacing the whole reply (the cause of the three flaky golden cases).
- **F16:** the first search after a long idle can time out on its single embedding attempt; one longer deadline with one retry.
- **Staged scaling:** a second worker per container, then an admission limit sized from data and a cached verifier prompt, then state off the box, autoscaling, data retention and regions ([docs/production.md](docs/production.md#scaling-in-stages)).
- **Notion sync:** a source connector that would plug into any Notion knowledge base, with incremental sync, a policy drift check, recalibration and a golden run before publishing.

## Run locally

Needs Docker with Compose v2, Python 3 and provider keys (Anthropic, OpenAI, LangSmith); every variable is in [`.env.example`](.env.example).

```sh
python3 scripts/keys.py set       # paste the provider keys at a hidden prompt (writes .env, mode 600)
python3 scripts/keys.py gen       # internal tokens, passwords, database URLs and the access code
docker compose up -d --build      # migrations run first, then every service waits for healthy dependencies
docker compose run --rm seed_core
docker compose run --rm ingest_knowledge
# open http://localhost:3000 and enter the access code
```

The healthy-stack checklist, reseeding, several stacks on one machine and local CI: [docs/production.md](docs/production.md#run-it-locally-in-full).

## Repository map

| Path | Holds |
|---|---|
| `services/agent` | The agent service: ingress, the `create_agent` loop and middleware, gates, tools, voice routes, SSE |
| `services/core` | Identity, accounts, refund rules, actions, tickets, audit, seeds |
| `services/knowledge` | Ingest (parse, sanitize, chunk, embed), hybrid search, Gate 1, calibration in `config/` |
| `packages/contracts` | The typed wire contract: Pydantic models, limits, redaction, and the generated TypeScript types |
| `apps/web` | Next.js app: landing, console (chat, voice dock, cards), observability drawer; its design brief and tokens (`PRODUCT.md`, `DESIGN.md`) |
| [`data/`](data) | `policy.yaml` (rules), `models.yaml` (model registry), `articles/` (help snapshot), `seeds/` (personas, accounts, charges) |
| [`evals/`](evals) | Golden and retrieval sets, code graders, the runner and the live smoke |
| `infra/`, `compose.yaml` | Container build files, Postgres init, the edge config (`infra/caddy/Caddyfile`), the stack definition |
| `scripts/` | Key helper, local CI, migrate, live smoke, guards (descriptors, import guard, README showcase), deploy |
| `tests/` | Repo-level tests: policy facts in articles, cross-service routes, the required sections of the README and `docs/` |
| [`docs/`](docs) | [scope](docs/scope.md), [architecture](docs/architecture.md), [RAG and guardrails](docs/rag-and-guardrails.md), [evaluation](docs/evaluation.md), [production](docs/production.md), [showcase index](docs/showcase.md) |
| [`build-log/reports/`](build-log/reports) | Four published build reports |

## Notes

- **Method:** I built this in releases with one branch and one pull request per story (more than 90 merged). Each PR was reviewed by a second, different model, and every change to prompts, gates, models or wiring needed real-model proof before merge. Each decision was recorded in a private decision log; these docs state its reason in plain words, and the planning documents are available on request.
- **AI assistance:** the code was written with AI coding agents under that process; I made the product, scope and design decisions, and every claim in this README and in `docs/` was checked against the code or a run report.
- **Stack versions:** Next.js 16.4 and React 19.3, Tailwind, shadcn/ui on Base UI, Zustand; Python 3.12+ with FastAPI and LangChain `create_agent`; Postgres 17 with pgvector; Redis; Caddy.
