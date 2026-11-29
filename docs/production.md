# Production readiness

How the system behaves under load and failure, how fresh and secure it is, how it would scale, what is designed but not built, and how it is deployed and run. Back to the [README](../README.md). Views: [system context](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#system-context) and [frontend and API](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#frontend-and-api).

Labels: **measured** (read from a run), **derived** (computed from measured demand and a documented or coded limit), **estimate** (a projection of something not built or not run), **code fact** (a setting in the code, not a result), **recommendation** (a plan, not measured).

The five dimensions: [scale](#scale), [latency and cost](#latency-and-cost), [reliability](#reliability), [freshness](#freshness), [security and audit](#security-and-audit).

## Scale

Two identical agent replicas behind Caddy (round robin, health check on `/api/readyz` every 5 s, retry on the other replica). Nothing autoscales today: two fixed agent replicas and one knowledge process on one box.

## Capacity per component

**Conditions for every capacity number:** a laptop (MacBook M4 Pro, Docker at 9 CPUs and 7.65 GiB), linux/amd64 images emulated on arm64, provider calls replayed by a mock at real recorded latency, six public policy questions (no verification, actions or voice), closed loop, 90 s steps. Never a VM number.

| Part | Ceiling | Label |
|---|---|---|
| One agent replica (one uvicorn process) | About 11 turns/s (11.5 alone at 100 users, 0 errors, 91% of a core) | Measured |
| Two agent replicas | About 22 turns/s, 200 concurrent conversations, 0 errors; p95 8.1 s; about 70 to 75 turns in flight per replica (valid at today's 6 s turn) | Measured |
| One replica to two | 2x clean capacity, 11.5 to 22.9 turns/s | Measured |
| Knowledge service (one process) | Saturates at the same point, about 23 to 24 turns/s (98% of a core at 22.9 turns/s) | Derived (weak): never isolated |
| Anthropic, this account's Scale tier | About 30 turns/s (about 1,840 per minute), bound by the Haiku verifier's about 5,400 uncached input tokens per turn | Derived: computed, never tested; assumes quota is the only provider limit |
| Anthropic at lower tiers | Build about 15, Start about 6 turns/s | Derived |
| Next provider bounds | Sonnet requests 108, OpenAI embeddings 83 turns/s | Derived |
| Per-IP limit (60 turns per hour) | 22 turns/s needs at least 1,320 distinct client IPs | Derived |

- **The first wall was the system's own CPU,** not the provider: each replica is a single process, and knowledge saturates at the same point.
- **Past the limit:** at 300 users, 210 turns failed (9.6%); at 400, 1,445 (53.8%). They show as INTERNAL errors from a 2 s checkpointer-pool timeout (each replica has two Postgres pools of 4, app and checkpointer, plus a pool of 2 for the turn-event writer, code facts). Most failed turns had already made all three model calls. Clean load shedding is designed, not built.
- **The designed admission limit (8 per replica) would cap a replica near 1.4 turns/s, about 8 times below the measured 11** (derived; assumes the limit is held for the whole turn). It must be sized from data before it is built.
- **Not measured:** core, verified flows, actions, tickets and voice capacity, and any ceiling for Postgres, Redis or Caddy. The planned VM (2 vCPU, 4 GB) will bind first, well below 22 turns/s, with no number yet (estimate, direction only).

## Scaling in stages

Only stage 0 is measured. The later stages are recommendations, each to be measured before and after.

| Stage | Change | Binds before | Binds after | Throughput | Label |
|---|---|---|---|---|---|
| 0. Today | 2 agent replicas, 1 knowledge process, 1 box | Single-process CPU in the agents (94% of a core) and, at the same point, knowledge (98%) | (now) | About 22 turns/s | Measured; the knowledge bind is derived (weak) |
| 1. Tune the box | A second uvicorn worker per container, for the agents and knowledge (agent replicas alone buy about nothing, because knowledge saturates too) | The system's own CPU | The provider's input-token limit | About 30 turns/s | Estimate: laptop only, assumes linear scaling per process, not run |
| 2. Protect the LLM budget | Size the admission limit from the data; cache the verifier's fixed prompt | Provider tier, about 30 | The next provider bound | At most about 69 turns/s; then embeddings 83 and Sonnet requests 108 | Estimate, upper bound: needs a prompt restructure, not built or tested. 83 and 108 are derived |
| 3. State off the box | Pooling and managed state | Not measured | Not measured | No number | Recommendation |
| 4. Horizontal autoscaling | Agent and knowledge processes on a platform | Not measured | Not measured | No number | Recommendation |
| 5. Data | Retention, partitioning, per-customer deletion | Not throughput | Not throughput | No number | Recommendation |
| 6. Regions | Multi-region | Not throughput | Not throughput | No number | Recommendation |

On a lower provider tier the order flips: at Build (about 15) or Start (about 6) the provider binds below the measured 22 turns/s (derived).

## Latency and cost

A model turn takes p50 3.3 s, p95 5.9 s (measured, eval rerun, n 141, server side, emulated images). On the real-model load layer: turn p50 5.2 s, p95 7.5 s, and about $0.007 per turn ($0.0068), measured on 20 real turns at concurrency 1 to 3. Each turn makes 3 model calls (2 Sonnet, 1 Haiku verifier) plus 1 embedding (measured). The held answer is the main latency cost a customer sees.

## Reliability

- One model retry after 0.5 s if it fits the budget; a 429, spend cap, auth or 400 error is not retried. On an Anthropic rate limit or outage the writer falls back to `gpt-5.4-mini` with the same tools and gates, and the drawer shows a fallback badge. If both fail: "Our assistant is having trouble right now, so I haven't changed anything."
- Tool retries: reads and prepare 1 retry, search 0, verify 0; a 4xx is an answer, never retried; a failed commit checks status by key before any retry. The same tool failing twice opens a ticket: "Our billing system didn't respond, so nothing was changed."
- A demo fault switch in the console ("Billing tool error on the next message", "Primary model rate limit (429) on the next message") proves both paths live; it is honoured only when `DEMO_FAULTS_ENABLED` is true, which `compose.yaml` sets by default; a public deploy should decide it explicitly. A real provider timeout is covered by unit tests and the per-attempt deadline, not shown live.
- A killed turn is swept and replays as a failed, retryable turn. Statelessness is built (state in Postgres, two replicas); the two-replica restart proof on the VM is not built.
- **Known issue F16:** the first knowledge search after a long idle can time out on its single embedding attempt (1.2 s, hard-coded in `search.py`; the `models.yaml` value is not read) and escalate; asking again works. The fix is designed (one longer embedding deadline with one retry for transient errors), not merged.

## Freshness

The 10 articles were written in a published Notion Help Center and exported once to `data/articles/*.md`; each file keeps its public `source_url` and `last_edited_time`, and citations link to the public pages. The snapshot carries no version. A Notion edit reaches the agent only after a re-export and re-ingest; unchanged articles cost no embedding call. Every search response carries `calibration_stale`. The production sync is designed, not built ([posture table](#production-posture)).

## Security and audit

| Rate limit (code facts, `packages/contracts/src/contracts/limits.py`) | Value |
|---|---|
| Turns per session | 10 per minute |
| Turns per IP | 60 per hour |
| New sessions per IP | 20 per hour |
| Voice calls (Realtime tokens) per IP | 3 per hour |
| Transcript posts per session | 120 per hour |
| Access-code attempts per IP | 10 per hour |

A refusal is a 429 with Retry-After and a banner with a countdown. Core and knowledge accept only scoped service tokens; the tools token has no commit scope. The audit table blocks UPDATE, DELETE and TRUNCATE, even for the table owner. LangSmith traces are masked. Provider spend caps are an owner action in the provider consoles, not code. There is no retention policy and no per-customer deletion yet: conversations stay in Postgres until deleted by hand.

## Optimization

Done versus planned, with the metric that would prove each. Everything not marked done is a recommendation, not measured.

- **Latency:** done: steps stream while the answer is held, and calls are clamped to the time left in the turn. Planned: a faster verifier model, a lighter retrieval step; measured by turn p50 and p95.
- **Cost:** done: prompt caching is on in the middleware. Planned: cache the verifier's fixed prompt (stage 2, an upper bound of about 69 turns/s, estimate), and model routing by turn type; measured by cost per turn. No semantic caching, on purpose (it could cross tiers or accounts).
- **Quality:** planned, in this order: benchmark Gate 1 properly, tune chunking (cheap, no query-time latency), then a reranker or an answerability check on the top chunks for the G-20 class (adds latency, not yet measured), and threshold calibration by target error rates on a train split; measured by pass^k, three-class F1 and hit rate@5. The full comparison: [Improving the RAG pipeline](rag-and-guardrails.md#improving-the-rag-pipeline).
- **Failure patterns:** F18 (re-check a rejected claim once, or drop only the unsupported sentence, instead of replacing the whole reply), measured by pass^3 and the Gate 2 rejection rate; F16 (the cold-start search timeout).
- Each change is measured against the R-01 (this release, v1.0) baseline (the [evals](evaluation.md#metrics) and the [load test](#capacity-per-component)) before it is kept.

## Deployment

The weakest line today. Images are built once in CI, pushed to GHCR and promoted by digest; the VM never builds, so it runs exactly what CI tested ([`scripts/deploy/DEPLOY.md`](../scripts/deploy/DEPLOY.md)). The release path was rehearsed (r-00), then release `r-01` (commit `4e2641a`) was deployed to a shared VM on 29 Nov 2026 at 19:58 UTC: https://quillstack-by-aarvingeorge.guildmaster.si. The VM also runs other workloads, so every service has a memory and CPU cap (4,864 MiB and 2.0 CPUs in total, `scripts/deploy/compose.release.yaml`). The deploy smoke passed on the live URL; idle use read on the VM was about 673 MiB.

### Run it locally in full

Prerequisites:

- Docker with Compose v2 (tested with 2.37).
- Python 3 (only for the key helper `scripts/keys.py`; standard library only) and, for the evals, `uv`.
- Provider keys: Anthropic, OpenAI and LangSmith. A Notion token is needed only to re-export the help articles; the exported articles are already in `data/articles`. Every variable is listed in [`.env.example`](../.env.example).

From a fresh clone:

```sh
# 1. Secrets. Each command asks at a hidden prompt; values are never printed or passed as arguments.
python3 scripts/keys.py set       # paste the provider keys (writes .env, mode 600)
python3 scripts/keys.py gen       # generate internal tokens, passwords, database URLs and the access code
python3 scripts/keys.py set DEMO_ACCESS_CODE   # optional: choose your own access code
python3 scripts/keys.py verify    # one read-only call per provider key

# 2. Build and start the stack. Migrations run first as one-shot jobs (core, knowledge, agent),
#    then every service waits for its dependencies to report healthy.
docker compose up -d --build
docker compose ps                 # wait until the long-running services show "healthy"

# 3. Seed the demo accounts and load the help articles (needs a real OPENAI_API_KEY for embeddings).
docker compose run --rm seed_core
docker compose run --rm ingest_knowledge     # safe to re-run; unchanged articles cost nothing

# 4. Open the app and enter the access code.
#    http://localhost:3000   (Caddy; EDGE_PORT in .env sets the host port, keep SITE_ORIGIN in step with it)
```

- **Healthy stack:** `postgres`, `redis`, `core`, `knowledge`, `agent_a`, `agent_b` and `web` show `healthy`, `caddy` is running (it has no health check), and the three `migrate_*` jobs show `Exited (0)`. Through Caddy, `/` and `/console` answer 200 and `/api/readyz` reads `ready` (it reads `degraded` until the articles are ingested).
- **After changing a migration:** `scripts/migrate.sh` rebuilds and reruns the three migrate jobs.
- **Reseed** (demo dates are relative to the seeding day, so data ages): `DEMO_RESEED=true docker compose run --rm seed_core python -m core.seeds --reseed`. It wipes the core tables except `audit_events`.
- **Several stacks on one machine:** give each its own `COMPOSE_PROJECT_NAME`, `EDGE_SUBNET` (with the same value in `FORWARDED_ALLOW_IPS`) and `EDGE_PORT` (with `SITE_ORIGIN=http://localhost:<EDGE_PORT>`) in `.env`.
- **Local development** adds `compose.override.yaml` automatically (source mounted, uvicorn reload). A VM deploy uses the released images by digest; see [`scripts/deploy/DEPLOY.md`](../scripts/deploy/DEPLOY.md).
- **Local checks:** `scripts/ci_local.sh` runs the CI checks (for example `scripts/ci_local.sh repo-tests`).

## Production posture

Built is the thin slice: one path end to end. The rows below are designed and not built, so each one has a trigger: the observation that would justify the work. "Designed in" points at the design records by id: the wire contract (07), the architecture (06), the scope (L1), or a decision, given here in plain words. The design documents themselves are not in this repository; they are available on request.

Built ticket posture: every ticket has a known requester, as described in [How it acts](architecture.md#how-it-acts). `create_ticket` is not offered to the model while the session is unverified.

| Item | Designed in | Trigger |
|---|---|---|
| Tickets for customers who cannot verify (forgotten PIN, lockout) | Decision: no ticket without a verified customer | A second identity path exists (email link or SSO sign-in), so such a ticket would have a requester the support team can follow up |
| Approvals UI (`/operator` page) | 07 s2.2 operator rows | A real approver queue exists, or a reviewer asks to see the operator step |
| Ops router and core operator endpoints (login, approvals, approve, reject, resolve, close), with the operator sign-in limit | 07 s3.5, s2.2 | Same as the approvals UI |
| A2 billing email change and step-up PIN | 07 s3.1 step-up, s3.3; L1 s5 A2 | Next build window after the Loom; needed before any account-takeover-sensitive action ships |
| A4 grace extension | L1 s5 A4; decision: build A4 only if the core was done in time | `FEATURE_A4` after a green build window |
| Notification preferences (act alone) | 07 s3.2 | Customers ask for preference changes in support volume |
| Live Notion sync: source connector for any Notion workspace, incremental sync by last edit time and content hash with deletes, weekly scheduler and Sync now, policy drift check against `policy.yaml`, re-embed only changed chunks, then Gate 1 recalibration and a golden regression run before publishing | 07 s16; decision: export the articles once now, live sync later | Articles change more than once a week, or a second author edits them |
| LangSmith detail tab and `/api/traces` proxy | 07 s2.2, s2.3 `TraceDetail`; decision: no LangSmith link in the product | The drawer needs per-run detail beyond the app's own SSE usage events |
| Drawer chunk proxy (`GET /api/chunks/{chunk_id}`) and knowledge `GET /v1/chunks/{chunk_id}` | 07 s2.2, s4.2 | The drawer needs to show the full text of a cited chunk (proposed) |
| LLM judge and model comparison matrix | 06 s19; decision: evaluation designed as its own component | Free-text cases the code graders cannot score, or a model switch decision |
| Mocked-model load test on the VM (the laptop run is done, see [Capacity per component](#capacity-per-component)) | 06 s14 | Before the live URL takes real traffic, to size the VM |
| Live public URL on the VM | Decision: deploy the CI-tested images by digest; `scripts/deploy/DEPLOY.md` | The VM is provided; the URL is shared only after provider spend caps are set |
| Provider spend caps (an owner action in the provider consoles) | Owner action; no code | Before the URL is shared |
| Mobile layouts | The cut order agreed before the build | Phone users in the audience |
| ElevenLabs voice orb | Decision: orb cut from this release | A reviewer or user asks for richer voice feedback; the bars meet the waveform requirement |
| Spoken verification (rule V, spike 18) | 07 s7.3 rule V, s14 row 18 | Spike 18 passes on real recordings; until then voice uses the verification card |
| Gate 2 re-ask (spike 2), and re-checking a rejected claim (F18) | 07 s6.4, s14 row 2; F18 | Golden evidence that a re-ask helps; pass^3 below the single-run rate because of Gate 2 rejections (today G-03, G-14, G-16) |
| First-token timeout (spike 5) | 07 s6.4, s14 row 5 | First-token stalls observed in real use (only the 10 s attempt cap exists today) |
| Cold-start search fix (F16): one longer embedding deadline with one retry for transient errors | 07 s4.1; F16 | Before the live URL is shared; needs a decision entry because it changes 07 s4.1 |
| Turn drop recovery UI | 07 s2.2, s8.1 | Dropped streams observed in real use |
| Page-refresh rehydrate (`GET /api/turns`, `GET /api/sessions/{sid}` snapshot) | 07 s2.2, s2.3 | Dropped streams or refreshes observed in real use (today a reopened session URL shows an empty thread) |
| Push-to-talk fallback | 06 s17; 07 s2.2 | Voice activity detection misfires in real rooms |
| Voice usage post (`/voice/usage`) | 06 s17; 07 s2.2 | Server-side voice metrics are needed |
| Admission semaphore (8 per replica, 503 BUSY); as designed it would cap a replica about 8 times below the measured 11 turns/s (derived) | 07 s9 last row | Before real traffic, sized from load data; today overload ends as INTERNAL errors |
| Horizontal autoscaling of agent and knowledge processes (nothing autoscales today) | 06 s14; scaling stage 4 | Sustained load near the per-process CPU wall, measured on the VM first |
| Worst-case timing arithmetic tests (07 s8.3) | 07 s8.3 | Before production traffic |
| Two-replica restart proof on the VM | 07 s8.3 | Before production traffic. Built: all session state is in Postgres and Compose runs two agent replicas |
| Reranker | 06 s14 | The gold chunk is outside the top 3 in more than 2 answerable test cases, or the G-20 class grows |
| Multi-document retrieval (query rewriting, GraphRAG) | 06 s14 | 3 or more golden cases that need two articles fail |
| Evaluator-optimizer loop | 06 s14 | A spike plus golden-set evidence that it helps |
| Sub-agents (supervisor with specialists) | 06 s11, s14 | More than about 15 tools, tool-selection errors above 5 percent in the golden set, or a new domain with conflicting instructions |
| Circuit breakers and a spend-cap flag | 06 s14 | Sustained provider errors |
| Gate 3: voice relay gate (switch `tool_choice` to `required` for one response after a missed relay, then back to `auto`) | [Voice](architecture.md#voice) | A benchmark shows the voice model skipping the agent on real questions |
| Voice sideband (server-side channel to the realtime call) | 06 s14 | Server-enforced voice caps, server-trusted telemetry, or detecting ungrounded realtime speech (the relay is a prompt rule today) |
| Conversation summarization | 06 s14 | Sessions near the 40-turn cap or about 80k input tokens |
| Chat turn resume beyond replay | 06 s14 | Dropped streams that replay does not cover (proposed) |
| Voice reconnect | 06 s14 | Voice calls dropping in real use (proposed) |
| In progress and Waiting on customer ticket stages | 06 s14; decision: four ticket stages in v1 | Support staff need to track work in flight (proposed) |
| SLA timers | 06 s14 | A response-time promise is made to customers (proposed) |
| App-level daily budget counter | 06 s14 | Provider spend caps alone are not enough (proposed) |
| Event log retention job | 06 s14 | The event tables grow beyond what the demo needs (proposed) |
| Data retention policy and per-customer deletion | Scaling stage 5 | Before any real customer data is stored |
| Approval withdrawal (customer withdraws a submitted approval) | 06 s14 | Customers ask to retract a request after submitting it (proposed) |
| Free-text PIN scanner (07 s11.1) is defence in depth; the secure card is the control. **Caught:** a 4-digit PIN typed or spoken next to a PIN word (also misspelled or joined: "pni", "pim", "pinn", "mypin", "pin#"), "code" near it, an account id right before or after it, or alone while a PIN is awaited; spoken, grouped and cardinal forms with fillers ("four eight, uh, two one"); Unicode digits and zero-width tricks. **Known misses:** crafted encodings (other-language number words, homophones such as "for eight to one", "48two1", hex, roman numerals) and rare natural forms: a PIN with no PIN word, no account id next to it and no awaited verification (including digits split across two messages with no announcing words), or a misspelling outside the listed set | Decisions: the secure card is the control; a number next to an account id counts as a PIN; 07 s11.1, s7.3 | Before real customer PINs exist: a core-side candidate check (every 4-digit candidate compared with the PIN HMAC, rate limited) |

Triggers marked (proposed) are this document's wording: the architecture record names the item as deferred but gives no trigger.

The pre-agreed cut order (06 s14: A4, the approvals button, the LangSmith detail tab, mobile layouts) was applied: all four are designed only.
