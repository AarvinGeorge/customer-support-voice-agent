# Customer support agent: streaming chat and live voice, grounded answers, code-enforced actions

A customer support agent for a fictional B2B SaaS company. A customer can chat (streamed over SSE) or talk (live voice) with one agent. The agent verifies who the customer is, answers only from the company's help articles, and takes mock account actions such as refunds under rules held in code, not in the prompt. An answer from the help articles must pass a retrieval confidence check (Gate 1), and every draft the model writes must pass a claim-by-claim grounding check (Gate 2) before it is shown. Chat and voice call the same stateless agent service, so tools, guardrails and session memory are identical in both. An in-app drawer shows what happened on each turn.

**Status (29 Nov 2026):** R-01 v1.0 runs locally on the images CI built and tested from `main`. The live URL is pending: the deploy path ([`scripts/deploy/DEPLOY.md`](scripts/deploy/DEPLOY.md)) is rehearsed, not live. Loom walkthrough: link added when recorded.

| Headline result | Label and conditions |
|---|---|
| **pass^3: 16 of 20 golden cases pass in all three runs (0.80)** | Measured. 95% interval 0.58 to 0.92; scripted customers, graded by code, 3 runs, emulated images, provisional thresholds |
| **Gate 1 let 0 of 11 unanswerable queries through to an answer** | Measured. n 11, 95% upper bound 0.26; search endpoint at k = 8, not the turn path |
| **About 22 turns/s on two agent replicas, 200 concurrent conversations, 0 errors** | Measured on a laptop against a mocked model; never a VM number |
| **About $0.007 per turn** | Measured on 20 real-model turns, concurrency 1 to 3 |

Labels used throughout: **measured** (read from a run), **derived** (computed from measured demand and a documented or coded limit), **estimate** (a projection of something not built or not run), **code fact** (a setting in the code, not a result), **recommendation** (a plan, not measured).

