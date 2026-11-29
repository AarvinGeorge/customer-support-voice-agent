# Scope and assumptions

What the system is for, who it serves, how much it may do on its own, and what is real, mocked or not built. Back to the [README](../README.md).

## The scenario

Quillstack is a fictional B2B SaaS (team docs software) with Free, Pro, Business and Enterprise plans. I chose B2B because the right answer depends on the plan, the customer's role and the account status: an owner or billing admin may refund and a member may not; a Pro refund inside the limits is automatic, a Business refund needs staff approval, an Enterprise refund is decided by a person. That gives the agent real rules to apply, not one generic policy.

## Scoping questions, answered

- **Who and what problem:** a customer of a B2B SaaS with a billing, login or how-to question, or a refund to request.
- **Outcome to improve:** correct, cited answers and safe self-service actions, with a ticket when the agent cannot help.
- **What the AI handles:** understanding the question, choosing tools, writing the answer. Code handles identity, confidence routing, claim checking and every action.
- **How much agency:** the agency ladder below.

## The agency ladder

| Risk | What the agent may do | How code keeps control |
|---|---|---|
| Read public help | Answer directly, with citations | Gate 1 and Gate 2 on every answer |
| Read the customer's account | Only after verification | Tools are hidden until verified; billing tools need a billing role |
| Move money | Prepare only | Core's rules decide; commit only on an explicit yes in a later turn |
| Unsure or out of policy | Ask once, then escalate | Fixed lines and a ticket for a known requester |

Tier and role move an action between rows: the same refund request is allowed for Natasha (billing admin, Pro), sent for approval for Tony (owner, Business) and declined for Peter (member).

## Assumptions

- **Data:** 10 help articles in one fixed snapshot (`data/articles`), and one policy file (`data/policy.yaml`) that the rules and the articles must agree with.
- **Inputs:** natural-language questions, error codes (for example `E-SSO-401`), account IDs, charge endings, spoken questions.
- **Operating constraints:** a turn deadline of 45 s in chat and 20 s in voice (code facts); per-turn model and tool limits; cost per turn visible in the drawer.
- **Risk of actions:** lookups are safe; refunds are risky, so they go through prepare, read-back and commit.

## Plan tiers and the refund rules they drive

Core's refund rules (`services/core/src/core/rules/refund.py`, values from `data/policy.yaml`) check the billing role first, then Free, trialing, past due, already refunded, not collected, then the tier. Pro is automatic within 14 days, up to $150 and once in 90 days; Business needs approval within 30 days; Enterprise goes to a person. A decline quotes the policy reference. Detail in [How it acts](architecture.md#how-it-acts).

## Personas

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

## The demo journeys

- **Two journeys, one system:**
  - **Start** on a persona row opens a new conversation and pre-fills that persona's account ID in the verification card. It does not sign anyone in: the top bar says "Not verified" until the PIN is checked.
  - **Start a conversation** opens a new conversation with an empty card.
- **The card on the first message:** on the first customer message of an unverified session, code offers the verification card under the answer, whatever the question (unless that turn already asked for the card, or verification is locked). The model only phrases the reply. The card does not block: the customer can keep asking help questions.
- **One identity per conversation:** once verified, a conversation cannot be re-verified as a different person. Caveat (accepted for v1, because pending actions, tickets and holds stay bound to the verified person): after the verification claim expires (120 minutes, code fact) a different account can bind in the same session.
- **The PINs on the landing page are demo data,** shown on purpose. Core stores only a keyed hash of each PIN.
- **Access code:** a reviewer needs the access code, which is sent with the submission. Locally, set your own with `python3 scripts/keys.py set DEMO_ACCESS_CODE`.

## Scenarios S1 to S5

| Scenario | What the customer does | What the agent does | Rule enforced in code | Brief requirement |
|---|---|---|---|---|
| S1 | Natasha asks to refund a duplicate $96 charge | Asks for the card, lists charges, prepares the refund, reads back core's offer, commits on her Confirm | Billing role, Pro window and cap, commit only on a later yes | R2, R3 |
| S2 | Natasha switches to voice in the same session and asks a follow-up | Knows she is verified and the refund went through; speaks "invoice ending zero four one two"; stops when interrupted | Same agent, gates and memory as chat | R1, R4 |
| S3 | Peter, then Tony, ask for a Business refund | Declines Peter with the role policy quoted; Tony's becomes a Pending approval ticket after his yes | Role rule; Business needs approval | R3 |
| S4 | Steve asks an off-topic question, one the docs do not cover, and a vague one | Fixed polite decline; an escalation ("Our help articles don't cover that."), with the ticket opened once he verifies; one clarifying question | Gate 1 verdicts and the scope classifier | R2 |
| S5 | A billing-tool fault, then a primary-model rate limit (demo fault switch) | "Nothing was changed" and a ticket; the answer from the fallback model with a badge | Tool retry table, model fallback | R4 |

- **Streaming:** chat is SSE (one POST per turn, `text/event-stream` back). Each step streams live as it starts and finishes ("Searching help articles...", "Checking your account", "Preparing your refund"). Voice is WebRTC to OpenAI Realtime plus a relay endpoint. There are no WebSockets.
- **The held answer:** the answer text is held until Gate 2 passes, then sent in 40-character pieces with no delay. In chat, no unchecked claim is ever shown and then retracted. The cost: a few seconds of "checking" before text appears.

## What is real, mocked or not built

Refunds and tickets are mocked (no payment processor; seeded charges live in Postgres) but built as if real: rules in code, prepare then commit, idempotency keys, an append-only audit log.

## The thin slice

The build is a thin slice: one path end to end, and everything else is [designed, not built](production.md#production-posture), each item with a trigger. The pre-agreed cut order (A4, the approvals button, the LangSmith detail tab, mobile layouts) was applied: all four are designed only. The voice orb was cut: the two-row live bar visualizer meets the waveform requirement. The help articles were written in a Notion Help Center and exported once; there is no live Notion sync.
