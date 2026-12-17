# 5. Match single questions by embedding distance in PostgreSQL, off by default and with a measured limit

Date: 2026-12-17

## Status

Accepted

## Context

The exact cache (SY-11) answers a question only when it comes again word for word. People rarely repeat themselves
that precisely: "Which platform does the night train leave from?" and "From which platform does the night train
leave?" are the same question to a person and two different SHA-256 values to the gateway.

A semantic cache turns each question into an embedding (a vector of 1,024 numbers from `qwen3-embedding:0.6b`) and
answers it from the stored question whose vector is nearest, if it is near enough. The danger is the opposite of a
cache miss. "Will it rain in Istanbul tomorrow?" and "Will it rain in Ankara tomorrow?" differ by one word and are
very close as vectors. A semantic cache that matches them gives the user the forecast for the wrong city, with a
`200` status and no sign that anything went wrong.

Questions to answer:

- Which requests may be matched by meaning, and what must still match exactly?
- Where are the vectors kept and searched?
- How near is near enough?
- What happens when the embedding model or the database is slow or down?

## Decision

1. **Off by default, on per alias** (`semantic_cache: true` in `config/models.yaml`). It is on for `cloud-sim`, where
   an answer costs money. A wrong answer is worse than a paid one, so every alias has to opt in.
2. **Only single questions.** The request must have one user message with text, optionally after system or developer
   messages, and must already qualify for the exact cache (`temperature: 0`, no tools, no `no-store`). Only the user
   message is embedded. Everything else must match exactly: a SHA-256 of the request without the question text (the
   system messages, `max_tokens`, every other field, the first target and its params), the alias and the key. The
   test written first embedded the last user message of any request; a follow-up in a conversation ("I fly to Ankara
   tonight." ... "Will it rain tomorrow?") and the same question under another system prompt both got the answer to
   a standalone "Will it rain tomorrow?".
3. **PostgreSQL with pgvector**, not Redis. The table `semantic_cache` holds the key, alias, context hash, question,
   `vector(1024)`, the answer as `jsonb` and `expires_at` (the same hour as the exact cache). A query takes the
   nearest row by cosine distance (`<=>`) among rows of the same key, alias and context that have not expired. Every
   insert deletes up to 100 expired rows. PostgreSQL is already there for keys and usage; pgvector adds the vector
   type and an HNSW index (`vector_cosine_ops`) without another service to run. A B-tree index on
   `(key_id, alias, context_hash)` lets PostgreSQL pick the exact path when that group is small.
4. **The limit is a setting measured with data** (`SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE`, 0.10 until measured).
   `tools/semantic_threshold.py` embeds 60 question pairs in Turkish and English: 30 with the same meaning in other
   words, 30 that look alike but mean something else (another city, day, number, opening or closing). For each limit
   it counts reworded questions found and wrong answers given, and recommends the largest limit with no wrong answer.
   The measured value replaces the default; the pairs and the table are in the repository so the measurement can be
   repeated for another model.
5. **Order and cost.** The exact cache is asked first (one Redis read). Only on an exact miss is the question embedded
   and searched. The embedding call goes through the router like any request (fallback and breaker included) but is
   not recorded in `usage_records` and does not count against the key's limits: it is the gateway's own work. A
   semantic hit is recorded with `cache = semantic-hit`, zero tokens and the saved cost, and answers with
   `x-switchyard-cache: semantic-hit` and `x-switchyard-cache-distance`.
6. **Fail open with a time limit.** Embedding and search together get 2 s (`SWITCHYARD_SEMANTIC_CACHE_TIMEOUT_SECONDS`).
   A timeout, an embedding error or a database error skips the semantic cache for that request: it becomes a miss
   and goes to the provider. The change is logged once when the cache becomes unavailable and once when it is back.
7. **Only answers that may be cached exactly are stored**: complete answers from the first target.

## Consequences

- Reworded questions to `cloud-sim` cost nothing after the first answer, and the report shows `semantic_hits` and
  `saved_usd`.
- Every eligible miss pays for one embedding (tens of milliseconds on the T4, a few milliseconds of PostgreSQL). A
  cold embedding model would cost each eligible request the full 2 s timeout until it is loaded; the Colab notebook
  loads it before the demos.
- The limit trades hits for safety and is only as good as the pairs it was measured on. It belongs to one embedding
  model: changing the model (or its instruction prefix) means measuring again, and a model with another vector size
  needs a migration.
- HNSW is approximate and filters after the index scan: with many keys in one table, the nearest rows overall can all
  belong to other keys, and the search returns nothing. That is a false miss, never a wrong answer. At that scale the
  fixes are pgvector's iterative index scans, a partial index per busy alias, or a table per tenant.
- Questions are stored as text in PostgreSQL for an hour, next to their answers. A request with personal data should
  send `x-switchyard-cache: no-store`.