**Look first:** the [two gates](#know-retrieval-chunking-and-the-two-gates), the [guardrails table](#guardrails-at-a-glance), the [evals and their failures](#evals), and the first live smoke report ([`build-log/reports/live-smoke-first-run.md`](build-log/reports/live-smoke-first-run.md)). Longer reports (the final browser pass, the Gate 1 root-cause analysis, the benchmark baseline, the load test) are available on request.

## Contents

- [Try it](#try-it)
- [Scope and assumptions](#scope-and-assumptions)
- [What it does](#what-it-does)
- [Architecture](#architecture): know, act, remember, coordinate, guardrails, voice
- [Key decisions and trade-offs](#key-decisions-and-trade-offs)
- [Evaluation, testing and observability](#evaluation-testing-and-observability)
- [Production readiness](#production-readiness)
- [Optimization](#optimization)
- [Production posture](#production-posture): designed, not built, each with its trigger
- [Run it locally](#run-it-locally)
- [Repository map](#repository-map)
- [Notes](#notes)
- [Showcase index](#showcase-index)

## Try it

- **Live URL:** pending. A reviewer needs the access code, which is sent with the submission. Locally, set your own with `python3 scripts/keys.py set DEMO_ACCESS_CODE` (see [Run it locally](#run-it-locally)).
- **Two journeys, one system (D-076):**
  - **Start** on a persona row opens a new conversation and pre-fills that persona's account ID in the verification card. It does not sign anyone in: the top bar says "Not verified" until the PIN is checked.
  - **Start a conversation** opens a new conversation with an empty card.
- **The card on the first message (D-074):** on the first customer message of an unverified session, code offers the verification card under the answer, whatever the question (unless that turn already asked for the card, or verification is locked). The model only phrases the reply. The card does not block: the customer can keep asking help questions.
- **One identity per conversation (D-075):** once verified, a conversation cannot be re-verified as a different person. Caveat (D-080, accepted for v1): after the verification claim expires (120 minutes, code fact) a different account can bind in the same session.
- **The PINs on the landing page are demo data,** shown on purpose. Core stores only a keyed hash of each PIN.

| Persona | Role, plan, account state | The rule it exercises |
|---|---|---|
| Natasha Romanoff | Billing admin, Pro, active | Refund allowed inside the Pro limits (S1); chat to voice in one session (S2); fault injection (S5) |
| Peter Parker | Member, Business, active | A member asks for a refund: declined, with the role policy quoted (S3) |
| Tony Stark | Owner, Business, same account as Peter | The owner asks for a refund: it becomes a "Pending approval" ticket for staff (S3) |
| Steve Rogers | Owner, Free, active | Off-topic, not in the docs, or a weak match (S4) |
| Reed Richards | Owner, Pro, trialing | Refund during a trial: nothing was charged |
| Sue Storm | Billing admin, Pro, past due | Refund with an overdue invoice: declined, billing follows up |
| Stephen Strange | Owner, Enterprise, active | Enterprise refunds are decided by a person: hand-off |
| Wanda Maximoff | Owner, Pro, active | The Pro limits: a late charge, one over $150, an old one, a failed one |
| Carol Danvers | Owner, Pro, active | A charge already refunded, or a second refund inside 90 days |

Personas are data, not workflows (`data/seeds/personas.yaml`): every persona goes through the same code path.

## Scope and assumptions

**The scenario.** Quillstack is a fictional B2B SaaS (team docs software) with Free, Pro, Business and Enterprise plans (D-013). I chose B2B because the right answer depends on the plan, the customer's role and the account status: an owner or billing admin may refund and a member may not; a Pro refund inside the limits is automatic, a Business refund needs staff approval, an Enterprise refund is decided by a person. That gives the agent real rules to apply, not one generic policy.

**Scoping questions, answered:**

- **Who and what problem:** a customer of a B2B SaaS with a billing, login or how-to question, or a refund to request.
- **Outcome to improve:** correct, cited answers and safe self-service actions, with a ticket when the agent cannot help.
- **What the AI handles:** understanding the question, choosing tools, writing the answer. Code handles identity, confidence routing, claim checking and every action.
- **How much agency (the agency ladder):**

| Risk | What the agent may do | How code keeps control |
|---|---|---|
| Read public help | Answer directly, with citations | Gate 1 and Gate 2 on every answer |
| Read the customer's account | Only after verification | Tools are hidden until verified; billing tools need a billing role |
| Move money | Prepare only | Core's rules decide; commit only on an explicit yes in a later turn |
| Unsure or out of policy | Ask once, then escalate | Fixed lines and a ticket for a known requester |

Tier and role move an action between rows: the same refund request is allowed for Natasha (billing admin, Pro), sent for approval for Tony (owner, Business) and declined for Peter (member).

**Assumptions:**

- **Data:** 10 help articles in one fixed snapshot (`data/articles`), and one policy file (`data/policy.yaml`) that the rules and the articles must agree with.
- **Inputs:** natural-language questions, error codes (for example `E-SSO-401`), account IDs, charge endings, spoken questions.
- **Operating constraints:** a turn deadline of 45 s in chat and 20 s in voice (code facts); per-turn model and tool limits; cost per turn visible in the drawer.
- **Risk of actions:** lookups are safe; refunds are risky, so they go through prepare, read-back and commit.

**What is real, mocked or not built.** Refunds and tickets are mocked (no payment processor; seeded charges live in Postgres) but built as if real: rules in code, prepare then commit, idempotency keys, an append-only audit log. The build is a thin slice (D-035): one path end to end, and everything else is [designed, not built](#production-posture), each item with a trigger.

## What it does

| Scenario | What the customer does | What the agent does | Rule enforced in code | Brief requirement |
|---|---|---|---|---|
| S1 | Natasha asks to refund a duplicate $96 charge | Asks for the card, lists charges, prepares the refund, reads back core's offer, commits on her Confirm | Billing role, Pro window and cap, commit only on a later yes | R2, R3 |
| S2 | Natasha switches to voice in the same session and asks a follow-up | Knows she is verified and the refund went through; speaks "invoice ending zero four one two"; stops when interrupted | Same agent, gates and memory as chat | R1, R4 |
| S3 | Peter, then Tony, ask for a Business refund | Declines Peter with the role policy quoted; Tony's becomes a Pending approval ticket after his yes | Role rule; Business needs approval | R3 |
| S4 | Steve asks an off-topic question, one the docs do not cover, and a vague one | Fixed polite decline; an escalation ("Our help articles don't cover that."), with the ticket opened once he verifies (D-070); one clarifying question | Gate 1 verdicts and the scope classifier | R2 |
| S5 | A billing-tool fault, then a primary-model rate limit (demo fault switch) | "Nothing was changed" and a ticket; the answer from the fallback model with a badge | Tool retry table, model fallback | R4 |

- **Streaming:** chat is SSE (one POST per turn, `text/event-stream` back). Each step streams live as it starts and finishes ("Searching help articles...", "Checking your account", "Preparing your refund"). Voice is WebRTC to OpenAI Realtime plus a relay endpoint. There are no WebSockets.
- **The held answer (D-090):** the answer text is held until Gate 2 passes, then sent in 40-character pieces with no delay. In chat, no unchecked claim is ever shown and then retracted. The cost: a few seconds of "checking" before text appears.

## Architecture

### At a glance

```
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│ BROWSER  apps/web (Next.js 16.4, React 19.3, Zustand, shadcn/ui on Base UI); holds no secret   │
│ Chat + step trajectory   |   Voice dock (two-row bars)     |   Drawer (metrics + panel)        │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
   │ HTTPS + SSE, same origin          │ WebRTC audio (client secret minted by the agent)
   │ qs_access cookie on /api/*        ▼
   │                          ┌──────────────────────────────────────────────────────────────────┐
   │                          │ OPENAI REALTIME (ears and mouth)                                 │
   │                          │ one tool: ask_support_agent(question). The browser relays the    │
   │                          │ call to POST /api/sessions/{sid}/voice/ask and returns `say`.    │
   │                          └──────────────────────────────────────────────────────────────────┘
   ▼
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│ CADDY  the only public service; TLS on a real domain; SSE unbuffered; round robin, health      │
│ "/" -> web container (Next.js server, no secret)        "/api" -> agent_a, agent_b             │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
   ▼ /api
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│ AGENT SERVICE  FastAPI, stateless, replicas agent_a + agent_b                    COORDINATE    │
│ ingress code (verification, confirmation) -> create_agent loop + middleware                    │
│   -> SSE adapter -> turn_events writer                                                         │
│ also: voice token mint, voice/ask, transcript post; [D] chunk proxy, [D] voice usage post      │
│ [D] ops router (/api/operator/*), [D] trace proxy (/api/traces/{trace_id}), [D] step-up        │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
│ CORE_TOKEN_AGENT         │ CORE_TOKEN_COMMIT        │ [D] CORE_TOKEN_OPS  │ KNOWLEDGE_TOKEN_AGENT
│ caller agent_tools       │ caller agent_commit      │ caller ops          │ caller agent
│ tool wrappers, ingress   │ structured/confirm.py    │ ops router only     │ search_kb wrapper,
│ verification, escalation │ only: commit, submit,    │ + X-Operator-Token  │ [D] chunk proxy
│ code: reads, verify,     │ cancel, action status    │ approvals, tickets  │ search, chunks.read
│ prepare, tickets         │                          │                     │
▼                          ▼                          ▼                     ▼
┌──────────────────────────────────────────────────────────┐  ┌──────────────────────────────────┐
│ CORE SERVICE  FastAPI, internal only               ACT   │  │ KNOWLEDGE SERVICE          KNOW  │
│ identity: verify, claims (session_claims)                │  │ FastAPI, internal only           │
│ accounts + billing reads; [D] notification prefs write   │  │ POST /v1/search: vector and      │
│ policy rules read from data/policy.yaml                  │  │   full-text queries, RRF, top 5, │
│ actions: prepare, status, commit, submit, cancel         │  │   Gate 1 verdict                 │
│   ([D] A2 billing email, [D] A4)                         │  │ [D] GET /v1/chunks/{chunk_id}    │
│ tickets + approvals ([D] operator endpoints)             │  │ GET /v1/corpus                   │
│ audit_events, append-only                                │  │ ingest CLI job; thresholds in    │
│ GET /v1/me/context (semantic + episodic memory)          │  │   retrieval_calibration.json     │
└──────────────────────────────────────────────────────────┘  └──────────────────────────────────┘
   ▼ agent, core and knowledge each reach Postgres with their own *_app role
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│ POSTGRES  pgvector/pgvector:pg17. One schema per service (*_owner and *_app roles);            │
│           no service reads another service's schema                                            │
│ agent:     sessions, voice_sessions, turns, turn_events (trajectories), transcript_items,      │
│            LangGraph checkpointer tables (working memory)                       REMEMBER       │
│ core:      accounts, users, charges, session_claims, verify_attempts, meta,                    │
│            pending_actions, action_history, tickets, ticket_events, idempotency,               │
│            audit_events                                                                        │
│ knowledge: articles, chunks (vector(1536) + HNSW cosine, tsvector + GIN), ingest_runs          │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
 REDIS (agent only): rate limit counters | lock:turn:{session_id}, 60 s | voice call dedupe
 OUTBOUND (egress network): Anthropic (agent, grounding_verifier, scope_classifier) |
   OpenAI (agent_fallback, embeddings, Realtime client secret) | LangSmith (traces)
 NETWORKS: edge = caddy, web, agents | backend (internal) = agents, core, knowledge,
   postgres, redis | egress = agents, knowledge
```

`[D]` marks parts that are designed, not built (D-035); each has a row in [Production posture](#production-posture). The voice orb was cut (D-086): the two-row live bar visualizer meets the waveform requirement. The help articles were written in a Notion Help Center and exported once; there is no live Notion sync.

Five key choices behind the diagram:

1. **Stateless agent.** Session state lives in Postgres keyed by session id, so either replica serves any turn (D-002).
2. **Rules in code, not prompts.** The model picks a tool; core decides whether the action is allowed. There is no commit tool.
3. **The PIN never enters the model's context in chat.** A masked card posts it straight to core.
4. **Internal networks.** Core, knowledge, Postgres and Redis have no public route; Caddy is the only public service.
5. **Models are configuration.** Every model is a role in [`data/models.yaml`](data/models.yaml) (D-024): Sonnet writes, Haiku runs the grounding verifier and the scope classifier, `gpt-5.4-mini` is the fallback writer, `text-embedding-3-small` embeds, and a Realtime model handles voice audio.

### Know: retrieval, chunking and the two gates

#### 3.2 Chunking choices and why
Chunks follow the help articles' own structure instead of a fixed window. The chunker (`services/knowledge/src/knowledge/ingest/chunker.py`) works in this order:

- Split by heading: the intro, each H2 body and each H3 section become candidate chunks. A section is one idea an agent can quote, so a citation points at one section (with its source link), not at a slice that starts mid-sentence.
- Merge small sections, within limits. A section under 50 tokens joins the previous section only if both sit under the same H2 and apply to the same tiers; with no previous section it joins the next one. It never merges across two H2 sections or across tiers. Most articles are flat lists of H2 sections, so most small sections stay on their own (for example `refund-policy#free-plan`, 14 tokens, a heading with one short line).
- Aim for chunks of 150 to 400 tokens; any section up to 500 tokens is kept whole. Split only a section over 500 tokens, at paragraph or list boundaries and up to 400 tokens; one block over 500 tokens fails the ingest instead of being cut. No overlap between chunks.
- Add a short context header to the embedded text (article path, the tiers the section applies to, updated date), so a chunk that says "Step 3" still knows which article it belongs to. The header is not counted in the body size.
- Tokens are counted with the cl100k_base encoding. Chunk ids are deterministic, so a re-ingest of an unchanged article changes nothing.

Why 150 to 400: below about 150 tokens a chunk often lacks the condition that makes a rule apply (a tier, a day limit); above 400 one chunk covers several rules and the embedding blurs them. The range is a target, not a padding rule.

What the chunker produced from the 10 articles in `data/articles` (body tokens, code facts): on the first run (27 Nov 2026, commit `7840195`), 81 chunks, smallest 14 tokens, median 69, largest 203 tokens; 5 in the 150 to 400 band, 76 under 150, none over 400. After the D-070 article edits, a recount at `305c863` gives 81 chunks, smallest 14, median 69, largest 201; 6 in the band, 75 under 150, 13 under 50, none over 400. So most chunks sit below the target: the articles are short and written one rule per section, and the chunker keeps a section whole rather than gluing unrelated sections together. The effect is precise citations; the cost is that a question needing two rules retrieves two chunks. The Gate 1 thresholds are computed on these chunks (D-052, D-053). Recommendation (not measured): merge sections up to the band, and test it if the golden set shows answers missing a neighbouring rule.

#### Hybrid search
- Two SQL queries run in parallel in Postgres: a vector search (pgvector HNSW, cosine) and a keyword search (Postgres full-text). Both are filtered by plan tier in code: an unverified search sees only public articles.
- Why both: an error code such as `E-SSO-401` matches by keyword; a paraphrase matches by meaning.
- The two ranked lists are fused in Python by Reciprocal Rank Fusion (RRF): each chunk scores 1 / (60 + rank) in each list, summed. RRF uses ranks, not raw scores, because the two searches score on different scales. The constant 60 is the default from the original RRF paper, not tuned here. The top 5 chunks are kept, with chunks that carry an error code the customer named sorted first.
- Two numbers, two jobs: the RRF score decides which 5 chunks the model reads; the cosine decides whether to trust them. An RRF score says nothing about confidence, so Gate 1 does not use it.

#### Gate 1: were the right documents found? (code)
- A pure function in the knowledge service. It takes the best cosine among the 5 chunks the model will see and compares it with two thresholds: tau_low 0.353 and tau_high 0.612 (code facts, [`services/knowledge/config/retrieval_calibration.json`](services/knowledge/config/retrieval_calibration.json), marked provisional).
- Two code rules run first: an exact match on a known error code passes; an unknown error code is `none`.
- Five verdicts: `pass` (answer with a citation), `weak` (one clarifying question; a second weak search in a row escalates), `none` (the scope check below), `error` (search down: escalate, "I won't guess") and `uncalibrated` (treated as weak).
- Since D-084 the gate scores each chunk by the higher of the model query's cosine and the customer's own words, so the verdict no longer depends only on model-written text. Query and message go in one embedding request.
- **Scope classifier (model advises, code decides):** on a `none` verdict a Haiku call answers one question: off-topic, or about the product but not covered? Code turns "off-topic" into a fixed polite decline, and anything else, including a classifier timeout or error, into an escalation. A customer is never declined because the classifier was down.
- **Where the thresholds come from:** computed over the generic probe set only, tau_low is the midpoint of the gap between the highest off-topic probe score and the lowest answerable probe score; tau_high is the lower quartile of the answerable probe scores (D-052, D-053). By construction about a quarter of answerable probes score weak and get a clarifying question: a deliberate "ask rather than guess" trade. No standard calibration method exists for this; the thresholds are provisional, and every search response carries `calibration_stale` when the corpus no longer matches the one they were set on.

#### Gate 2: is what the model wrote supported? (model advises, code decides)
- Runs on every model draft (D-064). A Haiku verifier lists each claim and its source. Code accepts a claim only if its source is a relevant, unflagged chunk in the session's evidence, a tool result, the account context, a line the agent's code already said, or the agent's stated capabilities. Any other source makes the claim unsupported.
- Fails closed: a verifier error, a timeout (5 s chat, 3 s voice, code facts), a cut-off reply or no time left all count as a fail. An empty claim list passes only with a stated reason (D-069). A draft that promises an outcome nobody decided ("I've approved your refund") never passes.
- First fail: the draft is removed and a fixed clarifying line replaces it. Second fail in a row: a ticket. Lines written by code (the read-back, the decline) skip Gate 2 because they are not the model's words.
- Gate 1 cannot catch an invented sentence; Gate 2 cannot notice a document that was never found. That is why there are two.

#### What the Gate 1 story taught (D-083, D-084)
- **What happened:** the same not-in-the-docs question ("Is there an Android app?") got different Gate 1 verdicts on two runs, because the gate scored the model's search query, whose wording varies.
- **Cause and fix:** a safety gate must not depend on model-written input, so the gate now also scores the customer's own words (D-084).
- **The limit that remains:** cosine measures topic overlap, not answerability. Every article is about the product, so a question naming the product lands in the weak band even when the docs do not answer it.
- **The decision:** keep the safe path for v1.0, one clarifying question then a ticket, never an invented answer. The golden cases G-07 and G-15 are tagged known limitations and reported apart, never counted as fixed (D-083).

### Act: tools and actions

Seven tools. Which ones the model can see depends on the verification level, and a call to a hidden tool is blocked in code.

| Tool | Visible at | Permission and blast radius | Failure handling |
|---|---|---|---|
| `search_kb` | V0 (unverified) and up | Read; tier set by code from the session claim | No retry; a failure escalates ("I won't guess") |
| `request_verification` | V0 and up | Shows the secure card; the PIN check itself is code in core | At most 1 per turn |
| `get_account_summary` | V1 (verified) and up | Read, own account only | 1 retry; a failure is "unknown", never "empty" |
| `list_tickets` | V1 and up | Read, own account only | Same |
| `prepare_refund` | V1 and up | Stores a pending action; moves no money | 1 retry, one prepare per turn (D-079), idempotency key |
| `create_ticket` | V1 and up | Opens a ticket for the verified requester | Idempotency key; daily cap of 5 per account in core |
| `list_charges` | V2 (owner or billing admin) | Read billing; core re-checks the role | 1 retry |

- **Trust boundary:** no tool argument carries an account id, user id, role, tier, PIN or amount. Core resolves identity from the session claim, so after verification every tool is scoped to the verified account: the model has no argument that could name another account.
- **No commit tool.** A refund is prepared, read back, and committed only on a Confirm press or a strict yes in a later turn. The Confirm turn makes no model call.
- **The read-back is written by code:** core's template ("I can refund $96.00 for the charge on ... Shall I go ahead?"), so the model cannot paraphrase an amount. A pending action expires after 10 minutes (code fact), with a countdown on the card.
- **A strict yes:** a fixed grammar of affirmatives, no digits or hedges ("yes but make it $50" does not count), and only right after the read-back. In voice, the yes comes only from the customer's final transcript, never from the voice model's text.
- **The commit:** `structured/confirm.py` is the only code that holds the commit token. Core refuses a commit from the prepare turn, checks expiry and that the customer is still verified, re-runs the rules, allows one refund per charge (a unique index), and writes an append-only audit row.
- **Idempotent:** each tool call carries the key `{session_id}:{tool_call_id}` and core stores one reply per key, so a retried prepare or ticket never runs twice. A replayed commit never refunds twice.
- **Core's refund rules** (`services/core/src/core/rules/refund.py`, values from `data/policy.yaml`): billing role first, then Free, trialing, past due, already refunded, not collected, then the tier. Pro is automatic within 14 days, up to $150 and once in 90 days; Business needs approval within 30 days; Enterprise goes to a person. A decline quotes the policy reference.
- **Every ticket has a known requester (D-070).** Core takes the user and account from the session's verified claim, never from the request body, refuses anything else with `403 REQUESTER_UNKNOWN`, and a database CHECK backs it. When an escalation is needed before the customer has verified, the agent holds it, shows the card ("To open a ticket for our team, I need to know who you are first."), and opens the ticket once the card verifies them. A locked-out customer gets a fixed line pointing to the "How to reach support" article section, and no ticket.
- **Truthful escalation:** the reply is composed after the ticket result is known, so "opened", "failed" and "not attempted" are distinct (PR #87). An earlier reply said no ticket was opened while one existed; the cause was fixed, not the wording.
- **No Gate 1 row on a refund turn, and that is correct:** the model did not search on that turn.

### Remember: memory

| Memory type | What it is here | Where | Status |
|---|---|---|---|
| Working | The conversation thread and LangGraph checkpoints (`thread_id` = session id), plus `SupportState` (verified flag, cached claims and account context, pending action, weak streak) | Postgres `agent` schema | Built; shared by chat and voice through one session id |
| Semantic | Account facts: plan, role, contract status, seats (charges are read on demand by `list_charges`) | Core (`GET /v1/me/context`), read at verification and refreshed at the start of every verified turn; the checkpoint holds only a cached copy | Built, as lookups; core stays the authority |
| Episodic | What happened before, at account level: committed actions, open tickets, a live pending action | Core records | Built (account level). Not built: earlier conversations, closed tickets |
| Procedural | How to behave | A fixed prompt, `data/policy.yaml` and the escalation rules, in git | Deliberately not learned in v1 |

- **Not memory:** Redis holds the per-conversation turn lock, rate-limit counters and voice call keys. `agent.turn_events` is the event log behind the drawer.
- **Gaps:** memory is per session, not per customer; a new session starts blank (account records in core still reappear after verification). Reopening an old session URL shows an empty thread. There is no retention policy and no per-customer deletion yet.
- **Across text and voice:** chat to voice is proven live (S2); voice to chat is proven by unit tests.

### Coordinate: the agent loop

- **One agent:** a LangChain `create_agent` loop with the seven tools, plus code around it: ingress (routing, verification, confirmation) and middleware in a fixed order (router, model-call limit, tool visibility, fallback, retry, deadline, prompt caching, Gate 2, and a tool guard on every tool call).
- **Hard limits (code facts):** 6 model calls or the turn deadline (45 s chat, 20 s voice) end the turn with a fixed line and a ticket; the loop stops 3 s early so the ticket always fits. After 8 tool calls (3 searches) the model gets no more and must wrap up. A 40-turn cap per session gives a fixed line and no ticket.
- **Many turns per replica:** each replica is one async process; a turn spends most of its time waiting on models and services, so one process runs many turns at once. The Redis lock serialises turns within one conversation only, so different customers never block each other.

**Why one agent, not many.** Everything an agent needs here is a tool call (read the account, search help, prepare an action). A second agent would add a hand-off where context can be lost, a second prompt to keep consistent, more latency per turn (voice makes that visible), and a place for safety rules to leak out of code. One loop gives one trajectory per turn, so the drawer, the trace and the golden graders each read one record. **Trigger for multi-agent:** more than about 15 tools, tool-selection errors above 5 percent in the golden set, or a new domain with conflicting instructions. The tools are already grouped by domain, so the split would be cheap. Other patterns are decided one by one: routing is code, the grounding check is an evaluator on a small model, human approval is used for Business refunds, and an evaluator-optimizer retry loop is deferred.

### Guardrails at a glance

The model never holds the keys: it cannot see a PIN, cannot see or call a tool it is not allowed in this state, cannot name the account, role or amount, and has no tool that changes anything.

| Layer | What it stops | Enforced by |
|---|---|---|
| Edge | Direct calls to internal services; oversized bodies (64 KiB); strangers spending model budget (access code and signed cookie); cross-site posts (Origin check); guessed session ids | Code |
| Rate limits | Loops and scripts (table in [Production readiness](#production-readiness)); limits fail open if Redis is down, the turn lock fails closed | Code |
| Input | Overlong or malformed requests (2,000 characters); double submits (replay by `client_turn_id`); two tabs racing a commit (turn lock); a PIN reaching the model, logs or traces (scanner, then masking; a PIN typed in chat is refused before the model runs) | Code |
| Identity | PIN guessing (3 failures lock the session, 5 in 15 minutes lock the account); rebinding to another person; stale verification (120 minutes) | Code, in core |
| Retrieval | Answering from a poor match (Gate 1); off-topic answers (scope classifier); prompt injection inside articles (everything the model reads is wrapped as untrusted data; a suspicious chunk is flagged and can never be a claim's source) | Code; the classifier is model advises, code decides |
| Tools | Hidden tools; endless searching; two prepares in one turn; retried effects | Code |
| Output | Unsupported claims and promises (Gate 2, fail closed); a wrong answer flashing on screen (held answer); citations to unused sources | Model advises, code decides |
| Money | Who (verification), how much (core's rules, the amount from core's records), when (a strict yes on a later turn, 10-minute expiry); one commit module; append-only audit | Code, in core |
| Escalation | Anonymous tickets (D-070); duplicate tickets; improvised apologies (fixed lines per reason) | Code |
| Resilience | A single provider error (1 retry), a provider outage (fallback model), a transient core error (tool retry table), a replica crash (health checks, sweep of killed turns) | Code |

**Weak spots, stated plainly:**

- **Voice relay is a prompt rule.** "Pass every question to the agent and read the answer word for word" is an instruction to the Realtime model; `tool_choice` is `auto`, so nothing in code forces the call or checks the spoken words. The transcript is recorded, but a paraphrase is not blocked live. This is the only built guardrail that is prompt only.
- **The injection flag is a flag, not a filter.** It is a phrase list. The flagged chunk still reaches the model; the defence is the untrusted-data wrapper plus Gate 2's source rule.
- **The PIN scanner has known misses** (D-060, D-062): crafted encodings and rare natural forms. It is defence in depth; the secure card is the control (posture table).
- **The CI import guard is narrow:** it scans only tool modules. The stronger guarantee is core's token scopes.

### Voice

- **One brain (D-081):** OpenAI Realtime is the ears and mouth. It relays every customer question through one tool, `ask_support_agent`, to its own route, `POST /api/sessions/{sid}/voice/ask`, which runs the same agent code as chat in voice mode: same tools, Gate 1, Gate 2, memory and lock.
- **Audio goes straight from the browser to OpenAI** over WebRTC, using a short-lived client secret the agent mints, so the browser never holds the API key. The server fixes the voice prompt and its one tool when it mints, so a tampered browser cannot change them. Voice calls are limited to 3 per hour per IP; a voice session lasts at most 600 s (code facts).
- **Waveform:** a two-row live bar visualizer (Agent and You), live transcripts and state labels ("Go ahead, I'm listening.", "Checking with the support agent."). The orb was designed and cut (D-086).
- **Interruption:** when the customer talks over the agent, the agent's audio stops at once, the transcript freezes at what was actually heard ("Audio stopped here. The full answer stays in text."), and the next request tells the agent it was interrupted. Proven in one live run on the `ddebd31` images.
- **Verification in voice uses the card,** never a spoken PIN; spoken verification is designed, not built. A PIN-like number in a voice question or transcript is redacted (the turn is not refused, as it is in chat).
- **Speakable ids:** the agent says "invoice ending zero four one two" and dates in words, and cites its answer from the shared session memory.
- No voice latency was measured.

## Key decisions and trade-offs

| Decision | Alternative rejected | Cost accepted | Id |
|---|---|---|---|
| Hold the answer until Gate 2 passes; stream only the steps | Stream tokens as the model writes | A few seconds of "checking"; time to first token equals end-to-end on answer turns | D-090 |
| Ask rather than guess: weak retrieval gets one clarifying question, then a ticket | Answer on any match | Some answerable questions get a clarifying question (G-20) | D-083, D-052, D-053 |
| Gate 1 is a cosine threshold with provisional thresholds | An answerability classifier or a reranker now | Near-miss and answerable questions overlap in score | D-083, D-084 |
| Gate 2 on every draft | Check only drafts that look risky | One more small-model call per turn | D-064 |
| A model judges meaning; code keeps only the fail-closed floor | Regex or keyword rules deciding meaning | Depends on the verifier model | D-067, D-069 |
| A fixed Notion snapshot | Live Notion sync | An edit reaches the agent only after re-export and re-ingest | D-034 |
| A thin slice, the rest designed with triggers | Build everything partly | No operator screen, A2, A4 or live sync in v1 | D-035 |
| A stateless agent, state in Postgres | Sticky sessions with in-process state | A database read and a Redis lock on every turn | D-002 |
| One agent, not many | A supervisor with specialists | Will need a split past the trigger | Trigger in [Coordinate](#coordinate-the-agent-loop) |
| Voice relays every question to the agent | Let the voice model answer simple questions | The relay is a prompt rule, not enforced | D-081 |
| Two-row bars for the waveform | The ElevenLabs orb | A plainer visual | D-086 |
| Every ticket needs a verified requester | Anonymous tickets | A customer who cannot verify gets a "how to reach support" line | D-070 |
| One identity per conversation | Re-verify as anyone | Holds only for the 120-minute claim | D-075, D-080 |
| Provider dependence, with a fallback writer | A second provider for every role | Embeddings and voice have no second provider | D-024 |
| Code graders only in the golden set | An LLM judge in v1 | Free-text quality is not scored | Posture table |
| CI on GitHub Actions with a local backup gate | Actions only | Two places that must agree (one script runs both) | D-068, D-073 |
| Images built once in CI, promoted by digest | Build on the VM | A registry and a release step | D-072 |

### Departures from the standard approach

- **Real refunds inside code limits,** not eligibility answers only. The brief asks for an action, so the rules are code on the execution path; prompting is not enforcement.
- **Hybrid search kept, reranker deferred** until a measured need (posture table trigger).
- **A similarity threshold is not enough alone,** so Gate 2 checks every claim after the model writes.
- **No request queue for live chat and voice:** a queued turn would miss its deadline. Admission control is the designed alternative (not built).
- **No semantic caching:** a cached answer could cross plan tiers or accounts.
- **Voice added** as a full channel on the same agent, which the usual layering does not cover.

## Evaluation, testing and observability

### Tests and CI

| Layer | What it proves | Where |
|---|---|---|
| Unit tests | Logic per module: rules, gates, grammar, middleware, redaction | `services/*/tests`, `packages/contracts/tests`, `apps/web` (vitest) |
| Contract tests | One wire contract: Pydantic models generate the TypeScript types, and CI fails if they drift ("contracts sync") | [`packages/contracts`](packages/contracts) |
| Route contract test | Every path an agent client calls is served by core or knowledge with a scope the token holds (D-077) | [`tests/test_cross_service_routes.py`](tests/test_cross_service_routes.py) |
| Policy test | Every policy figure in the help articles matches `data/policy.yaml` (D-041) | [`tests/test_article_policy_facts.py`](tests/test_article_policy_facts.py) |
| Postgres tests | Migrations, roles, constraints and the append-only audit on a real Postgres | `scripts/pg_tests.sh` |
| Golden set | Whole conversations against the real models, graded by code | [`evals/`](evals) |
| Live smoke gate | A real-model smoke on a throwaway stack, required on changes to prompts, gates, models and wiring | [`.github/workflows/smoke-gate.yml`](.github/workflows/smoke-gate.yml), `scripts/live_smoke.sh` |
| Browser passes and review | Scenario passes in a real browser; every PR reviewed by a second, different model | Reports available on request |

- **CI:** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs ruff, pyright, pytest per package, web lint, `tsc --noEmit` and tests, a gitleaks secret scan, contracts sync, the import guard, descriptors, compose config and the Postgres tests. Branch protection on `main` requires 15 checks, strict (the branch must be up to date). `scripts/ci_local.sh` runs the same checks locally as a backup gate (D-068, D-073).
- **Descriptors on all code (D-015):** every module, class and function carries a doc comment with six labels: What, Use when, Inputs, Output, Side effects, Role. `scripts/check_descriptors.py` fails CI when one is missing.
- **Modular separation:** `apps/web`, `services/agent`, `services/core`, `services/knowledge` and `packages/contracts`, each with its own `pyproject.toml` or `package.json`; no service reads another's schema.
- **A green test counts only if it was shown red once.** A check is trusted only after a mutation or positive control made it fail. Example: the first live smoke had a false positive in its clarify check (it failed the S3 owner approval case, which had behaved correctly); it was fixed with a test that fails on the old code (commit `96e0f6f`, [`build-log/reports/live-smoke-first-run.md`](build-log/reports/live-smoke-first-run.md)). Another: the golden case G-22 adds a grader that fails when the weak turn is missing ([`build-log/reports/golden-g22-moved-on.md`](build-log/reports/golden-g22-moved-on.md)).
- **Fakes hide real behaviour:** unit tests on fake models once passed while the real model failed, so any change to prompts, gates, `models.yaml`, middleware or wiring needs real-model proof (the smoke gate or a golden run).

### Evals

**Conditions for every eval number:** scripted customers, graded by code (no human or LLM judge); 3 runs on `305c863`; linux/amd64 images emulated on an arm64 Mac; retrieval thresholds provisional.

- **Golden set:** 22 conversations in [`evals/golden/golden.yaml`](evals/golden/golden.yaml), split train and test. G-07 and G-15 are known limitations (D-083), reported apart, so 20 are graded.
- **Retrieval set:** 25 labelled queries in [`evals/golden/retrieval.yaml`](evals/golden/retrieval.yaml).

| Metric | Result | Label and caveat |
|---|---|---|
| pass^3 (a case counts only if it passes in all 3 runs) | **16 of 20 (0.80)** | Measured. 95% interval 0.58 to 0.92; train 12 of 14, test 4 of 6 |
| Single-run pass rate | 18 of 20 (0.90) in each of 3 runs | Measured. A different case failed in each run; test split 4, 5, 5 of 6 |
| Escalated when it should | 4 of 4 escalation cases in every run; 0 unwanted escalations in 51 case-runs | Measured. Effective n is 4, all code-rule escalations; 2 of the 4 are the known limitations and share one question; G-09 is left out of the 51 |
| Completed without handoff | 45 of 51 (0.88) scripted non-escalation runs | Measured. 12 of the 45 are correct refusals (33 of 39 = 0.85 without them); no real customer confirmed anything |
| Accepted by the built-in grounding check | 233 of 237 claims | Measured. Self-graded by Haiku, no human labels; false acceptances are unmeasured |
| Gate 1: unanswerable queries let through | 0 of 11 | Measured. 95% upper bound 0.26; search endpoint at k = 8, not the turn path |
| Gate 1: decided on its own | 17 of 25, all 17 correct; 8 abstained (weak) | Measured. n 25, provisional thresholds |
| Gate 1 macro F1 | 0.774 (held-out test split 0.786, n 10) | Measured. An abstention counts as a miss; this project's mapping, not a library default; 4 train queries are calibration probes |
| Hit rate@5 and MRR@8 | 14 of 14 answerable queries; MRR@8 0.964 | Measured. Saturated; n 14 |
| Model turn latency | p50 3.3 s, p95 5.9 s (n 141) | Measured. Server side, text path, emulated images, so a real VM may differ; not voice latency |
| Live smoke on `305c863` | PASS: 4 of 5 plus 1 known limitation | Measured. One run, 12 turns; images built from source, not the GHCR digests |
| Cost of the 3-run eval baseline | 404 real calls (328 model, 76 embedding); about $0.69 model spend | Calls measured from run ledgers, not invoices; the spend is an estimate from `models.yaml` prices, embeddings not included |

**Known failures:**

| Case | Symptom | Cause | Status |
|---|---|---|---|
| G-20 | A fair question always gets a clarifying question; fails 3 of 3 | Gate 1 scores 0.5837 against tau_high 0.612: cosine measures topic overlap, not answerability | Open; points to the retrieval improvements in [Optimization](#optimization) |
| G-03, G-14, G-16 | Each passes 2 of 3 runs | One mechanism: when Gate 2 rejects one claim, the whole reply becomes a clarifying line, with no retry; at least 1 of the 4 rejections was a false alarm | Fails safe but costs good answers; fix designed (F18, posture table). This is why pass^3 sits below the single-run rate |
| G-07, G-15 | A product-named question the docs do not cover gets a clarifying question, then a ticket | D-083 limit | Known limitations, never counted as fixed |

**Evals turned into fixes:**

1. The first live smoke found two real defects before any merge: a grounded answer labelled as a clarify, and Gate 2 removing a correct decline (D-064 to D-066).
2. A later smoke caught the S4 question never escalating: the weak streak was read from a label instead of the Gate 1 result. That became D-089; S4 now escalates on the safe path (it is the 1 known limitation in the `305c863` smoke, not "fixed").
3. Running every case three times exposed the flaky claim check (G-03, G-14, G-16), which led to a root-cause analysis and the F18 fix design.
4. The load test showed the system's own CPU as the first wall and the designed admission limit about 8 times too low (derived), which set the first two scaling stages.
5. G-20 in the weak band points to the retrieval improvement order: benchmark, chunking, then a reranker or answerability check.

**What these evals cannot show:** no human or independent judge; scripted customers, not real ones; emulated images; provisional thresholds; small n.

**Re-run the benchmark:** with a stack running, `uv run --project evals python -m evals run` (flags: `--cases`, `--split`, `--skip-gate1`; environment in `evals/cli.py`). The smoke is `scripts/live_smoke.sh` and needs `RUN_REAL=1`. Recommendation (planned, not measured): Gate 1 as a three-class classifier with per-class F1 and a confusion matrix, pass^k over more runs, an LLM judge for free text, and a hill-climb on the train split only.

### Observability drawer and traces

Each turn's `turn.completed` event carries usage and gate data, and the drawer ("Inspect") reads the app's own SSE events:

- **Metric strip:** end-to-end latency, first-status time, time to first token, tokens, cached tokens, estimated cost, models used, the fallback flag, and "Served by" (which replica served the turn). Time to first token equals end-to-end on answer turns, because the answer is held until Gate 2 passes.
- **One panel:** the tool steps, the Gate 1 score against its thresholds (with a "provisional" pill), each Gate 2 claim with its source, rule reason codes, the action outcome and any escalation, and a Decisions list (identity, Gate 1, Gate 2, fallback).
- **Traces:** the trace id of each turn is shown as plain text; the turn id is the LangSmith root run id. There is no raw prompt text in the app and no LangSmith link (D-087, [`build-log/reports/no-langsmith-link.md`](build-log/reports/no-langsmith-link.md)). Backend tracing to LangSmith is for operators, with customer text masked before it leaves the agent.
- **Cost:** per turn only. There is no cost per conversation or per resolution.

## Production readiness

**Scale.** Two identical agent replicas behind Caddy (round robin, health check on `/api/readyz` every 5 s, retry on the other replica). Nothing autoscales today: two fixed agent replicas and one knowledge process on one box.

**Capacity conditions (for every number below):** a laptop (MacBook M4 Pro, Docker at 9 CPUs and 7.65 GiB), linux/amd64 images emulated on arm64, provider calls replayed by a mock at real recorded latency, six public policy questions (no verification, actions or voice), closed loop, 90 s steps. Never a VM number.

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

**Scaling in stages.** Only stage 0 is measured. The later stages are recommendations, each to be measured before and after.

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

**Latency and cost.** A model turn takes p50 3.3 s, p95 5.9 s (measured, eval rerun, n 141, server side, emulated images). On the real-model load layer: turn p50 5.2 s, p95 7.5 s, and about $0.007 per turn ($0.0068), measured on 20 real turns at concurrency 1 to 3. Each turn makes 3 model calls (2 Sonnet, 1 Haiku verifier) plus 1 embedding (measured). The held answer is the main latency cost a customer sees.

**Reliability.**

- One model retry after 0.5 s if it fits the budget; a 429, spend cap, auth or 400 error is not retried. On an Anthropic rate limit or outage the writer falls back to `gpt-5.4-mini` with the same tools and gates, and the drawer shows a fallback badge. If both fail: "Our assistant is having trouble right now, so I haven't changed anything."
- Tool retries: reads and prepare 1 retry, search 0, verify 0; a 4xx is an answer, never retried; a failed commit checks status by key before any retry. The same tool failing twice opens a ticket: "Our billing system didn't respond, so nothing was changed."
- A demo fault switch in the console ("Billing tool error on the next message", "Primary model rate limit (429) on the next message") proves both paths live; it is honoured only when `DEMO_FAULTS_ENABLED` is true, which `compose.yaml` sets by default; a public deploy should decide it explicitly. A real provider timeout is covered by unit tests and the per-attempt deadline, not shown live.
- A killed turn is swept and replays as a failed, retryable turn. Statelessness is built (state in Postgres, two replicas); the two-replica restart proof on the VM is not built.
- **Known issue F16:** the first knowledge search after a long idle can time out on its single embedding attempt (1.2 s, hard-coded in `search.py`; the `models.yaml` value is not read) and escalate; asking again works. The fix is designed (one longer embedding deadline with one retry for transient errors), not merged.

**Freshness.** The 10 articles were written in a published Notion Help Center and exported once to `data/articles/*.md`; each file keeps its public `source_url` and `last_edited_time`, and citations link to the public pages. The snapshot carries no version. A Notion edit reaches the agent only after a re-export and re-ingest; unchanged articles cost no embedding call. Every search response carries `calibration_stale`. The production sync is designed, not built (posture table).

**Security and audit.**

| Rate limit (code facts, `packages/contracts/src/contracts/limits.py`) | Value |
|---|---|
| Turns per session | 10 per minute |
| Turns per IP | 60 per hour |
| New sessions per IP | 20 per hour |
| Voice calls (Realtime tokens) per IP | 3 per hour |
| Transcript posts per session | 120 per hour |
| Access-code attempts per IP | 10 per hour |

A refusal is a 429 with Retry-After and a banner with a countdown. Core and knowledge accept only scoped service tokens; the tools token has no commit scope. The audit table blocks UPDATE, DELETE and TRUNCATE, even for the table owner. LangSmith traces are masked. Provider spend caps are an owner action in the provider consoles, not code. There is no retention policy and no per-customer deletion yet: conversations stay in Postgres until deleted by hand.

**Deployment (the weakest line today).** Images are built once in CI, pushed to GHCR and promoted by digest; the VM never builds (D-072, [`scripts/deploy/DEPLOY.md`](scripts/deploy/DEPLOY.md)). The release path was rehearsed (r-00) and runs locally; it has not run on a VM, so there is no live URL yet.

## Optimization

Done versus planned, with the metric that would prove each. Everything not marked done is a recommendation, not measured.

- **Latency:** done: steps stream while the answer is held, and calls are clamped to the time left in the turn. Planned: a faster verifier model, a lighter retrieval step; measured by turn p50 and p95.
- **Cost:** done: prompt caching is on in the middleware. Planned: cache the verifier's fixed prompt (stage 2, an upper bound of about 69 turns/s, estimate), and model routing by turn type; measured by cost per turn. No semantic caching, on purpose (it could cross tiers or accounts).
- **Quality:** planned, in this order: benchmark Gate 1 properly, tune chunking (cheap, no query-time latency), then a reranker or an answerability check on the top chunks for the G-20 class (adds latency, not yet measured), and threshold calibration by target error rates on a train split; measured by pass^k, three-class F1 and hit rate@5.
- **Failure patterns:** F18 (re-check a rejected claim once, or drop only the unsupported sentence, instead of replacing the whole reply), measured by pass^3 and the Gate 2 rejection rate; F16 (the cold-start search timeout).
- Each change is measured against the R-01 baseline (the evals above and the load test) before it is kept.

## Production posture

Built is the thin slice (D-035). The rows below are designed and not built, so each one has a trigger: the observation that would justify the work. "Designed in" points at the design records by id: the wire contract (07), the architecture (06), the scope (L1) or a decision (D-nnn). The design documents themselves are not in this repository; they are available on request.

Built ticket posture (D-070): every ticket has a known requester, as described in [Act](#act-tools-and-actions). `create_ticket` is not offered to the model while the session is unverified.

| Item | Designed in | Trigger |
|---|---|---|
| Tickets for customers who cannot verify (forgotten PIN, lockout) | D-070 | A second identity path exists (email link or SSO sign-in), so such a ticket would have a requester the support team can follow up |
| Approvals UI (`/operator` page) | 07 s2.2 operator rows | A real approver queue exists, or a reviewer asks to see the operator step |
| Ops router and core operator endpoints (login, approvals, approve, reject, resolve, close), with the operator sign-in limit | 07 s3.5, s2.2 | Same as the approvals UI |
| A2 billing email change and step-up PIN | 07 s3.1 step-up, s3.3; L1 s5 A2 | Next build window after the Loom; needed before any account-takeover-sensitive action ships |
| A4 grace extension | L1 s5 A4; D-018 | `FEATURE_A4` after a green build window |
| Notification preferences (act alone) | 07 s3.2 | Customers ask for preference changes in support volume |
| Live Notion sync: source connector for any Notion workspace, incremental sync by last edit time and content hash with deletes, weekly scheduler and Sync now, policy drift check against `policy.yaml`, re-embed only changed chunks, then Gate 1 recalibration and a golden regression run before publishing | 07 s16; D-034 | Articles change more than once a week, or a second author edits them |
| LangSmith detail tab and `/api/traces` proxy | 07 s2.2, s2.3 `TraceDetail`; D-087 | The drawer needs per-run detail beyond the app's own SSE usage events |
| Drawer chunk proxy (`GET /api/chunks/{chunk_id}`) and knowledge `GET /v1/chunks/{chunk_id}` | 07 s2.2, s4.2 | The drawer needs to show the full text of a cited chunk (proposed) |
| LLM judge and model comparison matrix | 06 s19; D-027 | Free-text cases the code graders cannot score, or a model switch decision |
| Mocked-model load test on the VM (the laptop run is done, see Production readiness) | 06 s14 | Before the live URL takes real traffic, to size the VM |
| Live public URL on the VM | D-072; `scripts/deploy/DEPLOY.md` | The VM is provided; the URL is shared only after provider spend caps are set |
| Provider spend caps (an owner action in the provider consoles) | Owner action; no code | Before the URL is shared |
| Mobile layouts | D-031 cut order | Phone users in the audience |
| ElevenLabs voice orb | D-086 | A reviewer or user asks for richer voice feedback; the bars meet the waveform requirement |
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
| Voice sideband (server-side channel to the realtime call) | 06 s14 | Server-enforced voice caps, server-trusted telemetry, or detecting ungrounded realtime speech (the relay is a prompt rule today) |
| Conversation summarization | 06 s14 | Sessions near the 40-turn cap or about 80k input tokens |
| Chat turn resume beyond replay | 06 s14 | Dropped streams that replay does not cover (proposed) |
| Voice reconnect | 06 s14 | Voice calls dropping in real use (proposed) |
| In progress and Waiting on customer ticket stages | 06 s14; D-018 | Support staff need to track work in flight (proposed) |
| SLA timers | 06 s14 | A response-time promise is made to customers (proposed) |
| App-level daily budget counter | 06 s14 | Provider spend caps alone are not enough (proposed) |
| Event log retention job | 06 s14 | The event tables grow beyond what the demo needs (proposed) |
| Data retention policy and per-customer deletion | Scaling stage 5 | Before any real customer data is stored |
| Approval withdrawal (customer withdraws a submitted approval) | 06 s14 | Customers ask to retract a request after submitting it (proposed) |
| Free-text PIN scanner (07 s11.1) is defence in depth; the secure card is the control. **Caught:** a 4-digit PIN typed or spoken next to a PIN word (also misspelled or joined: "pni", "pim", "pinn", "mypin", "pin#"), "code" near it, an account id right before or after it, or alone while a PIN is awaited; spoken, grouped and cardinal forms with fillers ("four eight, uh, two one"); Unicode digits and zero-width tricks. **Known misses:** crafted encodings (other-language number words, homophones such as "for eight to one", "48two1", hex, roman numerals) and rare natural forms: a PIN with no PIN word, no account id next to it and no awaited verification (including digits split across two messages with no announcing words), or a misspelling outside the listed set | D-060, D-062; 07 s11.1, s7.3 | Before real customer PINs exist: a core-side candidate check (every 4-digit candidate compared with the PIN HMAC, rate limited) |

Triggers marked (proposed) are this README's wording: the architecture record names the item as deferred but gives no trigger.

The pre-agreed cut order (06 s14: A4, the approvals button, the LangSmith detail tab, mobile layouts) was applied: all four are designed only.

## Run it locally

Prerequisites:

- Docker with Compose v2 (tested with 2.37).
- Python 3 (only for the key helper `scripts/keys.py`; standard library only) and, for the evals, `uv`.
- Provider keys: Anthropic, OpenAI and LangSmith. A Notion token is needed only to re-export the help articles; the exported articles are already in `data/articles`. Every variable is listed in [`.env.example`](.env.example).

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
- **Local development** adds `compose.override.yaml` automatically (source mounted, uvicorn reload). A VM deploy uses the released images by digest; see [`scripts/deploy/DEPLOY.md`](scripts/deploy/DEPLOY.md).
- **Local checks:** `scripts/ci_local.sh` runs the CI checks (for example `scripts/ci_local.sh repo-tests`).

## Repository map

| Path | Holds |
|---|---|
| `services/agent` | The agent service: ingress, the `create_agent` loop and middleware, gates, tools, voice routes, SSE |
| `services/core` | Identity, accounts, refund rules, actions, tickets, audit, seeds |
| `services/knowledge` | Ingest (parse, sanitize, chunk, embed), hybrid search, Gate 1, calibration in `config/` |
| `packages/contracts` | The typed wire contract: Pydantic models, limits, redaction, and the generated TypeScript types |
| `apps/web` | Next.js app: landing, console (chat, voice dock, cards), observability drawer |
| [`data/`](data) | `policy.yaml` (rules), `models.yaml` (model registry), `articles/` (help snapshot), `seeds/` (personas, accounts, charges) |
| [`evals/`](evals) | Golden and retrieval sets, code graders, the runner and the live smoke |
| `infra/`, `compose.yaml`, `Caddyfile` | Container build files, Postgres init, the stack definition, the edge |
| `scripts/` | Key helper, local CI, migrate, live smoke, guards (descriptors, import guard, README showcase), deploy |
| `tests/` | Repo-level tests: policy facts in articles, cross-service routes, this README's required sections |
| [`build-log/reports/`](build-log/reports) | Four published build reports |

## Notes

- **Method:** I built this in releases with one branch and one pull request per story (more than 90 merged). Each PR was reviewed by a second, different model, and every change to prompts, gates, models or wiring needed real-model proof before merge. Decision ids (D-nnn) refer to the project's decision log; the planning documents are available on request.
- **AI assistance:** the code was written with AI coding agents under that process; I made the product, scope and design decisions, and every claim in this README was checked against the code or a run report.
- **Stack versions:** Next.js 16.4 and React 19.3, Tailwind, shadcn/ui on Base UI, Zustand; Python 3.12+ with FastAPI and LangChain `create_agent`; Postgres 17 with pgvector; Redis; Caddy.

## Showcase index

Every showcase item, with where it lives in this README. Slot 3.2 (chunking) is in [Know](#32-chunking-choices-and-why). `scripts/check_readme_showcase.py` fails CI if an item loses its slot.

### Agentic architecture and tool orchestration

#### 1.1 Three-step tool chain: verify, tier-filtered retrieval, action (S1)
[What it does](#what-it-does) (S1) and [Act](#act-tools-and-actions): the model picks `request_verification`, then `list_charges` and `prepare_refund`; the PIN check, account load and commit are code.

#### 1.2 Agency vs control matrix
The agency ladder in [Scope and assumptions](#scope-and-assumptions), with how tier and role move an action between rows.

#### 1.3 Prepare then commit
[Act](#act-tools-and-actions): prepare, a read-back written by code, commit only on a later yes, with no model call.

#### 1.4 Limits enforced in code, not the prompt
[Act](#act-tools-and-actions) (core's refund rules) and [Guardrails at a glance](#guardrails-at-a-glance).

#### 1.5 Two confidence checks and escalation triggers
[Gate 1 and Gate 2](#know-retrieval-chunking-and-the-two-gates).

#### 1.6 Off-topic vs not-in-docs vs weak match
Gate 1 verdicts and the scope classifier in [Know](#know-retrieval-chunking-and-the-two-gates); S4 in [What it does](#what-it-does).

#### 1.7 Declines quote the policy reference
[Act](#act-tools-and-actions) (core's refund rules) and Peter Parker in [Try it](#try-it).

#### 1.8 Human approval path
A Business refund becomes a Pending approval ticket after the customer's yes (S3); the operator screen is in [Production posture](#production-posture).

#### 1.9 Prompt-injection case
Untrusted-data wrapping and the Gate 2 source rule in [Guardrails at a glance](#guardrails-at-a-glance), with its weak spot.

#### 1.10 Why one agent, not many
[Coordinate](#coordinate-the-agent-loop), with the multi-agent trigger.

### Voice and real-time streaming UX

#### 2.1 Switch chat to voice mid-session (S2)
[Voice](#voice) and [Remember](#remember-memory).

#### 2.2 Interruption
[Voice](#voice): audio stops, the transcript freezes at what was heard, the next request knows.

#### 2.3 Waveform, live transcripts, state indicators
[Voice](#voice): two-row live bars, live transcripts, state labels; step status in [What it does](#what-it-does).

#### 2.4 Speakable IDs and a cited answer by voice
[Voice](#voice).

#### 2.5 One brain: voice calls the same agent, tools and guardrails
[Voice](#voice) and the Realtime box in [At a glance](#at-a-glance).

#### 2.6 Measured latency
[Production readiness](#production-readiness) (latency and cost) and the [drawer](#observability-drawer-and-traces). No voice latency was measured.

### Code quality and system design

#### 3.1 Architecture diagram
[At a glance](#at-a-glance).

#### 3.3 Typed contracts
[Tests and CI](#tests-and-ci): one event schema in `packages/contracts` (`src/contracts/events.py`), with generated TypeScript types and a sync check.

#### 3.4 Descriptor on every function, CI-enforced
[Tests and CI](#tests-and-ci) (D-015).

#### 3.5 One policy configuration as the source of truth
`data/policy.yaml`, read by core, and the article policy test in [Tests and CI](#tests-and-ci).

#### 3.6 Test suite and CI gates
[Tests and CI](#tests-and-ci).

### Production readiness

#### 4.1 Fault injection: tool failure then ticket (S5)
[Production readiness](#production-readiness) (reliability): "nothing was changed" and a ticket.

#### 4.2 LLM rate limit switches to the fallback model (S5)
[Production readiness](#production-readiness) (reliability): the fallback badge.

#### 4.3 Rate limits per session and IP, voice minute caps, spending caps
The rate-limit table in [Production readiness](#production-readiness); spend caps are in [Production posture](#production-posture).

#### 4.4 Stateless service: state in Postgres, two replicas, survives a restart
[Production readiness](#production-readiness): built stateless with two replicas; the restart proof on the VM is not built.

#### 4.5 Idempotent commits
[Act](#act-tools-and-actions): idempotency keys, one refund per charge.

#### 4.6 Audit trail
[Act](#act-tools-and-actions) and [Production readiness](#production-readiness): append-only `audit_events`.

#### 4.7 Golden-set results
[Evals](#evals): pass^3 with n, raw escalation counts, known failures. There is no LLM judge.

#### 4.8 Cost per conversation and per resolution
Not measured. Cost is per turn: [Production readiness](#production-readiness) and the [drawer](#observability-drawer-and-traces).

#### 4.9 Designed but not built, each with its trigger
[Production posture](#production-posture).
