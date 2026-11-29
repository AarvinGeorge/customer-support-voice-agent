# RAG and guardrails

How the agent finds the right help article and answers only from it, how each step would be improved, and every guardrail with its weak spots. Back to the [README](../README.md). View: [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline) on the architecture page.

## Terms used on this page

| Term | In plain words |
|---|---|
| RAG (retrieval-augmented generation) | The agent first looks up the help articles, then answers only from what it found |
| Chunk | One section of a help article, stored as a unit the search can return and the agent can cite |
| Token | A piece of a word; models count text in tokens |
| Embedding | A list of 1,536 numbers that captures what a text means; texts with similar meaning get similar lists |
| Cosine similarity | A score of how close two embeddings are; higher means closer in meaning |
| Vector search | Finds chunks by meaning (pgvector, inside Postgres) |
| Keyword search | Finds chunks by their exact words (Postgres full-text search) |
| RRF (Reciprocal Rank Fusion) | Merges the two search result lists by rank position into one list |
| Gate 1 | A code check after the search: were the right documents found? |
| Gate 2 | A check after the model writes its answer: is every claim backed by a source? |
| Thresholds (tau_low, tau_high) | The two cosine cut-offs Gate 1 compares against |
| Hit rate@5 | Of the questions the articles can answer, how often the right chunk was in the top 5 results |
| MRR (mean reciprocal rank) | How high the right chunk ranks on average; 1.0 means always first |
| Precision, recall, F1 | Precision: when it acted, how often it was right. Recall: of the cases it should have caught, how many it caught. F1: one number combining the two. Macro F1: the plain average of the F1 for each outcome |
| pass^3 | A test conversation counts as passed only if it passes in all 3 runs |
| Held-out test split | Test questions kept apart from the questions used for tuning, so a score on them is fair |
| Guardrail | A rule that stops the agent doing something unsafe, whatever the model writes |
| Fail open, fail closed | What a check does when it breaks: fail open lets the request through, fail closed takes the safe path (refuse, or escalate: a ticket for the support team) |
| Redis | A fast shared store; here it holds the rate-limit counters and the turn lock for both agent replicas |
| Replica | One running copy of the agent service; two run behind the public entry |
| Signed cookie | A small token in the browser that the server signed, so it can tell its own token from a forged one |
| Idempotency | Doing the same request twice has the effect of doing it once |
| Prepare, then commit | An action is first set up and read back to the customer (prepare), and runs (commit) only after a yes on a later turn |
| Prompt injection | Text, for example inside an article, that tries to give the model orders |
| Append-only audit | A log that rows are added to and never edited or deleted |

## The pipeline at a glance

Three stages, plus evaluation, which measures all of them.

