# RAG and guardrails

The retrieval-augmented generation (RAG) pipeline from chunking to the two gates, what the Gate 1 story taught, how the pipeline would be improved, and every guardrail layer with its weak spots. Back to the [README](../README.md). View: [RAG pipeline](https://claude.ai/artifact/YYxaadbfmyhGWvLhtpReoY#rag-pipeline) on the architecture page.

## The pipeline at a glance

1. **Ingest (once per article change):** split each article by heading, add a short context header, embed each chunk, store the vector and a full-text index.
2. **Search (every question):** embed the model's query and the customer's own words, run a vector search and a keyword search in parallel, fuse the two lists by RRF, keep the top 5.
3. **Gate 1 (code):** were the right documents found? The best cosine against two thresholds gives a verdict.
4. **Draft:** the model writes from the chunks it was given.
5. **Gate 2 (a model advises, code decides):** is every claim in the draft supported? The answer is held until it passes.

## The RAG pipeline

#### 3.2 Chunking choices and why
Chunks follow the help articles' own structure instead of a fixed window. The chunker (`services/knowledge/src/knowledge/ingest/chunker.py`) works in this order:

- Split by heading: the intro, each H2 body and each H3 section become candidate chunks. A section is one idea an agent can quote, so a citation points at one section (with its source link), not at a slice that starts mid-sentence.
- Merge small sections, within limits. A section under 50 tokens joins the previous section only if both sit under the same H2 and apply to the same tiers; with no previous section it joins the next one. It never merges across two H2 sections or across tiers. Most articles are flat lists of H2 sections, so most small sections stay on their own (for example `refund-policy#free-plan`, 14 tokens, a heading with one short line).
- Aim for chunks of 150 to 400 tokens; any section up to 500 tokens is kept whole. Split only a section over 500 tokens, at paragraph or list boundaries and up to 400 tokens; one block over 500 tokens fails the ingest instead of being cut. No overlap between chunks.
- Add a short context header to the embedded text (article path, the tiers the section applies to, updated date), so a chunk that says "Step 3" still knows which article it belongs to. The header is not counted in the body size.
- Tokens are counted with the cl100k_base encoding. Chunk ids are deterministic, so a re-ingest of an unchanged article changes nothing.

Why 150 to 400: below about 150 tokens a chunk often lacks the condition that makes a rule apply (a tier, a day limit); above 400 one chunk covers several rules and the embedding blurs them. The range is a target, not a padding rule.

What the chunker produced from the 10 articles in `data/articles` (body tokens, code facts): on the first run (27 Nov 2026, commit `7840195`), 81 chunks, smallest 14 tokens, median 69, largest 203 tokens; 5 in the 150 to 400 band, 76 under 150, none over 400. After the D-070 article edits, a recount at `305c863` gives 81 chunks, smallest 14, median 69, largest 201; 6 in the band, 75 under 150, 13 under 50, none over 400. So most chunks sit below the target: the articles are short and written one rule per section, and the chunker keeps a section whole rather than gluing unrelated sections together. The effect is precise citations; the cost is that a question needing two rules retrieves two chunks. The Gate 1 thresholds are computed on these chunks (D-052, D-053). Recommendation (not measured): merge sections up to the band, and test it if the golden set shows answers missing a neighbouring rule.

#### Embedding
- Every chunk (body plus its context header) is embedded with `text-embedding-3-small` (1,536 dimensions), a role in [`data/models.yaml`](../data/models.yaml) (D-024). Vectors are stored in `knowledge.chunks` as `vector(1536)` with an HNSW cosine index; the same rows carry a `tsvector` with a GIN index for the keyword search.
- Ingest is incremental: unchanged articles cost no embedding call.
- At query time the model's search query and the customer's own message are embedded in one request (D-084).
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
- Since D-084 the gate scores each chunk by the higher of the model query's cosine and the customer's own words, so the verdict no longer depends only on model-written text. Query and message go in one embedding request.
- **Where the thresholds come from:** computed over the generic probe set only, tau_low is the midpoint of the gap between the highest off-topic probe score and the lowest answerable probe score; tau_high is the lower quartile of the answerable probe scores (D-052, D-053). By construction about a quarter of answerable probes score weak and get a clarifying question: a deliberate "ask rather than guess" trade. No standard calibration method exists for this; the thresholds are provisional, and every search response carries `calibration_stale` when the corpus no longer matches the one they were set on.

#### The scope classifier (model advises, code decides)
On a `none` verdict a Haiku call answers one question: off-topic, or about the product but not covered? Code turns "off-topic" into a fixed polite decline, and anything else, including a classifier timeout or error, into an escalation. A customer is never declined because the classifier was down.

#### Gate 2: is what the model wrote supported? (model advises, code decides)
- Runs on every model draft (D-064). A Haiku verifier lists each claim and its source. Code accepts a claim only if its source is a relevant, unflagged chunk in the session's evidence, a tool result, the account context, a line the agent's code already said, or the agent's stated capabilities. Any other source makes the claim unsupported.
- Fails closed: a verifier error, a timeout (5 s chat, 3 s voice, code facts), a cut-off reply or no time left all count as a fail. An empty claim list passes only with a stated reason (D-069). A draft that promises an outcome nobody decided ("I've approved your refund") never passes.
- First fail: the draft is removed and a fixed clarifying line replaces it. Second fail in a row: a ticket. Lines written by code (the read-back, the decline) skip Gate 2 because they are not the model's words.
- Gate 1 cannot catch an invented sentence; Gate 2 cannot notice a document that was never found. That is why there are two.

## What the Gate 1 story taught (D-083, D-084)

- **What happened:** the same not-in-the-docs question ("Is there an Android app?") got different Gate 1 verdicts on two runs, because the gate scored the model's search query, whose wording varies.
- **Cause and fix:** a safety gate must not depend on model-written input, so the gate now also scores the customer's own words (D-084).
- **The limit that remains:** cosine measures topic overlap, not answerability. Every article is about the product, so a question naming the product lands in the weak band even when the docs do not answer it.
- **The decision:** keep the safe path for v1.0, one clarifying question then a ticket, never an invented answer. The golden cases G-07 and G-15 are tagged known limitations and reported apart, never counted as fixed (D-083).

## Improving the RAG pipeline

Every row is a recommendation, not built and not measured. Latency and effort figures are estimates to be measured, not results. The order is the order of work: each step is checked on the held-out split before the next starts, because any ingest change moves every score. Rows without a rank are not in that order; they are options at their stage, each to earn its place on the benchmark first.

**The R-01 baseline every change is measured against** (measured; each caveat is in [Evaluation](evaluation.md#metrics) and [Production](production.md#latency-and-cost)): pass^3 16 of 20 (3 runs, scripted customers, graded by code); Gate 1 macro F1 0.774 (held-out test split 0.786, n 10); 0 of 11 unanswerable queries let through (a batch on the search endpoint at k = 8, not the turn path); hit rate@5 14 of 14 and MRR@8 0.964 (saturated, n 14); model turn latency p50 3.3 s, p95 5.9 s (n 141, server side, emulated images); about $0.007 per turn (20 real-model turns).

| Rank | Improvement (stage) | What it targets (expected, not measured) | Cost (estimate) | How it is measured against R-01 |
|---|---|---|---|---|
| 1 | **A benchmark first** (evaluation): Gate 1 as a three-class classifier (answerable, not in docs, off topic) with per-class precision, recall and F1 and a confusion matrix; hit rate@5 and MRR on labelled question and chunk pairs; pass^k over more runs; tune on train, judge on a held-out split | Today's calibration has two classes and a small probe set, so a real improvement cannot be told from noise, a shifted threshold or overfitting | About 30 labelled questions per class, half naming the product; k times the eval cost per run | It becomes the baseline: three-class F1 and the confusion matrix replace macro F1 0.774 as the headline retrieval number |
| 2 | **Chunking tuning** (ingest): tune size and overlap, one idea per chunk, tables and lists kept whole; merge small sections up to the 150 to 400 band | Answers missing a neighbouring rule; sharper vectors, so answerable questions such as G-20 score higher and near-misses lower | No query-time latency; a re-ingest, a recalibration by the D-052 method, and more tokens per answer | Held-out three-class F1, hit rate@5, pass^3; whether G-20 clears tau_high |
| 3 | **A cross-encoder reranker** (query time): scores "does this chunk answer this question" on the top k | Answerability, the gap cosine cannot close: G-20, and the Android question (G-07, G-15), which could then get "not in our docs" straight away | About +100 to 300 ms per search, one dependency, its own calibration. It fits inside the 3.0 s knowledge search budget (code fact) better than a decision model | Three-class F1 and the confusion matrix (not-in-docs answered wrongly), pass^3, turn p50 and p95; the posture trigger is the gold chunk outside the top 3 in more than 2 answerable test cases |
| 4 | **A stronger or fine-tuned embedding model** (ingest): for example `text-embedding-3-large` (3,072 dimensions), or a model fine-tuned on labelled pairs | Better separation between answerable and near-miss questions | Higher cost per embedding and per query, a larger index, a full re-embed and a recalibration; a config change in `models.yaml` (D-024) | Held-out three-class F1 and the score gap between classes; cost per turn |
| Not ranked | **Contextual retrieval** (ingest): prepend a short document and section summary to each chunk before embedding | Chunks that make sense out of context (today only headings and the context header) | An ingest-time model call per chunk; putting the product name on every chunk could raise the product-name lift, so it must be measured | Three-class F1, especially the not-in-docs class, which a larger product-name lift would hurt |
| Not ranked | **A decision or answerability model** (query time, Gate 1): a small judge decides "answerable" | The strongest "is this answerable" signal; the D-083 known-limitation tags on G-07 and G-15 could then clear | About +0.5 to 1.5 s per search, cost, another model to calibrate. Voice is the tightest: the knowledge search budget is 3.0 s and voice's Gate 2 verifier timeout is 3 s (code facts), so voice may afford only the reranker | Three-class F1, pass^3, turn latency per channel |
| Not ranked | **Threshold calibration by target error rates** (Gate 1): an F-beta style objective over three classes, for example "answer a not-in-docs question at most 5% of the time" | Consistent `none`, `weak` and `pass` verdicts, set by a stated error target instead of a midpoint and a quartile | Cheap. It cannot fully fix the overlap between near-miss and answerable scores, and with today's few answerable training cases a zero observed error still leaves a wide upper bound | The confusion matrix on the held-out split, against the stated error target |

Generation-side refinements run alongside, because they do not move retrieval scores: F18 for Gate 2 (re-check a rejected claim once, or drop only the unsupported sentence), a verifier rule for instructions to the customer, claim-level citations, context ordering and trimming, and a faster verifier if the grounding check holds.

**Considered and rejected for now:**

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
| Escalation | Anonymous tickets (D-070); duplicate tickets; improvised apologies (fixed lines per reason) | Code |
| Resilience | A single provider error (1 retry), a provider outage (fallback model), a transient core error (tool retry table), a replica crash (health checks, sweep of killed turns) | Code |

### Weak spots, stated plainly

- **Voice relay is a prompt rule.** "Pass every question to the agent and read the answer word for word" is an instruction to the Realtime model; `tool_choice` is `auto`, so nothing in code forces the call or checks the spoken words. The transcript is recorded, but a paraphrase is not blocked live. This is the only built guardrail that is prompt only.
- **The injection flag is a flag, not a filter.** It is a phrase list. The flagged chunk still reaches the model; the defence is the untrusted-data wrapper plus Gate 2's source rule.
- **The PIN scanner has known misses** (D-060, D-062): crafted encodings and rare natural forms. It is defence in depth; the secure card is the control ([posture table](production.md#production-posture)).
- **The CI import guard is narrow:** it scans only tool modules. The stronger guarantee is core's token scopes.
