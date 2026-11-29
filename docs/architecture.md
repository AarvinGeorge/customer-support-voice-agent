# Architecture

How the system is built: its parts, what it knows, how it acts, what it remembers and how it coordinates, plus voice and the decisions behind it. Back to the [README](../README.md). Each section links to its view on [the architecture page](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY).

## The parts

View: [system context](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#system-context) and [frontend and API](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#frontend-and-api).

| Part | What it is | What it does |
|---|---|---|
| Browser (`apps/web`) | Next.js 16.4, React 19.3, Zustand, shadcn/ui on Base UI; holds no secret | Chat with the step trajectory, the voice dock (two-row bars), the drawer (metrics and panel) |
| OpenAI Realtime | The ears and mouth for voice | One tool, `ask_support_agent(question)`; the browser relays the call to `POST /api/sessions/{sid}/voice/ask` and returns `say` |
| Caddy | The only public service | TLS when `SITE_ADDRESS` is a real domain (plain http locally; no VM deploy has run); SSE unbuffered; `/` to the web container (Next.js server, no secret), `/api` round robin to `agent_a` and `agent_b`, with health checks |
| Agent service | FastAPI, stateless, replicas `agent_a` and `agent_b` | Ingress code (verification, confirmation), then the `create_agent` loop and middleware, then the SSE adapter and the `turn_events` writer; also the voice token mint, `voice/ask` and the transcript post |
| Core service | FastAPI, internal only | Identity (verify, claims in `session_claims`); accounts and billing reads; policy rules read from `data/policy.yaml`; actions (prepare, status, commit, submit, cancel); tickets and approvals; append-only `audit_events`; `GET /v1/me/context` (semantic and episodic memory) |
| Knowledge service | FastAPI, internal only | `POST /v1/search` (vector and full-text queries, RRF, top 5, Gate 1 verdict); `GET /v1/corpus`; the ingest CLI job; thresholds in `retrieval_calibration.json` |
| Postgres | `pgvector/pgvector:pg17`, one schema per service (`*_owner` and `*_app` roles) | No service reads another service's schema; agent, core and knowledge each connect with their own `*_app` role |
| Redis | Agent only | Rate-limit counters, `lock:turn:{session_id}` (60 s), voice call dedupe |

Designed, not built (the build is one thin path end to end), each with a row in [Production posture](production.md#production-posture): the chunk proxy, the voice usage post, the ops router (`/api/operator/*`), the trace proxy (`/api/traces/{trace_id}`), step-up, the notification preferences write, A2 billing email, A4, the operator endpoints, and knowledge `GET /v1/chunks/{chunk_id}`.

**Service tokens.** Core and knowledge accept only scoped tokens, one per caller:

| Token | Caller | Used by | Scope |
|---|---|---|---|
| `CORE_TOKEN_AGENT` | `agent_tools` | Tool wrappers, ingress verification, escalation | Reads, verify, prepare, tickets |
| `CORE_TOKEN_COMMIT` | `agent_commit` | `structured/confirm.py` only | Commit, submit, cancel, action status |
| `CORE_TOKEN_OPS` (designed, not built) | `ops` | The ops router only, with `X-Operator-Token` | Approvals, tickets |
| `KNOWLEDGE_TOKEN_AGENT` | `agent` | The `search_kb` wrapper (and the designed chunk proxy) | Search, `chunks.read` |

**Schemas.**

- `agent`: sessions, voice_sessions, turns, turn_events (trajectories), transcript_items, and the LangGraph checkpointer tables (working memory).
- `core`: accounts, users, charges, session_claims, verify_attempts, meta, pending_actions, action_history, tickets, ticket_events, idempotency, audit_events.
- `knowledge`: articles, chunks (`vector(1536)` with HNSW cosine, `tsvector` with GIN), ingest_runs.

**Outbound calls (egress network):** Anthropic (agent, `grounding_verifier`, `scope_classifier`); OpenAI (`agent_fallback`, embeddings, the Realtime client secret); LangSmith (traces).

**Networks:** `edge` = caddy, web, agents; `backend` (internal) = agents, core, knowledge, postgres, redis; `egress` = agents, knowledge.

### Five key choices

1. **Stateless agent.** Session state lives in Postgres keyed by session id, so either replica serves any turn.
2. **Rules in code, not prompts.** The model picks a tool; core decides whether the action is allowed. There is no commit tool.
3. **The PIN never enters the model's context in chat.** A masked card posts it straight to core.
4. **Internal networks.** Core, knowledge, Postgres and Redis have no public route; Caddy is the only public service.
5. **Models are configuration.** Every model is a role in [`data/models.yaml`](../data/models.yaml): Sonnet writes, Haiku runs the grounding verifier and the scope classifier, `gpt-5.4-mini` is the fallback writer, `text-embedding-3-small` embeds, and a Realtime model handles voice audio.

## What it knows

View: [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline).

The agent knows only the 10 help articles in `data/articles` (a Notion Help Center export) and, after verification, the customer's own account. Retrieval is a RAG pipeline: heading-aware chunks, hybrid vector and keyword search fused by RRF, then two gates. Gate 1 (code) decides whether the right documents were found; Gate 2 (a model advises, code decides) checks every claim in the draft. The full pipeline, the thresholds and where they came from, the Gate 1 story and the improvement plan are in [RAG and guardrails](rag-and-guardrails.md).

## How it acts

View: [core service](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#core-service).

Seven tools. Which ones the model can see depends on the verification level, and a call to a hidden tool is blocked in code.

| Tool | Visible at | Permission and blast radius | Failure handling |
|---|---|---|---|
| `search_kb` | V0 (unverified) and up | Read; tier set by code from the session claim | No retry; a failure escalates ("I won't guess") |
| `request_verification` | V0 and up | Shows the secure card; the PIN check itself is code in core | At most 1 per turn |
| `get_account_summary` | V1 (verified) and up | Read, own account only | 1 retry; a failure is "unknown", never "empty" |
| `list_tickets` | V1 and up | Read, own account only | Same |
| `prepare_refund` | V1 and up | Stores a pending action; moves no money | 1 retry, one accepted prepare per turn (a prepare core rejects does not count), idempotency key |
| `create_ticket` | V1 and up | Opens a ticket for the verified requester | Idempotency key; daily cap of 5 per account in core |
| `list_charges` | V2 (owner or billing admin) | Read billing; core re-checks the role | 1 retry |

- **Trust boundary:** no tool argument carries an account id, user id, role, tier, PIN or amount. Core resolves identity from the session claim, so after verification every tool is scoped to the verified account: the model has no argument that could name another account.
- **No commit tool.** A refund is prepared, read back, and committed only on a Confirm press or a strict yes in a later turn. The Confirm turn makes no model call.
- **The read-back is written by code:** core's template ("I can refund $96.00 for the charge on ... Shall I go ahead?"), so the model cannot paraphrase an amount. A pending action expires after 10 minutes (code fact), with a countdown on the card.
- **A strict yes:** a fixed grammar of affirmatives, no digits or hedges ("yes but make it $50" does not count), and only right after the read-back. In voice, the yes comes only from the customer's final transcript, never from the voice model's text.
- **The commit:** `structured/confirm.py` is the only code that holds the commit token. Core refuses a commit from the prepare turn, checks expiry and that the customer is still verified, re-runs the rules, allows one refund per charge (a unique index), and writes an append-only audit row.
- **Idempotent:** each tool call carries the key `{session_id}:{tool_call_id}` and core stores one reply per key, so a retried prepare or ticket never runs twice. A replayed commit never refunds twice.
- **Core's refund rules** (`services/core/src/core/rules/refund.py`, values from `data/policy.yaml`): billing role first, then Free, trialing, past due, already refunded, not collected, then the tier. Pro is automatic within 14 days, up to $150 and once in 90 days; Business needs approval within 30 days; Enterprise goes to a person. A decline quotes the policy reference.
- **Every ticket has a known requester.** Core takes the user and account from the session's verified claim, never from the request body, refuses anything else with `403 REQUESTER_UNKNOWN`, and a database CHECK backs it. When an escalation is needed before the customer has verified, the agent holds it, shows the card ("To open a ticket for our team, I need to know who you are first."), and opens the ticket once the card verifies them. A locked-out customer gets a fixed line pointing to the "How to reach support" article section, and no ticket. `create_ticket` is not offered to the model while the session is unverified.
- **Truthful escalation:** the reply is composed after the ticket result is known, so "opened", "failed" and "not attempted" are distinct (PR #87). An earlier reply said no ticket was opened while one existed; the cause was fixed, not the wording.
- **No Gate 1 row on a refund turn, and that is correct:** the model did not search on that turn.

## What it remembers

View: [state and memory](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#state-and-memory).

| Memory type | What it is here | Where | Status |
|---|---|---|---|
| Working | The conversation thread and LangGraph checkpoints (`thread_id` = session id), plus `SupportState` (verified flag, cached claims and account context, pending action, weak streak) | Postgres `agent` schema | Built; shared by chat and voice through one session id |
| Semantic | Account facts: plan, role, contract status, seats (charges are read on demand by `list_charges`) | Core (`GET /v1/me/context`), read at verification and refreshed at the start of every verified turn; the checkpoint holds only a cached copy | Built, as lookups; core stays the authority |
| Episodic | What happened before, at account level: committed actions, open tickets, a live pending action | Core records | Built (account level). Not built: earlier conversations, closed tickets |
| Procedural | How to behave | A fixed prompt, `data/policy.yaml` and the escalation rules, in git | Deliberately not learned in v1 |

- **Not memory:** Redis holds the per-conversation turn lock, rate-limit counters and voice call keys. `agent.turn_events` is the event log behind the drawer.
- **Gaps:** memory is per session, not per customer; a new session starts blank (account records in core still reappear after verification). Reopening an old session URL shows an empty thread. There is no retention policy and no per-customer deletion yet.
- **Across text and voice:** chat to voice is proven live (S2); voice to chat is proven by unit tests.

## How it coordinates

View: [agent internals](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#agent-internals) and [turn sequence](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#turn-sequence).

- **One agent:** a LangChain `create_agent` loop with the seven tools, plus code around it: ingress (routing, verification, confirmation) and middleware in a fixed order (router, model-call limit, tool visibility, fallback, retry, deadline, prompt caching, Gate 2, and a tool guard on every tool call).
- **Hard limits (code facts):** 6 model calls or the turn deadline (45 s chat, 20 s voice) end the turn with a fixed line and a ticket; the loop stops 3 s early so the ticket always fits. After 8 tool calls (3 searches) the model gets no more and must wrap up. A 40-turn cap per session gives a fixed line and no ticket.
- **Many turns per replica:** each replica is one async process; a turn spends most of its time waiting on models and services, so one process runs many turns at once. The Redis lock serialises turns within one conversation only, so different customers never block each other.
- **Streaming:** chat is SSE (one POST per turn). Each step streams live as it starts and finishes; the answer text is held until Gate 2 passes, then sent in 40-character pieces with no delay. There are no WebSockets.

### Why one agent, not many

Everything an agent needs here is a tool call (read the account, search help, prepare an action). A second agent would add a hand-off where context can be lost, a second prompt to keep consistent, more latency per turn (voice makes that visible), and a place for safety rules to leak out of code. One loop gives one trajectory per turn, so the drawer, the trace and the golden graders each read one record.

**Trigger for multi-agent:** more than about 15 tools, tool-selection errors above 5 percent in the golden set, or a new domain with conflicting instructions. The tools are already grouped by domain, so the split would be cheap. Other patterns are decided one by one: routing is code, the grounding check is an evaluator on a small model, human approval is used for Business refunds, and an evaluator-optimizer retry loop is deferred.

## Voice

View: [voice path](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#voice-path).

- **One brain:** OpenAI Realtime is the ears and mouth. It relays every customer question through one tool, `ask_support_agent`, to its own route, `POST /api/sessions/{sid}/voice/ask`, which runs the same agent code as chat in voice mode: same tools, Gate 1, Gate 2, memory and lock.
- **Audio goes straight from the browser to OpenAI** over WebRTC, using a short-lived client secret the agent mints, so the browser never holds the API key. The server sets the voice prompt and its one tool when it mints. The browser could still send a session update after that; this is accepted, because it changes only that customer's own call and core still decides identity, policy and money. Voice calls are limited to 3 per hour per IP; a voice session lasts at most 600 s (code facts).
- **Waveform:** a two-row live bar visualizer (Agent and You), live transcripts and state labels ("Go ahead, I'm listening.", "Checking with the support agent."). The orb was designed and cut: the bars already meet the waveform requirement.
- **Interruption:** when the customer talks over the agent, the agent's audio stops at once, the transcript freezes at what was actually heard ("Audio stopped here. The full answer stays in text."), and the next request tells the agent it was interrupted. Proven in one live run on the `ddebd31` images.
- **Verification in voice uses the card,** never a spoken PIN; spoken verification is designed, not built. A PIN-like number in a voice question or transcript is redacted (the turn is not refused, as it is in chat).
- **Speakable ids:** the agent says "invoice ending zero four one two" and dates in words, and cites its answer from the shared session memory.
- **Known problem: the relay is a prompt rule, not enforced in code.**
  - **The problem:** `tool_choice` is `auto` (the voice model decides whether to call the agent). It is `auto` so the voice model can say "hello", "thanks" and "one moment" itself, which keeps the call natural. The cost: on any turn the voice model could skip the agent and answer from its own general knowledge, unchecked by Gate 1 and Gate 2.
  - **What limits the damage today:** the voice prompt holds no policy facts; the model sees only this caller's own conversation, including answers the agent already gave; its only tool is the relay to the agent. So a skipped relay can produce unchecked words, never an action or another customer's data.
  - **The record:** the browser posts the transcript of what was said after each item finishes, best effort: a dropped call or closed tab can lose the last items, so it is a record, not a guarantee.
  - **Evidence:** not measured. Nothing counts skipped relays yet.
  - **Proposed fix, Gate 3, a relay gate (designed, not built, owner design):** after each voice turn, code checks whether a customer question reached the agent. On a missed relay, code switches `tool_choice` to `required` for the next response only, so the question must go to the agent, then switches back to `auto`. OpenAI documents `tool_choice` on `response.create` as applying to that response only; developer forum reports (community.openai.com) say `required` set for a whole session can loop. Reading the answer word for word stays a prompt rule; Gate 3 does not enforce it. The check would run in the browser, so it guards against the model, not a tampered client.
  - **Its trade-off:** the call stays natural, but the check reacts after a miss, so the first skipped answer has already been spoken. The benchmark below sets how many misses trigger the switch.
  - **How it will be measured first:** about 30 scripted voice turns (tempting policy questions and plain greetings), run 3 times with and without Gate 3, counting the relay rate on real questions, the word-for-word rate (spoken transcript against the agent's checked text) and the added latency. Weak spots: [RAG and guardrails](rag-and-guardrails.md#weak-spots-stated-plainly).
- No voice latency was measured.

## Key decisions and trade-offs

| Decision | Alternative rejected | Cost accepted | Why |
|---|---|---|---|
| Hold the answer until Gate 2 passes; stream only the steps | Stream tokens as the model writes | A few seconds of "checking"; time to first token equals end-to-end on answer turns | A customer never sees a sentence that a later check withdraws |
| Ask rather than guess: weak retrieval gets one clarifying question, then a ticket | Answer on any match | Some answerable questions get a clarifying question (G-20) | Never invent an answer; by design about a quarter of the answerable calibration questions score weak |
| Gate 1 is a cosine threshold with provisional thresholds | An answerability classifier or a reranker now | Near-miss and answerable questions overlap in score | Safe for v1.0; the gate also scores the customer's own words |
| Gate 2 on every draft | Check only drafts that look risky | One more small-model call per turn | Every model-written draft is checked, not only flagged ones |
| A model judges meaning; code keeps only the fail-closed floor | Regex or keyword rules deciding meaning | Depends on the verifier model | An empty claim list needs a stated reason; no regex decides meaning |
| A fixed Notion snapshot | Live Notion sync | An edit reaches the agent only after re-export and re-ingest | Articles written in Notion, exported once to a fixed copy for CI and evals |
| A thin slice, the rest designed with triggers | Build everything partly | No operator screen, A2, A4 or live sync in v1 | One path working end to end in the time available |
| A stateless agent, state in Postgres | Sticky sessions with in-process state | A database read and a Redis lock on every turn | Either replica serves any turn; chat and voice share one session |
| One agent, not many | A supervisor with specialists | Will need a split past the trigger | The split trigger is in [How it coordinates](#why-one-agent-not-many) |
| Voice relays every question to the agent | Let the voice model answer simple questions | The relay is a prompt rule, not enforced | The agent decides scope, policy and identity, as in chat |
| Two-row bars for the waveform | The ElevenLabs orb | A plainer visual | The live bars already meet the waveform requirement |
| Every ticket needs a verified requester | Anonymous tickets | A customer who cannot verify gets a "how to reach support" line | The support team must know who to follow up with |
| One identity per conversation | Re-verify as anyone | Holds only for the 120-minute claim | A different account needs a new conversation; the expiry gap is accepted for v1 |
| Provider dependence, with a fallback writer | A second provider for every role | Embeddings and voice have no second provider | Every model is a swappable role in one config file |
| Code graders only in the golden set | An LLM judge in v1 | Free-text quality is not scored | Planned in the [posture table](production.md#production-posture) |
| CI on GitHub Actions with a local backup gate | Actions only | Two places that must agree (one script runs both) | One script, so local and CI cannot drift; the local gate is a backup |
| Images built once in CI, promoted by digest | Build on the VM | A registry and a release step | The deployed image is exactly the one CI tested |

## Departures from the standard approach

- **Real refunds inside code limits,** not eligibility answers only. The brief asks for an action, so the rules are code on the execution path; prompting is not enforcement.
- **Hybrid search kept, reranker deferred** until a measured need ([posture table](production.md#production-posture) trigger).
- **A similarity threshold is not enough alone,** so Gate 2 checks every claim after the model writes.
- **No request queue for live chat and voice:** a queued turn would miss its deadline. Admission control is the designed alternative (not built).
- **No semantic caching:** a cached answer could cross plan tiers or accounts.
- **Voice added** as a full channel on the same agent, which the usual layering does not cover.