1. **Ingest (offline, on each deploy):** each help article is split at its headings into chunks, a short header is added, and each chunk is turned into an embedding and stored. Only articles that changed are embedded again.
2. **Query time (every question):** the question is turned into an embedding, two searches run (by meaning and by keyword), their results are merged and the top 5 chunks are kept. Then Gate 1 (code) checks how close the best chunk is to the question, and decides whether to trust the results.
3. **Generation (every answer):** the model writes an answer from those chunks. Gate 2 (a model advises, code decides) checks every claim, and the customer sees the answer only after it passes.
4. **Evaluation (across all three):** hit rate and MRR measure the search; Gate 1 precision, recall and F1 measure its decisions; the grounding check and pass^3 measure the answers ([Evaluation](evaluation.md#metrics)).

## The RAG pipeline

### Ingest (offline, on each deploy)

#### 3.2 Chunking choices and why

**The problem it solves:** search returns pieces of articles, not whole articles, so how they are cut decides what the model can quote. Cut badly, a rule loses the condition that makes it apply.

**What it does:** splits each of the 10 help articles at its headings, so each chunk is one section, usually one rule. The code is `services/knowledge/src/knowledge/ingest/chunker.py`.

**Why this way:** a citation then points at one whole section with its link, never at a slice that starts mid-sentence. A fixed-size window would cut rules in half.

**The rules, in order:**
- **Split by heading:** the intro, each H2 section and each H3 section become candidate chunks.
- **Merge only tiny sections, and only when safe:** a section under 50 tokens joins the previous one only if both sit under the same H2 heading and apply to the same plans; with no previous section it joins the next one. It never merges across two H2 sections or across plans. Most articles are flat lists of H2 sections, so most small sections stay on their own (for example `refund-policy#free-plan`, 14 tokens, a heading with one short line).
- **Size:** the target is 150 to 400 tokens. Any section up to 500 tokens is kept whole. A section over 500 tokens is split at paragraph or list boundaries into pieces of up to 400; a single block over 500 tokens fails the ingest instead of being cut. Chunks do not overlap.
- **A short header on each chunk** (article path, the plans the section applies to, the updated date), so a chunk that says "Step 3" still knows which article it belongs to. The header is not counted in the size.
- Tokens are counted with the cl100k_base encoding. Chunk ids are fixed by content, so re-ingesting an unchanged article changes nothing.

**Why 150 to 400 tokens:** below about 150, a chunk often loses the condition that makes a rule apply (a plan, a day limit); above 400, one chunk covers several rules and its embedding blurs them. It is a target, not a padding rule.

**What it produced** (body tokens, code facts):
- First run (27 Nov 2026, commit `7840195`): 81 chunks, smallest 14 tokens, median 69, largest 203 tokens; 5 in the 150 to 400 band, 76 under 150, none over 400.
- After the articles were edited to say every ticket needs a verified customer, a recount at `305c863`: 81 chunks, smallest 14, median 69, largest 201; 6 in the band, 75 under 150, 13 under 50, none over 400.
- So most chunks are below the target. The articles are short and written one rule per section, and the chunker keeps a section whole rather than gluing unrelated sections together.

**The trade-off:** citations are precise, but a question that needs two rules retrieves two chunks. The Gate 1 thresholds are computed on these chunks. Recommendation (not measured): merge sections up to the band, and test it if the test conversations show answers missing a neighbouring rule.

#### Embedding the chunks
- Each chunk (body plus header) is turned into an embedding by `text-embedding-3-small` (1,536 numbers). The model is a setting in [`data/models.yaml`](../data/models.yaml), so it can be swapped.
- The embeddings are stored in Postgres (`knowledge.chunks`, `vector(1536)`) with an HNSW index, which makes meaning search fast. The same rows carry a full-text index for keyword search.
- Ingest is incremental: an unchanged article costs no embedding call.

### Query time (every question)

#### Embedding the query
- Two texts are embedded in one request: the search query the model wrote, and the customer's own message. Gate 1 uses both, so its decision never rests only on the model's wording.
- Known issue F16: the first search after a long idle can time out on its single 1.2 s embedding attempt and escalate the conversation; asking again works. The 1.2 s is hard-coded in `search.py` (the `models.yaml` value is not read). The fix is designed, not merged ([Production](production.md#reliability)).

#### Hybrid search
**The problem it solves:** customers rarely use the article's words, but sometimes they paste an exact error code. One kind of search misses one of the two.

Two ways of finding the right section, run at the same time:
- **Meaning search** (vector search, pgvector with cosine similarity): finds sections whose meaning is close to the question, even when the words differ.
- **Keyword search** (Postgres full-text): finds exact words that meaning search can miss, such as an error code like `E-SSO-401`.
- Both searches see only the articles the customer's plan allows. Before verification, only public articles.

#### RRF and the top 5
- **Merging the two lists:** each chunk scores 1 / (60 + its rank) in each list, and the two are added (Reciprocal Rank Fusion). It uses rank positions, not raw scores, because the two searches score on different scales. The 60 is the standard value from the original RRF paper, not tuned here.
- The top 5 chunks are kept. Chunks containing an error code the customer named go first.
- **Two numbers, two jobs:** the RRF score picks which 5 chunks the model reads. The cosine similarity decides whether to trust them. An RRF score is only a ranking and says nothing about confidence, so Gate 1 does not use it.

#### Gate 1: were the right documents found? (code)

**The problem it solves:** a search returns its closest chunks even when none of them covers the question. Without a check, the model would answer from the closest wrong article.

**What it does:** after the search, before the model writes anything, code takes the best cosine similarity among the 5 chunks and compares it with two thresholds: tau_low 0.353 and tau_high 0.612 (code facts, in [`services/knowledge/config/retrieval_calibration.json`](../services/knowledge/config/retrieval_calibration.json), marked provisional). Each chunk's score is the higher of its similarity to the model's query and to the customer's own message.
**Two code rules run first:** an exact match on a known error code passes; an unknown error code is `none`.

**The five verdicts:**

| Verdict | When | What happens |
|---|---|---|
| `pass` | Best score at or above 0.612, or an exact error-code match | The model answers from the chunks, with a citation |
| `weak` | Between 0.353 and 0.612 | One clarifying question; a second weak search in a row escalates |
| `none` | Below 0.353, or an unknown error code | The scope check below decides: decline or escalate |
| `error` | The search itself failed | Escalate, with "I won't guess" |
| `uncalibrated` | No threshold file is loaded | Treated as weak |

**Where the thresholds come from:** they are computed from a fixed list of calibration questions, never from the demo scenarios (those are checked against the thresholds, not used to set them).
- tau_low is the midpoint of the gap between the highest-scoring off-topic question and the lowest-scoring answerable one.
- tau_high is the lower quartile of the answerable questions' scores. So, on purpose, about a quarter of fair questions score `weak` and get a clarifying question: the system asks rather than guesses.
- No standard method exists for this, so the thresholds are provisional. Every search response carries `calibration_stale` when the articles no longer match the set the thresholds were computed on.

**How well it does** (measured on 25 labelled questions, the search step alone; caveats in [Evaluation](evaluation.md#metrics)): 0 of 11 unanswerable questions were let through to an answer; when it chose to answer it was right 12 of 12 times (precision 1.00), and it let 12 of the 14 answerable questions through (recall 0.86; the other 2 got a clarifying question).

#### The scope classifier (model advises, code decides)
On a `none` verdict, a small model (Haiku) answers one question: is this off topic, or about the product but not covered by the articles? Code turns "off topic" into a fixed polite decline, and anything else, including a classifier timeout or error, into an escalation (a ticket for the support team). A customer is never declined because the classifier was down.

### Generation (every answer)

#### Drafting the answer
- The model writes the reply from those of the top 5 chunks marked relevant. Code then attaches one set of citations per answer, built from the sources the accepted claims rest on.
- On a first weak search, it writes one clarifying question instead, following a fixed instruction, and Gate 2 checks that question too. A second weak search in a row escalates.
- The reply is held, not streamed, until Gate 2 passes, so a customer never sees a sentence that is later withdrawn. The cost: the first word appears only when the whole answer is ready.

#### Gate 2: is what the model wrote supported? (model advises, code decides)

**The problem it solves:** even with the right articles in hand, a model can add a detail no article says, or promise something nobody decided.

**What it does:** runs on every draft, not only risky-looking ones. A small model (Haiku) lists each claim in the draft and the source it rests on. Code then accepts a claim only if that source is real: a relevant, unflagged chunk from this conversation, a tool result, the account details, a line the agent's code already said, or the agent's stated capabilities. Any other source makes the claim unsupported, and one unsupported claim fails the draft.

**It fails closed:** a verifier error, a timeout (5 s in chat, 3 s in voice, code facts), a cut-off reply or no time left all count as a fail. An empty claim list passes only with a stated reason (a clarifying question, small talk, or nothing to report). A draft that promises an outcome nobody decided ("I've approved your refund") never passes.

**What happens on a fail:** the first time, the draft is removed and a fixed clarifying line replaces it, with no retry. A second fail in a row hands the conversation to a person. Lines written by code (the read-back, the decline) skip Gate 2, because they are not the model's words.

**How well it does** (measured, self-graded): it accepted 233 of 237 claims across the test runs. The same model family does the checking, so this is not an independent judge, and false acceptances are not measured.

**Why two gates:** Gate 1 cannot catch a sentence the model invented; Gate 2 cannot notice a document that was never found.

## What the Gate 1 story taught

- **What happened:** the same not-in-the-docs question ("Is there an Android app?") got different Gate 1 verdicts on two runs, because the gate scored only the model's search query, and its wording varies.
- **Cause and fix:** a safety check must not depend on what the model writes, so the gate now also scores the customer's own words.
- **The limit that remains:** cosine similarity measures topic overlap, not whether the articles actually answer the question. Every article is about the product, so a question that names the product scores in the weak band even when no article answers it.
- **The decision:** for v1.0, keep the safe path: one clarifying question, then an escalation (a ticket), never an invented answer. The two test conversations that show this (G-07 and G-15) are tagged known limitations and reported apart, never counted as fixed.

## Improving the RAG pipeline

Every row below is a recommendation: not built and not measured. Latency and effort figures are estimates to be measured. Evaluation comes first because it measures every other stage, and any ingest change moves every score.

**The baseline every change is measured against** (R-01, this release, v1.0; measured; caveats in [Evaluation](evaluation.md#metrics) and [Production](production.md#latency-and-cost)):
- Test conversations: pass^3 16 of 20 (3 runs, scripted customers, graded by code).
- Gate 1 decisions: macro F1 0.774 (held-out test split 0.786, n 10); 0 of 11 unanswerable questions let through (the search step alone, top 8 results, not a full conversation).
- Search: hit rate@5 14 of 14 and MRR@8 0.964 (n 14; every answerable question already finds its chunk, so these cannot show an improvement).
- Speed and cost: model turn latency p50 3.3 s, p95 5.9 s (n 141, server side, emulated images); about $0.007 per turn (20 real-model turns).

### Evaluation and benchmarking (first: it measures every other stage)

| Idea | Today | Helps with | Trade-off |
|---|---|---|---|
| **Gate 1 graded on three outcomes** (answerable, not in docs, off topic), with precision, recall and F1 for each and a confusion matrix (a table of what it decided against what was right) | Gate 1 decides with two cosine thresholds (0.353 and 0.612, set on 15 calibration questions, provisional). We grade those decisions against 25 questions with known answers, as two outcomes, answer or decline: F1 0.923 for answering and 0.625 for declining. Declining scores low because an unsure question gets a clarifying question, which this grading counts as a miss. Overall 0.774. Measured on the search step alone, not a full conversation. | Seeing how often the gate answers, clarifies or declines wrongly, for each kind of question. It would replace macro F1 0.774 as the headline number for the gate's decisions | About 30 labelled questions per outcome, half naming the product (today 14, 7 and 4) |
| **Harder search tests** on labelled question and chunk pairs | Hit rate@5 14 of 14, MRR@8 0.964: every answerable question already finds its chunk (n 14), so these cannot show an improvement | Whether the right chunk is in the top results on questions hard enough to move the score | Labelling time |
| **Answer quality graded by an independent judge:** faithfulness (no invented claims), citation correctness, answer accuracy | The built-in grounding check accepted 233 of 237 claims, self-graded by Haiku, false acceptances unmeasured; citations graded by code in each test conversation | Whether answers stay true to the articles, judged by something other than the system itself | Judge cost, plus checking the judge against human labels |
| **More runs per test** (pass^k with a larger k) | pass^3 16 of 20 over 3 runs | Telling a real change from random variation | Each extra run costs a full eval run |
| **An improvement loop:** tune on the training questions, judge on the held-out test questions | Both test sets are split into training and test questions (search set: 15 and 10); no loop yet | Steady, measured improvement | The score is misleading if test questions leak into tuning |

### Ingest

Measured by: held-out three-outcome F1, hit rate@5 and pass^3, and whether G-20 (a fair question that today gets a clarifying question) clears tau_high. Every change here needs a re-ingest and the thresholds recomputed by today's method.

| Idea | Today | Helps with | Trade-off |
|---|---|---|---|
| **Chunking:** merge sections up to the 150 to 400 token band; keep tables and lists whole | Split by heading, no overlap: 81 chunks, median 69 tokens, 6 in the band | Sharper embeddings: answerable questions such as G-20 score higher, near-misses lower; fewer answers missing a neighbouring rule | Re-ingest and recompute thresholds; more tokens per answer |
| **Contextual retrieval:** a model-written summary of the article and section added to each chunk | A fixed header (article path, plans, updated date), with no model call | Chunks that make sense on their own | A model call per chunk at ingest. It would put the product name on every chunk, which could make more questions look relevant than are (the product-name lift in the Gate 1 story above), so it must be measured |
| **Synthetic questions per chunk** (doc2query): store the questions each chunk answers, and search those too | None | Matching how customers ask to how articles are written | A model call per chunk at ingest; the questions need review |
| **A stronger or fine-tuned embedding model,** for example `text-embedding-3-large` (3,072 numbers) | `text-embedding-3-small`, 1,536 numbers | Clearer separation between answerable and near-miss questions | Higher cost per embedding and per question, a larger index, a full re-embed and new thresholds; a setting change in `models.yaml` |

### Query time

Measured by: the three-outcome F1 and confusion matrix, pass^3, and turn latency (p50 and p95) in chat and voice.

| Step | Idea | Today | Helps with | Trade-off |
|---|---|---|---|---|
| Query | **Query rewriting:** HyDE (search with a hypothetical answer instead of the question) or several rewordings of the question | The model writes the query; the customer's own words are scored too, in the same embedding request | Finding the right chunk for vague or short questions | An extra model call; it brings back model wording, so the customer's words stay in the score |
| Embedding call | **A longer deadline with one retry for passing errors** (F16) | One 1.2 s attempt with no retry after a timeout (a fast passing failure is retried once if 2.5 s of budget remain), so a slow first call after a long idle escalates | No escalations caused by a cold start | A slightly longer worst-case search; it changes the service contract, so it needs a recorded decision |
| Search | **Tune the number of results and the merge;** BM25 (a standard keyword-scoring formula) for keyword search | Meaning search plus Postgres full-text (`ts_rank_cd`), RRF with 60, top 5, filtered by plan | Finding the right chunk more often | Small; must be measured |
| Rerank | **A reranker** (a cross-encoder: a model that reads the question and a chunk together and scores "does this chunk answer it") on the top results | None (not built) | Telling "on topic" from "actually answers it", which cosine cannot: G-20, and the Android question (G-07 and G-15), which could then get "not in our docs" straight away | About +100 to 300 ms per search, one dependency, its own thresholds; it fits the 3.0 s search budget (code fact). Trigger to build it: the right chunk outside the top 3 in more than 2 answerable test questions |
| Decision (Gate 1) | **Thresholds set by a target error rate** over three outcomes, for example "answer a not-in-docs question at most 5% of the time" | tau_low 0.353 (a midpoint) and tau_high 0.612 (a lower quartile), provisional | Consistent `none`, `weak` and `pass` verdicts set by a stated target | Cheap, but it cannot fix the overlap: near-miss and answerable questions both score 0.45 to 0.58. With few answerable training questions, even zero observed errors leaves a wide margin of doubt |
| Decision (Gate 1) | **A decision model:** a small model judges "is this answerable from these chunks" | None | The strongest answerability signal; G-07 and G-15 could then stop being known limitations | About +0.5 to 1.5 s per search and another model to calibrate. Voice is tightest (3.0 s search budget, 3 s verifier timeout), so voice may afford only the reranker |

### Generation

Measured by: pass^3, how often Gate 2 rejects a draft, an independent faithfulness judge (planned above), and turn latency.

| Idea | Today | Helps with | Trade-off |
|---|---|---|---|
| **Re-check a rejected claim once, or drop only the unsupported sentence** (F18) | One rejected claim replaces the whole reply with a clarifying line, with no retry. This is why three test conversations pass in some runs and fail in others | Fewer good answers lost to a false alarm | One more verifier call on a rejection; it must keep "no unsupported claim is ever shown" |
| **A verifier rule for instructions to the customer,** such as "use the card on screen" | Such a sentence can be marked unsupported and end in a clarifying question | Fewer needless clarifying questions | A verifier prompt change, which needs a real-model test |
| **Citations per sentence:** each sentence names the chunk or fact it rests on | One set of citations per answer; Gate 2 checks each claim | Grounding the customer can check line by line | Longer drafts and a stricter verifier |
| **Context ordering and trimming:** the strongest chunk first, weak chunks dropped | The model sees only chunks marked relevant | Answer quality and fewer tokens | Small; must be measured |
| **A faster or cheaper verifier model** | Haiku checks every draft (timeouts 5 s chat, 3 s voice) | Speed and cost | A weaker verifier may miss unsupported claims; switch only if the grounding check holds |
| **Streaming drafts** instead of held answers | Held until Gate 2 passes (decided: no customer sees a withdrawn sentence) | The answer feels faster | A streamed sentence could be one Gate 2 later rejects |

### Order of work

1. **The benchmark** (evaluation).
2. **Chunking,** the cheapest ingest change.
3. **A reranker** (query time).
4. **The embedding model** (ingest).
5. **Generation fixes** (F18 first) alongside, because they do not move search scores.

Each step is checked on the held-out test questions before the next one starts; all of it is planned for the next release. The other rows (contextual retrieval, synthetic questions, query rewriting, threshold targets, a decision model) are not ranked: they are options at their stage, each to earn its place on the benchmark first.

### Considered and rejected for now

- **Removing the product name from the scored text:** it would fix the Android question (G-07) only, as a keyword rule for one word, which is a patch; the shared-vocabulary problem is general.
- **Corpus-centred cosine** (subtracting the average of all chunk embeddings before scoring): it removes the product-name lift, but the same threshold method then lowers tau_low too, so G-07 stays weak and more answerable questions turn weak.

The core trade-offs across the pipeline: precision against speed and cost, and safety first (clarify, then escalate) against answering immediately.

## Guardrails at a glance

View: [agent internals](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#agent-internals).

**The problem they solve:** this agent can refund money and read account details. A model can be talked into things: a customer, a pasted message or a line hidden in an article can ask it to skip a check, name a bigger amount or reveal someone else's data. If the rules lived only in the prompt, one clever message could get past them.

**What they do:** the model never holds the keys.
- It cannot see a PIN.
- It cannot see or call a tool that is not allowed in this state (for example, before the customer is verified).
- It cannot name the account, the role or the amount; those come from core's records.
- It has no tool that changes anything. A change happens only in code, after the customer says yes on a later turn.

**Three kinds of enforcement,** named in the last column of the table:
- **Code:** plain program logic. Nothing the model writes can change it.
- **Model advises, code decides:** a small model gives an answer, and code turns it into a fixed outcome. If the model fails, code takes the safe outcome.
- **A prompt:** an instruction to a model that nothing in code checks. Only one guardrail is of this kind (see the weak spots below).

**How to read the table:** each row is one layer a request passes through, from the public entry to the money. "What it stops" names each risk, and the brackets say how in plain words.

| Layer | What it stops | Enforced by |
|---|---|---|
| Edge | Direct calls to internal services (the public entry routes only to the web app and the agent; core, knowledge, Postgres and Redis are never reachable from outside); oversized bodies (64 KiB); strangers spending model budget (access code and signed cookie: a visitor enters the demo code once and gets a cookie the server can prove it issued); cross-site posts (Origin check: a request that names another website as its origin is refused); guessed session ids (a session belongs to the visitor whose cookie opened it; anyone else gets "not found") | Code |
| Rate limits | Loops and scripts (caps on turns, sessions and voice calls per session or per IP; table in [Production](production.md#security-and-audit)); limits fail open if Redis is down (the request is allowed and a warning is logged, so an outage of the counter does not block customers), the turn lock fails closed (the turn is refused, so two turns can never run at once) | Code |
| Input | Overlong or malformed requests (2,000 characters); double submits (replay by `client_turn_id`: every message carries an id from the browser, so a resend gets the first answer back instead of running twice); two tabs racing a commit (turn lock: only one turn per conversation runs at a time; a second gets a conflict); a PIN reaching the model, logs or traces (scanner, then masking: PIN-like numbers are found and masked before the text goes anywhere; a PIN typed in chat is refused before the model runs) | Code |
| Identity | PIN guessing (3 failures lock the session, 5 in 15 minutes lock the account); rebinding to another person (a session verified as one person cannot switch to another); stale verification (120 minutes, then the customer verifies again) | Code, in core |
| Retrieval | Answering from a poor match (Gate 1); off-topic answers (scope classifier); prompt injection inside articles (text that tries to give the model orders: everything the model reads is wrapped as untrusted data; a suspicious chunk is flagged and can never be a claim's source) | Code; the classifier is model advises, code decides |
| Tools | Hidden tools (the model is shown only the tools its verification state and role allow, and a call to any other is blocked); endless searching (at most 8 tool calls and 3 searches per turn); two prepares in one turn (only one action can be set up per turn); retried effects (idempotency: a retried change carries the same key, so it takes effect once) | Code |
| Output | Unsupported claims and promises (Gate 2, fail closed: an error or a timeout counts as a fail); a wrong answer flashing on screen (held answer: shown only after Gate 2 passes); citations to unused sources (code builds the citations from the sources the accepted claims rest on) | Model advises, code decides |
| Money | Who (verification), how much (core's rules, the amount from core's records), when (a strict yes on a later turn, 10-minute expiry: the Confirm button, or a reply made only of plain yes words such as "yes" or "go ahead", to an offer that is still open); one commit module (only one module holds the key that can commit); append-only audit (rows are added, never edited or deleted) | Code, in core |
| Escalation | Anonymous tickets (every ticket needs a verified customer); duplicate tickets (each ticket has a fixed key, so a repeat does not open a second one); improvised apologies (fixed lines per reason) | Code |
| Resilience | A single provider error (1 retry), a provider outage (fallback model: a second model takes the turn), a transient core error (tool retry table: each tool has its own retry count), a replica crash (health checks take a failed replica out of rotation; a sweep marks the turns it was running as failed, so the customer can try again instead of waiting) | Code |

**The evidence** (measured; caveats in [Evaluation](evaluation.md#metrics)):
- Gate 1 let 0 of 11 unanswerable questions through to an answer (the search step alone).
- Gate 2 accepted 233 of 237 claims (self-graded; false acceptances are not measured).
- The agent escalated in 4 of 4 escalation cases in every run, with 0 unwanted escalations in 51 case-runs. Only 4 distinct cases, all escalations triggered by code rules.

### Weak spots, stated plainly

These are the limits that remain, each with what covers it today.

- **Voice relay is a prompt rule.**
  - The rule: "Pass every question to the agent and read the answer word for word." It is an instruction to the Realtime model (the voice model that speaks to the customer).
  - Why it is weak: `tool_choice` is `auto` (the model decides whether to call the agent), so nothing in code forces the call or checks the spoken words.
  - What covers it: the voice prompt holds no policy facts, the model sees only this caller's own conversation, and its only tool is the relay to the agent, so a skip can produce unchecked words, never an action or another customer's data. The browser posts the transcript best effort; a paraphrase is not blocked live. How often it happens is not measured.
  - Proposed fix: Gate 3, a relay gate that switches `tool_choice` to `required` for the next response after a missed relay, then back to `auto` (designed, not built; [Voice](architecture.md#voice)).
  - This is the only built guardrail that is prompt only.
- **The injection flag is a flag, not a filter.**
  - It is a phrase list.
  - The flagged chunk still reaches the model.
  - The defence is the untrusted-data wrapper plus Gate 2's source rule (a flagged chunk can never back a claim).
- **The PIN scanner has known misses:** crafted encodings and rare natural forms.
  - It is defence in depth (a second layer, not the main one).
  - The control is the secure card: a masked form whose PIN goes to core only, never into the conversation ([posture table](production.md#production-posture)).
- **The CI import guard is narrow:** it scans only tool modules, checking they never import the commit code.
  - The stronger guarantee is core's token scopes: the token the tools use has no commit scope.
