# RAG and guardrails

The retrieval-augmented generation (RAG) pipeline from chunking to the two gates, what the Gate 1 story taught, how the pipeline would be improved, and every guardrail layer with its weak spots. Back to the [README](../README.md). View: [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline) on the architecture page.

## The pipeline at a glance

The pipeline has three stages, and evaluation measures all of them. View: [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline).

1. **Ingest (offline, on each deploy; only changed articles are re-embedded):** split each article by heading, add a fixed context header, embed each chunk, store the vector and a full-text index.
2. **Query time (every question):** embed the model's query and the customer's own words in one request, run a vector search and a keyword search in parallel, fuse the two lists by RRF and keep the top 5; then Gate 1 (code) judges whether the right documents were found, from how similar the best chunk is to the question.
3. **Generation (every answer):** the model drafts from the chunks it was given; Gate 2 (a model advises, code decides) checks every claim, and the answer is held until it passes.
4. **Evaluation (across all three):** retrieval hit rate and MRR measure ingest and search, Gate 1 precision, recall and F1 measure the decision, the grounding check and pass^3 measure generation ([Evaluation](evaluation.md#metrics)).

## The RAG pipeline

### Ingest (offline, on each deploy)

#### 3.2 Chunking choices and why
Chunks follow the help articles' own structure instead of a fixed window. The chunker (`services/knowledge/src/knowledge/ingest/chunker.py`) works in this order:

- Split by heading: the intro, each H2 body and each H3 section become candidate chunks. A section is one idea an agent can quote, so a citation points at one section (with its source link), not at a slice that starts mid-sentence.
- Merge small sections, within limits. A section under 50 tokens joins the previous section only if both sit under the same H2 and apply to the same tiers; with no previous section it joins the next one. It never merges across two H2 sections or across tiers. Most articles are flat lists of H2 sections, so most small sections stay on their own (for example `refund-policy#free-plan`, 14 tokens, a heading with one short line).
- Aim for chunks of 150 to 400 tokens; any section up to 500 tokens is kept whole. Split only a section over 500 tokens, at paragraph or list boundaries and up to 400 tokens; one block over 500 tokens fails the ingest instead of being cut. No overlap between chunks.
- Add a short context header to the embedded text (article path, the tiers the section applies to, updated date), so a chunk that says "Step 3" still knows which article it belongs to. The header is not counted in the body size.
- Tokens are counted with the cl100k_base encoding. Chunk ids are deterministic, so a re-ingest of an unchanged article changes nothing.

Why 150 to 400: below about 150 tokens a chunk often lacks the condition that makes a rule apply (a tier, a day limit); above 400 one chunk covers several rules and the embedding blurs them. The range is a target, not a padding rule.

What the chunker produced from the 10 articles in `data/articles` (body tokens, code facts): on the first run (27 Nov 2026, commit `7840195`), 81 chunks, smallest 14 tokens, median 69, largest 203 tokens; 5 in the 150 to 400 band, 76 under 150, none over 400. After the article edits that made every ticket need a verified customer, a recount at `305c863` gives 81 chunks, smallest 14, median 69, largest 201; 6 in the band, 75 under 150, 13 under 50, none over 400. So most chunks sit below the target: the articles are short and written one rule per section, and the chunker keeps a section whole rather than gluing unrelated sections together. The effect is precise citations; the cost is that a question needing two rules retrieves two chunks. The Gate 1 thresholds are computed on these chunks, by the method described under Gate 1 below. Recommendation (not measured): merge sections up to the band, and test it if the golden set shows answers missing a neighbouring rule.

#### Embedding the chunks
- Every chunk (body plus its context header) is embedded with `text-embedding-3-small` (1,536 dimensions), a role in [`data/models.yaml`](../data/models.yaml). Vectors are stored in `knowledge.chunks` as `vector(1536)` with an HNSW cosine index; the same rows carry a `tsvector` with a GIN index for the keyword search.
- Ingest is incremental: unchanged articles cost no embedding call.

### Query time (every question)

#### Embedding the query
- At query time the model's search query and the customer's own message are embedded in one request, so Gate 1 does not depend only on model-written text.
- Known issue F16: the first search after a long idle can time out on its single embedding attempt (1.2 s, hard-coded in `search.py`; the `models.yaml` value is not read) and escalate; asking again works. The fix is designed, not merged ([Production](production.md#reliability)).

#### Hybrid search
- Two SQL queries run in parallel in Postgres: a vector search (pgvector HNSW, cosine) and a keyword search (Postgres full-text). Both are filtered by plan tier in code: an unverified search sees only public articles.
- Why both: an error code such as `E-SSO-401` matches by keyword; a paraphrase matches by meaning.

#### RRF and the top 5
- The two ranked lists are fused in Python by Reciprocal Rank Fusion (RRF): each chunk scores 1 / (60 + rank) in each list, summed. RRF uses ranks, not raw scores, because the two searches score on different scales. The constant k = 60 is the default from the original RRF paper, not tuned here.
- The top 5 chunks are kept, with chunks that carry an error code the customer named sorted first.
- **Two numbers, two jobs:** the RRF score decides which 5 chunks the model reads; the cosine decides whether to trust them. An RRF score says nothing about confidence, so Gate 1 does not use it.

#### Gate 1: were the right documents found? (code)
- A pure function in the knowledge service. It takes the best cosine among the 5 chunks the model will see and compares it with two thresholds: tau_low 0.353 and tau_high 0.612 (code facts, [`services/knowledge/config/retrieval_calibration.json`](../services/knowledge/config/retrieval_calibration.json), marked provisional).
- Two code rules run first: an exact match on a known error code passes; an unknown error code is `none`.
- Five verdicts: `pass` (answer with a citation), `weak` (one clarifying question; a second weak search in a row escalates), `none` (the scope check below), `error` (search down: escalate, "I won't guess") and `uncalibrated` (treated as weak).
- The gate scores each chunk by the higher of the model query's cosine and the customer's own words, so the verdict no longer depends only on model-written text. Query and message go in one embedding request.
- **Where the thresholds come from:** computed over the generic probe set only (a fixed list of test questions, not the demo scenarios), tau_low is the midpoint of the gap between the highest off-topic probe score and the lowest answerable probe score; tau_high is the lower quartile of the answerable probe scores. The demo scenario questions are checked against the thresholds, never used to set them. By construction about a quarter of answerable probes score weak and get a clarifying question: a deliberate "ask rather than guess" trade. No standard calibration method exists for this; the thresholds are provisional, and every search response carries `calibration_stale` when the corpus no longer matches the one they were set on.

#### The scope classifier (model advises, code decides)
On a `none` verdict a Haiku call answers one question: off-topic, or about the product but not covered? Code turns "off-topic" into a fixed polite decline, and anything else, including a classifier timeout or error, into an escalation. A customer is never declined because the classifier was down.

### Generation (every answer)

#### Drafting the answer
- The agent model writes the reply from those of the top 5 chunks marked relevant. On a first weak search it writes one clarifying question instead, from a fixed instruction, and Gate 2 checks that too; a second weak search in a row escalates. Citations are given at answer level.
- The reply is held, not streamed, until Gate 2 passes, so a customer never sees a sentence that is later withdrawn. The cost is that time to first token equals the full turn time.

#### Gate 2: is what the model wrote supported? (model advises, code decides)
- Runs on every model draft, not only drafts that look risky. A Haiku verifier lists each claim and its source. Code accepts a claim only if its source is a relevant, unflagged chunk in the session's evidence, a tool result, the account context, a line the agent's code already said, or the agent's stated capabilities. Any other source makes the claim unsupported.
- Fails closed: a verifier error, a timeout (5 s chat, 3 s voice, code facts), a cut-off reply or no time left all count as a fail. An empty claim list passes only with a stated reason (a clarifying question, plain conversation, or no information to give). A draft that promises an outcome nobody decided ("I've approved your refund") never passes.
- First fail: the draft is removed and a fixed clarifying line replaces it. Second fail in a row: a ticket. Lines written by code (the read-back, the decline) skip Gate 2 because they are not the model's words.
- Gate 1 cannot catch an invented sentence; Gate 2 cannot notice a document that was never found. That is why there are two.

## What the Gate 1 story taught

- **What happened:** the same not-in-the-docs question ("Is there an Android app?") got different Gate 1 verdicts on two runs, because the gate scored the model's search query, whose wording varies.
- **Cause and fix:** a safety gate must not depend on model-written input, so the gate now also scores the customer's own words.
- **The limit that remains:** cosine measures topic overlap, not answerability. Every article is about the product, so a question naming the product lands in the weak band even when the docs do not answer it.
- **The decision:** keep the safe path for v1.0, one clarifying question then a ticket, never an invented answer. The golden cases G-07 and G-15 are tagged known limitations and reported apart, never counted as fixed.

## Improving the RAG pipeline

Every row is a recommendation, not built and not measured. Latency and effort figures are estimates to be measured, not results. Evaluation comes first because it measures every other stage, and an ingest change moves every score.

**The R-01 (this release, v1.0) baseline every change is measured against** (measured; each caveat is in [Evaluation](evaluation.md#metrics) and [Production](production.md#latency-and-cost)): pass^3 16 of 20 (3 runs, scripted customers, graded by code); Gate 1 macro F1 0.774 (held-out test split 0.786, n 10); 0 of 11 unanswerable queries let through (a batch on the search step alone, top 8 results, not a full conversation); hit rate@5 14 of 14 and MRR@8 0.964 (saturated, n 14); model turn latency p50 3.3 s, p95 5.9 s (n 141, server side, emulated images); about $0.007 per turn (20 real-model turns).

### Evaluation and benchmarking (first: it measures every other stage)

| Idea | Today | Helps with | Trade-off |
|---|---|---|---|
| **Gate 1 as a three-class classifier:** per-class precision, recall and F1 (answerable, not in docs, off topic) and a confusion matrix | Gate 1 decides with two cosine thresholds (0.353 and 0.612, set on 15 test questions, provisional). We grade those decisions against 25 questions with known answers, as two outcomes, answer or decline: F1 0.923 for answering and 0.625 for declining. Declining scores low because an unsure question gets a clarifying question, which this grading counts as a miss. Overall 0.774. Measured on the search step alone, not a full conversation. | How often the gate answers, clarifies or declines wrongly, per class. It becomes the baseline: three-class F1 and the confusion matrix replace macro F1 0.774 as the headline retrieval number | About 30 labelled questions per class, half naming the product (today 14, 7 and 4) |
| **Harder retrieval metrics** on labelled question and chunk pairs | Hit rate@5 14 of 14, MRR@8 0.964: saturated on n 14, so it cannot show an improvement | Whether the right chunk is in the top k on questions hard enough to move | Labelling time |
| **Generation metrics from an independent judge:** faithfulness, citation correctness, answer accuracy | The built-in grounding check accepted 233 of 237 claims, self-graded by Haiku, false acceptances unmeasured; citations graded by code per golden case | Whether answers stay true to the docs, judged by something other than the system itself | Judge cost, plus calibrating the judge against human labels |
| **pass^k over more runs** | pass^3 16 of 20 over 3 runs | Telling a real change from sampling noise | k times the eval cost |
| **Eval-driven loop:** tune on train, judge on the held-out test split | The golden and retrieval sets are split train and test (retrieval: 15 and 10); no loop yet | Steady, measured improvement | Overfitting if the test split leaks |

### Ingest

Measured by: held-out three-class F1, hit rate@5 and pass^3, and whether G-20 clears tau_high. Every change here needs a re-ingest and a recalibration by the same threshold method as today.

| Idea | Today | Helps with | Trade-off |
|---|---|---|---|
| **Chunking:** merge sections up to the 150 to 400 token band; keep tables and lists whole | Split by heading, no overlap: 81 chunks, median 69 tokens, 6 in the band | Sharper vectors: answerable questions such as G-20 score higher, near-misses lower; fewer answers missing a neighbouring rule | Re-ingest and recalibrate; more tokens per answer |
| **Contextual retrieval:** a model-written document and section summary prepended to each chunk | A fixed context header (article path, tiers, updated date), with no model call | Chunks that make sense out of context | A model call per chunk at ingest; the product name on every chunk could raise the product-name lift, so it must be measured |
| **Synthetic questions per chunk** (doc2query): embed the questions each chunk answers | None | Matching customer-style questions to answer-shaped text | A model call per chunk at ingest; the questions need review |
| **A stronger or fine-tuned embedding model,** for example `text-embedding-3-large` (3,072 dimensions) | `text-embedding-3-small`, 1,536 dimensions | Better separation between answerable and near-miss questions | Higher cost per embedding and per query, a larger index, a full re-embed and recalibration; a config change in `models.yaml` |

### Query time

Measured by: the three-class F1 and confusion matrix, pass^3, and turn latency p50 and p95 per channel.

| Stage | Idea | Today | Helps with | Trade-off |
|---|---|---|---|---|
| Query | **Query rewriting:** HyDE (embed a hypothetical answer) or multi-query | The model writes the query; the customer's own words are scored too, in one embedding request | Recall on vague or short questions | An extra model call; it reintroduces model wording, so the customer's words stay in the score |
| Embedding call | **A longer deadline with one retry for transient errors** (F16) | One 1.2 s attempt with no retry after a timeout (a fast transient failure is retried once if 2.5 s of budget remain), so a slow first call after a long idle escalates | No escalations caused by a cold start | A slightly longer worst-case search; needs a contract decision entry |
| Retrieval | **Tune k and the fusion;** true BM25 for the keyword leg | pgvector cosine plus Postgres full-text (`ts_rank_cd`), RRF k = 60, top 5, filtered by plan tier | Finding the right chunk more often | Small; must be measured |
| Rerank | **A cross-encoder reranker** scoring "does this chunk answer this question" on the top k | None (not built) | Answerability, the gap cosine cannot close: G-20, and G-07 and G-15, which could then get "not in our docs" straight away | About +100 to 300 ms per search, one dependency, its own calibration; it fits the 3.0 s search budget (code fact). Trigger to build it: the gold chunk outside the top 3 in more than 2 answerable test cases |
| Decision (Gate 1) | **Thresholds by target error rates** over three classes, for example "answer a not-in-docs question at most 5% of the time" | tau_low 0.353 (a midpoint) and tau_high 0.612 (a lower quartile), provisional | Consistent `none`, `weak` and `pass` verdicts set by a stated target | Cheap, but it cannot fix the overlap between near-miss and answerable scores (0.45 to 0.58); with few answerable training cases, a zero observed error still leaves a wide upper bound |
| Decision (Gate 1) | **A decision or answerability model:** a small judge decides "answerable" | None | The strongest "is this answerable" signal; the known-limitation tags on G-07 and G-15 (clarify, then hand over) could then clear | About +0.5 to 1.5 s per search and another model to calibrate; voice is tightest (3.0 s search budget, 3 s verifier timeout), so voice may afford only the reranker |

### Generation

Measured by: pass^3, the Gate 2 rejection rate, an independent faithfulness judge (planned above), and turn latency.

| Idea | Today | Helps with | Trade-off |
|---|---|---|---|
| **Re-check a rejected claim once, or drop only the unsupported sentence** (F18) | One rejected claim replaces the whole reply with a clarifying line, with no retry; this causes the three flaky golden cases | Fewer good answers lost to a false alarm | One more verifier call on a rejection; it must keep "no unsupported claim shown" |
| **A verifier rule for instructions to the customer,** such as "use the card on screen" | Such a sentence can be marked unsupported and end in a clarifying question | Fewer needless clarifying questions | A verifier prompt change, which needs real-model proof |
| **Claim-level citations:** each sentence carries the chunk or fact it rests on | Citations at answer level; Gate 2 checks each claim | Precise grounding the customer can check | Longer drafts and a stricter verifier |
| **Context ordering and trimming:** the strongest chunk first, weak chunks dropped | The model sees only chunks marked relevant | Answer quality and fewer tokens | Small; must be measured |
| **A faster or cheaper verifier model** | Haiku checks every draft (timeouts 5 s chat, 3 s voice) | Latency and cost | A weaker verifier may miss unsupported claims; switch only if the grounding check holds |
| **Streaming drafts** instead of held answers | Held until Gate 2 passes (decided: no customer sees a withdrawn sentence) | Perceived speed | A streamed sentence could be one Gate 2 later rejects |

### Order of work

1. **The benchmark** (evaluation).
2. **Chunking,** the cheapest ingest change.
3. **A reranker** (query time).
4. **The embedding model** (ingest).
5. **Generation refinements** (F18 first) alongside, because they do not move retrieval scores.

Each step is checked on the held-out split before the next one starts (planned for the next release). The other rows (contextual retrieval, synthetic questions, query rewriting, threshold calibration, a decision model) are not ranked: they are options at their stage, each to earn its place on the benchmark first.

### Considered and rejected for now

- **Stripping the product name from the scored text:** it would fix G-07 only, as a keyword rule for one word (a patch); the shared-vocabulary problem is general.
- **Corpus-centred cosine** (subtract the corpus mean vector): it removes the product-name lift, but by the same calibration method tau_low falls too, so G-07 stays weak and more answerable questions turn weak.

The core trade-offs across the pipeline: precision against latency and cost, and safety first (clarify, then escalate) against answering immediately.

## Guardrails at a glance

View: [agent internals](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#agent-internals).

The model never holds the keys: it cannot see a PIN, cannot see or call a tool it is not allowed in this state, cannot name the account, role or amount, and has no tool that changes anything.

| Layer | What it stops | Enforced by |
|---|---|---|
| Edge | Direct calls to internal services; oversized bodies (64 KiB); strangers spending model budget (access code and signed cookie); cross-site posts (Origin check); guessed session ids | Code |
| Rate limits | Loops and scripts (table in [Production](production.md#security-and-audit)); limits fail open if Redis is down, the turn lock fails closed | Code |
| Input | Overlong or malformed requests (2,000 characters); double submits (replay by `client_turn_id`); two tabs racing a commit (turn lock); a PIN reaching the model, logs or traces (scanner, then masking; a PIN typed in chat is refused before the model runs) | Code |
| Identity | PIN guessing (3 failures lock the session, 5 in 15 minutes lock the account); rebinding to another person; stale verification (120 minutes) | Code, in core |
| Retrieval | Answering from a poor match (Gate 1); off-topic answers (scope classifier); prompt injection inside articles (everything the model reads is wrapped as untrusted data; a suspicious chunk is flagged and can never be a claim's source) | Code; the classifier is model advises, code decides |
| Tools | Hidden tools; endless searching; two prepares in one turn; retried effects | Code |
| Output | Unsupported claims and promises (Gate 2, fail closed); a wrong answer flashing on screen (held answer); citations to unused sources | Model advises, code decides |
| Money | Who (verification), how much (core's rules, the amount from core's records), when (a strict yes on a later turn, 10-minute expiry); one commit module; append-only audit | Code, in core |
| Escalation | Anonymous tickets (every ticket needs a verified customer); duplicate tickets; improvised apologies (fixed lines per reason) | Code |
| Resilience | A single provider error (1 retry), a provider outage (fallback model), a transient core error (tool retry table), a replica crash (health checks, sweep of killed turns) | Code |

### Weak spots, stated plainly

- **Voice relay is a prompt rule.** "Pass every question to the agent and read the answer word for word" is an instruction to the Realtime model; `tool_choice` is `auto`, so nothing in code forces the call or checks the spoken words. The transcript is recorded, but a paraphrase is not blocked live. This is the only built guardrail that is prompt only.
- **The injection flag is a flag, not a filter.** It is a phrase list. The flagged chunk still reaches the model; the defence is the untrusted-data wrapper plus Gate 2's source rule.
- **The PIN scanner has known misses:** crafted encodings and rare natural forms. It is defence in depth; the secure card is the control ([posture table](production.md#production-posture)).
- **The CI import guard is narrow:** it scans only tool modules. The stronger guarantee is core's token scopes.
