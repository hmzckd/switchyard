# Switchyard

Switchyard is an LLM gateway: one OpenAI-compatible endpoint in front of several model providers. Teams call it
with a virtual key instead of a provider key, and the gateway applies per-key token budgets and rate limits,
routes model aliases to real models with fallback, caches repeated prompts, and records the tokens, cost and
latency of every request.

It runs fully on a local machine: [Ollama](https://ollama.com) serves the real models, and a small fake provider
drives the tests, CI and load tests. A [Colab notebook](colab/remote-gpu.ipynb) adds a 32B model served by
[vLLM](https://docs.vllm.ai) on a GPU as one more provider, and load-tests vLLM against Ollama on the same GPU.

## What it includes

- **OpenAI-compatible API:** `/v1/chat/completions` (with streaming), `/v1/embeddings` and `/v1/models`. Any OpenAI
  client works by changing its base URL and key.
- **Virtual keys** per team, stored as SHA-256 hashes, each with its allowed model aliases and limits, managed through
  an admin API.
- **Limits in Redis:** requests per minute, a daily token budget (reserved before a request, settled after it) and a
  cap on open streams. When Redis is down, requests pass (fail open).
- **Routing:** model aliases with an ordered list of targets, fallback before the first token, and a circuit breaker
  per target.
- **A remote GPU provider:** `chat-big` goes to Qwen3-32B on vLLM behind its own key, and to `qwen3:8b` on Ollama
  when the GPU goes away.
- **Caching:** an exact cache in Redis and a semantic cache in PostgreSQL with pgvector, with a distance limit
  measured on 60 question pairs.
- **Usage and cost:** one row per request with tokens, cost in micro-dollars, time to first token, cache and
  fallback, and a usage report by day or model.
- **Metrics:** Prometheus histograms and counters, and a Grafana dashboard that also shows cost per key from
  PostgreSQL.
- **A fake provider** with adjustable speed, failures and outages, for the tests, CI, demos and the load test.
- **Measured:** the gateway adds 18 ms to the time to first token at p95 with 300 concurrent streams
  ([load test](docs/load-test.md)).

## Architecture

```mermaid
flowchart TB
    client["Clients<br/>any OpenAI SDK"] -->|"/v1, virtual key"| gateway
    operator["Operator"] -->|"/admin, admin key"| gateway
    subgraph gateway["Switchyard gateway"]
        direction LR
        auth["Key check"] --> limits["Limits and<br/>token budget"]
        limits --> cache["Exact and<br/>semantic cache"]
        cache --> router["Router<br/>fallback, breakers"]
        router --> relay["Stream relay"]
        relay --> usage["Usage writer"]
    end
    gateway -->|"OpenAI API"| ollama["Ollama<br/>gemma3, qwen3, embeddings"]
    gateway -->|"OpenAI API"| fake["Fake cloud provider"]
    gateway -->|"OpenAI API, key"| vllm["vLLM on a GPU<br/>Qwen3-32B"]
    gateway <--> redis[("Redis<br/>limits, budgets,<br/>exact cache")]
    gateway <--> pg[("PostgreSQL + pgvector<br/>keys, usage,<br/>semantic cache")]
    prometheus["Prometheus"] -->|"/metrics"| gateway
    grafana["Grafana"] --> prometheus
    grafana -->|"cost per key"| pg
```

A streamed request whose first target fails:

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant G as Gateway
    participant R as Redis
    participant T1 as First target
    participant T2 as Next target
    participant DB as PostgreSQL
    C->>G: POST /v1/chat/completions, stream, virtual key
    G->>G: Check the key (kept in memory for 10 s), resolve the alias
    G->>R: Count the request, reserve tokens, take a stream slot
    G->>T1: Stream request
    T1--xG: Fails before the first token
    G->>T2: The same request (fallback)
    T2-->>G: First token
    G-->>C: 200, events as they arrive
    T2-->>G: More tokens, usage, [DONE]
    G-->>C: data: [DONE]
    G->>R: Settle the tokens, give the slot back
    G-)DB: Usage row, written in the background
```

## Stack

| Area | Choice |
|---|---|
| Language | Python 3.14, uv |
| Web | FastAPI, Pydantic, uvicorn (uvloop, httptools), httpx2 |
| Data | PostgreSQL 18 with pgvector, SQLAlchemy (async), Alembic, Redis 8 |
| Models | Ollama (local), vLLM (GPU), any OpenAI-compatible API |
| Observability | Prometheus (prometheus-client), Grafana |
| Quality | pytest, Testcontainers, ruff, mypy (strict) |
| Packaging | Docker, Docker Compose, GitHub Actions |

## Repository layout

```text
src/switchyard/        the gateway
  api/                 endpoints, key check, admin and usage API
  keys/                virtual keys: secrets, store, in-memory cache
  limits/              Redis limits and token budget (Lua scripts)
  routing/             model catalog, router, fallback, circuit breakers
  providers/           client for OpenAI-compatible providers
  cache/               exact cache (Redis) and semantic cache (pgvector)
  usage/               usage records, cost, background writer, metrics
  openai/              OpenAI request and response models, server-sent events
  streaming.py         stream relay with timeouts
src/fakeprovider/      OpenAI-compatible fake model server
config/models.yaml     providers, aliases, targets and prices
migrations/            Alembic migrations
deploy/                Prometheus and Grafana provisioning, dashboard
loadtest/              load tools: open loop through the gateway, closed loop for a model server
tools/                 semantic cache limit measurement
http/                  ready-made requests (.http files)
colab/                 remote GPU notebook and the vLLM start script
tests/                 unit, API, PostgreSQL and Redis tests
docs/                  architecture decisions, measurements, load test
```

## Quick start with Docker

1. Create a `.env` file and set `SWITCHYARD_ADMIN_KEY` to a random string of at least 16 characters:

   ```bash
   cp .env.example .env
   ```

2. Build the image and start everything (PostgreSQL, Redis, the migrations, the fake provider, the gateway,
   Prometheus and Grafana):

   ```bash
   docker compose --profile app up -d --build --wait
   curl http://127.0.0.1:8700/health
   ```

3. Send requests from [`http/switchyard.http`](http/switchyard.http) (VS Code with the REST Client
   extension, or Visual Studio) or with curl as in [Call the gateway](#call-the-gateway). `cloud-sim` answers from the fake provider right
   away.

| Service | Address |
|---|---|
| Gateway | <http://127.0.0.1:8700> (OpenAPI page at `/docs`) |
| Fake provider | <http://127.0.0.1:8701> |
| Grafana | <http://127.0.0.1:3010> |
| Prometheus | <http://127.0.0.1:9095> |

The other aliases need [Ollama](https://ollama.com) on the host with the three models:

```bash
ollama pull gemma3:4b
ollama pull qwen3:8b
ollama pull qwen3-embedding:0.6b
```

The gateway container reaches it at `host.docker.internal:11434`. Docker Desktop (Windows, macOS) needs nothing
else; on Linux, start Ollama with `OLLAMA_HOST=0.0.0.0` so that it listens beyond `127.0.0.1`. Without Ollama, those
aliases answer `502 upstream_error` and the semantic cache is skipped.

One image (`Dockerfile`) runs the gateway, the fake provider and the migrations with different commands. It installs
only the locked runtime dependencies and runs as a user without root rights. `docker compose --profile app down`
stops everything; add `-v` to delete the database.

## Run locally

For development: the databases and dashboards in Docker, the gateway from source.

1. Install [uv](https://docs.astral.sh/uv/) and Docker.
2. Start PostgreSQL, Redis, Prometheus and Grafana:

   ```bash
   docker compose up -d
   ```

3. Create a `.env` file and set your own admin key (at least 16 characters; the gateway refuses to start
   without one):

   ```bash
   cp .env.example .env
   ```

4. Install the dependencies, create the tables and start the gateway:

   ```bash
   uv sync
   uv run alembic upgrade head
   uv run switchyard
   ```

5. Check it:

   ```bash
   curl http://127.0.0.1:8700/health
   ```

Settings come from `SWITCHYARD_*` environment variables or a `.env` file; see `.env.example`.

### Fake provider

An OpenAI-compatible stand-in for a model server, used by the tests and the demos:

```bash
uv run fakeprovider
curl -N http://127.0.0.1:8701/v1/chat/completions \
  -H "content-type: application/json" \
  -d '{"model": "sim-large", "messages": [{"role": "user", "content": "hello"}], "stream": true}'
```

Its speed, answer length and failures are set with `FAKE_*` environment variables, per request with
`x-fake-*` headers (`x-fake-fail: 500 | 429 | hang | stall | cut`), or at runtime with `PUT /_behavior`.
`POST /_chaos {"seconds": 30}` takes it down, `GET /_stats` counts generated tokens and cancelled streams, and
`POST /_reset` restores the defaults.

## API

| Endpoint | Key | What it does |
|---|---|---|
| `GET /health` | none | Liveness and version |
| `GET /v1/models` | virtual | The aliases this key may use |
| `POST /v1/chat/completions` | virtual | Chat, streamed with `"stream": true` |
| `POST /v1/embeddings` | virtual | Embeddings |
| `POST /admin/keys` | admin | Create a key; the response is the only time the full key is shown |
| `GET /admin/keys` | admin | List the keys with their visible prefix |
| `PATCH /admin/keys/{id}` | admin | Change the name, allowed aliases or limits |
| `POST /admin/keys/{id}/revoke` | admin | Revoke a key |
| `GET /admin/usage` | admin | Requests, tokens, cost and savings by day or model |
| `GET /metrics` | none | Prometheus metrics |
| `GET /docs` | none | OpenAPI page |

### Call the gateway

With Ollama and the fake provider running, and a key in `SWITCHYARD_KEY`:

```bash
curl http://127.0.0.1:8700/v1/models -H "authorization: Bearer $SWITCHYARD_KEY"
curl http://127.0.0.1:8700/v1/chat/completions \
  -H "authorization: Bearer $SWITCHYARD_KEY" \
  -H "content-type: application/json" \
  -d '{"model": "chat-fast", "messages": [{"role": "user", "content": "hello"}]}'
curl http://127.0.0.1:8700/v1/embeddings \
  -H "authorization: Bearer $SWITCHYARD_KEY" \
  -H "content-type: application/json" \
  -d '{"model": "embed", "input": "hello"}'
```

Any OpenAI client works by changing its base URL and key:

```python
import os

from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8700/v1", api_key=os.environ["SWITCHYARD_KEY"])
completion = client.chat.completions.create(
    model="chat-fast", messages=[{"role": "user", "content": "hello"}]
)
```

An unknown alias is `404 model_not_found`. Provider failures come back in the OpenAI error format:
`400 upstream_rejected_request` when the provider refuses the request itself, `502 upstream_error` when it fails or
cannot be reached, `504 upstream_timeout` when it does not answer in time, all after every target of the alias has
been tried. `503 no_available_target` means every target is being skipped for now (see [Fallback](#fallback)).
Responses carry `x-request-id`, `x-switchyard-provider` and `x-switchyard-model` headers, naming the target that
answered.

## How it works

### Models and aliases

Clients never name a provider's model. They name an **alias**, and `config/models.yaml` maps each alias to an
ordered list of targets (a provider and one of its models):

| Alias | Kind | Targets |
|---|---|---|
| `chat-fast` | chat | Ollama `gemma3:4b` |
| `chat-smart` | chat | Ollama `qwen3:8b` (thinking off), then Ollama `gemma3:4b` |
| `cloud-sim` | chat | fake provider `sim-large` (stands in for a cloud API), then Ollama `gemma3:4b` |
| `chat-big` | chat | vLLM `Qwen3-32B` (4-bit AWQ, thinking off), then Ollama `qwen3:8b` |
| `embed` | embedding | Ollama `qwen3-embedding:0.6b` |

The first target serves a request; the next ones take over when it fails (see [Fallback](#fallback)).
Each target may add default request fields (`params`, for example `reasoning_effort: "none"` for Ollama or
`chat_template_kwargs: {enable_thinking: false}` for vLLM), which the client can override. Each chat alias has a `max_tokens` cap (1024): a request without `max_tokens` gets the cap, and a request
above it is refused with `400`. Provider addresses and keys come from environment variables
(`SWITCHYARD_OLLAMA_URL`, `SWITCHYARD_FAKE_CLOUD_URL`, `SWITCHYARD_FAKE_CLOUD_API_KEY`, `SWITCHYARD_VLLM_URL`,
`SWITCHYARD_VLLM_API_KEY`) with local defaults, so the same file works on a laptop, in Docker and on a GPU machine.
Without a vLLM server, `chat-big` is answered by `qwen3:8b`.

Loading a model into GPU memory can take minutes on a cold machine, so a provider can wait longer for the first
token than the default 30 s: Ollama is allowed `180 s` (`first_token_timeout_seconds`).

### Virtual keys

Every `/v1` request needs a virtual key (`Authorization: Bearer sk-sy-...`). Keys are managed under `/admin` with
the admin key from `SWITCHYARD_ADMIN_KEY`:

```bash
curl http://127.0.0.1:8700/admin/keys \
  -H "authorization: Bearer $SWITCHYARD_ADMIN_KEY" \
  -H "content-type: application/json" \
  -d '{"name": "mobile app", "allowed_aliases": ["chat-fast", "embed"]}'
```

| Endpoint | What it does |
|---|---|
| `POST /admin/keys` | Creates a key. The response is the only time the full key is shown. |
| `GET /admin/keys` | Lists the keys with their visible prefix (`sk-sy-AbCd`), never the key itself. |
| `PATCH /admin/keys/{id}` | Changes the name, the allowed aliases or the limits. |
| `POST /admin/keys/{id}/revoke` | Revokes a key. Revoking twice keeps the first time. |

- A key is 32 random bytes written in base62 after the `sk-sy-` prefix. The database stores only its SHA-256 hash,
  so a leaked database does not leak usable keys.
- A key may use only its `allowed_aliases`: other aliases are `403 model_not_allowed`, and `/v1/models` lists only
  the allowed ones. A missing, unknown or revoked key is `401 invalid_api_key`.
- Each key also stores a requests-per-minute limit (default 60), a daily token budget (200,000) and a limit on open
  streams (4). See [Rate limits](#rate-limits).
- The gateway keeps a found key in memory for `SWITCHYARD_KEY_CACHE_SECONDS` (10 s) so that a request does not
  need a database query. A change made through this instance takes effect at once; other instances see it within
  10 s.

Database tables are created and changed only by Alembic migrations in `migrations/`
(`uv run alembic upgrade head`).

### Usage and cost

Every request that reaches a provider or is answered from the cache leaves one row in `usage_records`: key, alias,
provider and model, prompt and completion tokens, cost, time to first token, duration, status (`ok`, `error`,
`cancelled`), `fallback_used`, `cache` (`hit`, `semantic-hit`, `miss`, `bypass`) and `saved_micro_usd`. The provider
and model are those of the target that answered, or of the last one tried (the first one when every target was
skipped). A request refused by a rate limit leaves a row with status `limited` and no tokens.

- **Prices** live in `config/models.yaml` under `prices`, per provider and model, in US dollars per million tokens.
  A target without a price stops the gateway from starting. Local models cost `0`; each one also has a `reference`
  price (the same model on a hosted API, with its source and date) so the report can show what the traffic would
  have cost in the cloud.
- **Money is an integer number of micro-dollars** (`bigint`), never a float. A price in dollars per million tokens is
  exactly micro-dollars per token, so `cost = prompt_tokens * input_price + completion_tokens * output_price`, rounded
  half up once per request.
- **Token counts** come from the provider. When there are none (a stream that broke or was cancelled before the usage
  chunk), the gateway estimates one token per three characters and marks the row `tokens_estimated`. A request that
  failed before producing anything is recorded with zero tokens.
- **Writing** never delays a response: rows go into an in-memory queue (10,000) and a background task inserts them in
  batches of up to 100, at least once a second. When the queue is full, requests wait instead of dropping billing
  data (backpressure). A failed insert is retried with backoff; a batch the database refuses outright (for example a
  broken constraint) is logged with its request ids and skipped. On shutdown the queue is flushed, for at most
  `SWITCHYARD_USAGE_SHUTDOWN_SECONDS` (10 s).

```bash
curl "http://127.0.0.1:8700/admin/usage?group_by=model&from=2026-12-01" \
  -H "authorization: Bearer $SWITCHYARD_ADMIN_KEY"
```

`group_by` is `day` (UTC) or `model`; `key_id`, `from` (inclusive) and `to` (exclusive) narrow the report. Each line has
request, error, cancelled, limited, fallback, cache hit, semantic hit and estimated counts, token totals, `cost_usd`,
`reference_cost_usd` and `saved_usd` (decimal strings), plus a `total` line.

### Rate limits

Three limits per key are kept in Redis, so every gateway instance sees the same numbers:

| Limit | How it is counted | When it is over |
|---|---|---|
| Requests per minute (`rpm_limit`) | A counter per key and clock minute: `INCR sy:rpm:{key}:{minute}` and `EXPIRE 120`, in one `MULTI` | `429 requests_per_minute`, `retry-after` = seconds until the next minute |
| Tokens per day (`daily_token_limit`) | Reserve before, settle after (below), under `sy:tok:{key}:{YYYYMMDD}`, UTC days, kept 48 hours | `429 tokens_per_day`, `retry-after` = seconds until midnight UTC |
| Open streams (`max_concurrent_streams`) | A lease per stream in the sorted set `sy:streams:{key}`: the member is the request id, the score is when the lease ends (now + the 300 s total timeout). A Lua script removes ended leases, counts the rest and adds the new one in one step | `429 concurrent_streams`, `retry-after: 1` |

- **Token budget.** The real token count is known only after the answer, so the gateway reserves an estimate first:
  one token per three characters of the prompt plus `max_tokens` (the alias's cap when the request sets none). A Lua
  script adds the estimate only if it fits in what is left today, so concurrent requests cannot all take the same
  remainder. When the request ends, the difference to the real count is added back; a request that failed before
  producing anything returns its whole reservation. A smaller `max_tokens` reserves less. See
  [ADR 0003](docs/adr/0003-reserve-and-settle-a-daily-token-budget.md).
- `/v1/chat/completions` and `/v1/embeddings` count against the minute limit and the token budget (embeddings only
  for their input); only streamed chat takes a stream slot. The slot is given back when the stream ends, fails or
  the client disconnects.
- A lease, not a counter: if a gateway crashes in the middle of a stream, nothing gives its slot back. A plain
  `INCR`/`DECR` counter would stay too high forever and lock the key out; a lease simply runs out after 300 s.
- Answers carry OpenAI-style headers: `x-ratelimit-limit-requests`, `x-ratelimit-remaining-requests`,
  `x-ratelimit-reset-requests` (for example `37s`) and the same three for `tokens` (`6h12m5s`); a
  `concurrent_streams` refusal adds `x-ratelimit-limit-streams` and `x-ratelimit-remaining-streams`. The OpenAI
  client libraries raise their usual `RateLimitError`.
- **When Redis is down, requests pass without limits (fail open)** and carry no `x-ratelimit-*` headers. The gateway
  logs one warning when Redis becomes unreachable and one when it is back, and counts the unchecked requests. Usage
  records still go to PostgreSQL. Redis calls give up after `SWITCHYARD_REDIS_TIMEOUT_SECONDS` (0.5 s) with no retries,
  so an outage does not slow requests down.
- Gateway instances use their own clocks for the minute, the day and the lease end, so their clocks must be in sync
  (NTP).

### Streaming

With `"stream": true` the gateway relays the provider's server-sent events as they arrive:

```bash
curl -N http://127.0.0.1:8700/v1/chat/completions \
  -H "authorization: Bearer $SWITCHYARD_KEY" \
  -H "content-type: application/json" \
  -d '{"model": "chat-fast", "messages": [{"role": "user", "content": "hello"}], "stream": true}'
```

- The gateway waits for the first visible token before it answers. A failure or timeout before that point is a normal
  JSON error with a 4xx/5xx status; after it, the status is already 200, so a failure is sent as a final
  `data: {"error": {...}}` event followed by `data: [DONE]`.
- Four limits apply: connecting (`2 s`), the first token (`30 s`), the gap between two chunks (`15 s`) and the whole
  request (`300 s`). Each one is a `SWITCHYARD_UPSTREAM_*_TIMEOUT_SECONDS` setting; a provider can override the
  first-token limit.
- The gateway always asks the provider for token usage (`stream_options.include_usage`) so it can count tokens, and
  passes the usage chunk on only to clients that asked for it.
- When the client disconnects, the gateway closes the provider connection, so the model stops generating tokens
  nobody will read.
- Every stream is logged with its outcome, time to first token and token counts.

### Fallback

When a target fails, the request moves to the next target of its alias. With the default catalog, `cloud-sim` is
answered by the local `gemma3:4b` while the cloud model is down, and `chat-smart` by `gemma3:4b` while `qwen3:8b`
fails.

- **Which failures:** a connection that cannot be made, a timeout, `5xx`, `429`, an invalid answer, or a stream that
  breaks before its first token. Other `4xx` answers go to the client as they are, because another target would refuse
  the same request or hide a configuration mistake. The same target is never asked twice.
- **Only before the first token.** Once a stream has sent text, a failure ends it with an error event and `[DONE]`;
  another model would not continue the sentence, it would start a different answer.
- **Circuit breaker per target:** after 5 failures in a row (`SWITCHYARD_BREAKER_FAILURES`) the target is skipped for
  30 s (`SWITCHYARD_BREAKER_OPEN_SECONDS`), then one trial request goes to it. Success brings it back; failure skips it
  for another 30 s. A stream counts as a success or a failure when it ends. Breakers are kept in each instance's
  memory and logged when they open and close.
- When every target of an alias is skipped, the answer is `503 no_available_target` with `retry-after` set to the
  seconds until the next trial, and no provider is called.
- The first-token and idle limits apply to each target; the 300 s total applies to the whole request, including the
  time spent on targets that failed.

See [ADR 0004](docs/adr/0004-fall-back-before-the-first-token-with-a-breaker-per-target.md).

### Exact cache

A chat request asked again word for word is answered from Redis, without calling a provider:

```bash
curl -i http://127.0.0.1:8700/v1/chat/completions \
  -H "authorization: Bearer $SWITCHYARD_KEY" \
  -H "content-type: application/json" \
  -d '{"model": "cloud-sim", "messages": [{"role": "user", "content": "hello"}], "temperature": 0}'
```

The first call answers with `x-switchyard-cache: miss`, the second with `x-switchyard-cache: hit` and the same text.

- **Only `temperature: 0`.** With any other temperature, or none (the provider's default is above 0), the model is
  meant to answer differently each time, so a stored answer would be wrong. Requests with `tools`, `functions` or
  `logprobs` are not cached either, and a client can skip the cache with the request header
  `x-switchyard-cache: no-store`. These requests answer with `x-switchyard-cache: bypass`.
- **The key** is `sy:cache:{key_id}:{sha256}`, kept for an hour (`SWITCHYARD_CACHE_TTL_SECONDS`). The SHA-256 covers
  the alias, the first target with its params, the `max_tokens` the gateway sends, and every request field except
  `model`, `stream`, `stream_options` and `user`, written as JSON with sorted keys. A field the gateway does not know
  still changes the key, and so does a new model behind the alias. One key never sees another key's answers.
- **Only whole answers from the first target are stored.** A stream is stored when it ended normally; a stream that
  broke or was cancelled, an error, or an answer from a fallback target is not.
- **Stream or not.** An answer stored from a normal request can be replayed as a stream and the other way round. A
  replayed stream sends the text a word at a time, ends with `[DONE]`, and carries the usage chunk if the client asked
  for it. A hit gets a new `id` and `created` time.
- **Limits and cost.** A hit counts against the minute limit, but it reserves no tokens and takes no stream slot. Its
  usage row has `cache = hit`, zero tokens and zero cost, and `saved_micro_usd` = the cost of the answer it reused,
  so `/admin/usage` shows `cache_hits` and `saved_usd`. A hit on a local model saves time, not money: its saved cost is
  `0`.
- **When Redis is down** every request is a miss and nothing is stored (fail open, logged once). Two identical
  requests that arrive together both go to the provider; the cache only helps the ones after them.

### Semantic cache

An alias with `semantic_cache: true` (in the default catalog: `cloud-sim`) also answers a question asked in other
words. After an exact miss, the gateway embeds the question with the `embed` alias and looks in PostgreSQL for the
nearest question this key asked before:

```text
x-switchyard-cache: semantic-hit
x-switchyard-cache-distance: 0.0517
```

- **Only single questions:** one user message with text, after optional system or developer messages, in a request
  that may use the exact cache. In a conversation, the same last message can mean something else ("Will it rain
  tomorrow?" after "I fly to Ankara tonight"), so conversations are never matched.
- **Only the question may differ.** The system messages, `max_tokens`, every other field, the alias, the first target
  and the key must be exactly the same (a SHA-256 of the request without the question text).
- **Near enough** means a cosine distance of at most `SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE`. The limit is measured,
  not guessed:

  ```bash
  uv run python -m tools.semantic_threshold --base-url http://127.0.0.1:11434/v1 --model qwen3-embedding:0.6b
  ```

  The tool embeds the 60 question pairs in `tools/semantic_pairs.yaml` (Turkish and English; half reworded, half
  alike but different, such as Istanbul and Ankara weather) and prints, for each limit, how many reworded questions
  it finds and how many wrong answers it would give. Measure again after changing the embedding model.

  With `qwen3-embedding:0.6b` on a T4 the default is **0.06**: the closest pair with a different meaning ("Is the
  museum open on Monday?" / "... on Sunday?") is 0.0795 apart, so 0.06 gives no wrong answer but finds only 1 of the
  30 reworded questions. At 0.10 it would already answer 2 questions with the answer to another one. This small
  model catches only questions that are nearly the same
  ([measurement](docs/measurements/semantic-threshold-qwen3-embedding-0.6b.md)).
- **Storage:** the `semantic_cache` table (pgvector `vector(1024)`, HNSW index with `vector_cosine_ops`) keeps each
  question, its answer and when it expires (`SWITCHYARD_CACHE_TTL_SECONDS`). Expired rows are deleted while new ones
  are written.
- **Cost:** the embedding call is the gateway's own work and is not counted against the key. A semantic hit is
  recorded like an exact hit, with `cache = semantic-hit`, and counted as `semantic_hits` in `/admin/usage`.
- **Fail open:** embedding and search get `SWITCHYARD_SEMANTIC_CACHE_TIMEOUT_SECONDS` (2 s) together. A timeout, a
  failing embedding model or database skips the semantic cache for that request, with one log line when it becomes
  unavailable and one when it is back. `SWITCHYARD_SEMANTIC_CACHE_INSTRUCTION` puts a fixed text in front of every
  embedded question, for models that expect an instruction.

See [ADR 0005](docs/adr/0005-match-single-questions-by-embedding-distance-in-postgres.md).

### Metrics

`GET /metrics` serves the gateway's metrics in the Prometheus text format. It needs no key, so keep port 8700
private. Every request that reaches the router is counted once it ends, including requests refused by a limit or
answered from the cache; requests refused before that (no key, unknown alias, invalid body) are not.

| Metric | Type | Labels |
|---|---|---|
| `switchyard_requests_total` | counter | alias, provider, model, status (`ok`, `error`, `cancelled`, `limited`) |
| `switchyard_request_duration_seconds` | histogram | alias, provider, model, status |
| `switchyard_ttft_seconds` | histogram | alias, provider, model (streamed answers only) |
| `switchyard_tokens_total` | counter | alias, provider, model, direction (`prompt`, `completion`) |
| `switchyard_cache_total` | counter | alias, result (`hit`, `semantic-hit`, `miss`, `bypass`) |
| `switchyard_fallback_total` | counter | alias, provider, model of the target that answered |
| `switchyard_open_streams` | gauge | alias |
| `switchyard_breaker_open` | gauge | provider, model (1 while open or trying again) |
| `switchyard_limiter_fail_open_total` | counter | none |
| `switchyard_semantic_distance` | histogram | alias |

The `process_*` and `python_*` metrics of the gateway process are included as well (memory and CPU only on Linux).

- **No key in the labels.** Prometheus keeps one time series per label combination. Aliases, models and statuses are
  a short fixed list; API keys keep growing, and every key would multiply every series. Cost and tokens per key come
  from the `usage_records` table instead, and the Grafana dashboard reads them from PostgreSQL.
- **Histograms, not averages.** A histogram counts how many requests fell into each bucket (`le="0.5"`: at most half a
  second). Prometheus estimates percentiles from the buckets, for example the p95 time to first token per alias:

  ```promql
  histogram_quantile(0.95, sum by (alias, le) (rate(switchyard_ttft_seconds_bucket[5m])))
  ```

  The estimate is only as fine as the buckets: a p95 between the 0.25 s and 0.5 s buckets is interpolated inside that
  range. The buckets go from 50 ms (a warm local model) to 120 s (a cold start on a slow machine).
- **Every series starts at 0.** When the gateway starts, it creates the series of every alias, target and status in
  the catalog with the value 0. A series that only appeared with its first request would start at 1, and
  `rate()` and `increase()` would never count that request. Series that cannot happen are left out, such as a
  fallback to the first target or the time to first token of an embedding alias. The dashboard hides series at 0.
- **Open streams** counts streams relayed from a provider. A cache hit replayed as a stream is not counted. A stream
  leaves the gauge when it ends, fails or the client disconnects.
- **Semantic distance** records the distance to the nearest stored question on every semantic cache lookup, hit or
  not, so the dashboard shows how close questions come to `SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE`.

`docker compose up -d` also starts Prometheus on <http://127.0.0.1:9095> (it reads `/metrics` every 5 seconds) and
Grafana on <http://127.0.0.1:3010>, which opens the Switchyard dashboard without a login. The anonymous Grafana user
is an admin, which is fine on your own machine only. The dashboard (`deploy/grafana/dashboards/switchyard.json`) has
rows for traffic, latency and tokens, the cache, resilience (fallbacks, skipped limit checks, breakers) and cost per
API key and model from PostgreSQL.

Prometheus runs in a container and reaches the gateway through `host.docker.internal:8700`, whether the gateway runs
in Docker (`--profile app`) or from source. From source on Linux, that address is the Docker bridge, not `127.0.0.1`,
so start the gateway with `SWITCHYARD_HOST=0.0.0.0` there (on a trusted network only, the gateway is then reachable
from other machines).

See [ADR 0006](docs/adr/0006-label-metrics-by-model-and-read-cost-per-key-from-postgres.md).

### Load test

`uv run python -m loadtest` sends the same open-loop load of streams straight to the fake provider and then through
the gateway, and prints what the gateway adds. Measured on one 4-vCPU machine that also ran the fake provider, the
load tool, PostgreSQL and Redis (50-token streams at 10 tokens per second, 30 s per level):

| Streams | Added TTFT p50 | Added TTFT p95 | Gateway CPU | Gateway memory (peak) |
| --- | --- | --- | --- | --- |
| 100 | +5 ms | +8 ms | 30 % | 130 MB |
| 300 | +7 ms | +18 ms | 71 % | 145 MB |
| 500 | +198 ms | +634 ms | 98 % | 169 MB |
| 1000 | +23.6 s | +27.9 s | - | 186 MB |

- One gateway process relays about 4,000 events (tokens) per second. Above that, requests wait for the event loop:
  time to first token grows by seconds, but no request failed.
- The first run was saturated at 300 streams (+928 ms at p95). Seven dependencies of the chat endpoint ran in
  FastAPI's thread pool, and uvicorn used h11, an HTTP parser written in Python. Endpoints and dependencies are all
  `async def` now, and uvicorn runs on uvloop and httptools.
- More streams need more gateway processes, not threads.
- On a 2-vCPU machine that also ran Ollama, Prometheus and Grafana, latency grew from 200 streams while the gateway
  used 59 % of a core: there the machine ran out of CPU first.

Method, both runs and the profiles: [docs/load-test.md](docs/load-test.md). See
[ADR 0007](docs/adr/0007-keep-the-event-loop-free-and-scale-with-processes.md).

### Remote GPU provider

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/hmzckd/switchyard/blob/main/colab/remote-gpu.ipynb)

[`colab/remote-gpu.ipynb`](colab/remote-gpu.ipynb) runs the gateway with a real GPU model server behind it on a
Colab A100 (40 or 80 GB). The demo takes about 10 minutes, the [GPU load test](#gpu-load-test) after it about 15:

- vLLM serves `Qwen/Qwen3-32B-AWQ` (4-bit, about 19 GB) as `Qwen3-32B`, with a bearer key, on the same GPU as
  Ollama's `qwen3:8b`. [`colab/serve-vllm.sh`](colab/serve-vllm.sh) installs vLLM, downloads the model and starts it
  with the share of GPU memory that is free.
- Without the key vLLM answers `401`; the gateway sends it from `SWITCHYARD_VLLM_API_KEY`.
- `chat-big` and `chat-smart` stream the same question, with time to first token and tokens per second.
- vLLM is killed in the middle of a stream (the client gets the text so far and an error event) and between requests
  (every request is answered by `qwen3:8b`; after five failures the breaker skips vLLM).
- vLLM starts again; after 30 s the breaker sends one trial request and `chat-big` is back on the big model.
- The usage report and `/metrics` show the requests per model and the fallbacks.

Measured on a Colab A100 40 GB (vLLM 0.35.0, the whole notebook in 10.4 minutes):

| What | Result |
|---|---|
| Install vLLM, download the model | 67 s, 57 s |
| Start vLLM | 151 s the first time (45 s of it compiling the model), 69 s after a kill (compiled files reused) |
| GPU memory | Ollama with `qwen3:8b` 6.3 GB; vLLM's share 0.77: weights 18.2 GiB, KV cache 10.5 GiB |
| KV cache | 38,400 tokens: 4.7 requests of the full 8,192 tokens at once, or about 90 of 400 tokens |
| One stream, `chat-big` (Qwen3-32B on vLLM) | first token 0.09 s, 58 tokens per second |
| One stream, `chat-smart` (`qwen3:8b` on Ollama) | first token 0.02 s, 127 tokens per second |
| While vLLM is down | every request answered by `qwen3:8b` in about 0.3 s; the dead port costs milliseconds |

One request at a time the 32B model is about half as fast as the 8B one. vLLM's strength is many requests at once,
which the [GPU load test](#gpu-load-test) measures.

With `USE_GPU = False` the fake provider stands in for vLLM and Ollama and the notebook runs on a CPU runtime.
To serve the model on another Linux machine with an NVIDIA GPU:

```bash
bash colab/serve-vllm.sh install
VLLM_API_KEY=a-long-random-key VLLM_HOST=0.0.0.0 bash colab/serve-vllm.sh serve
```

Then point the gateway at it with `SWITCHYARD_VLLM_URL=http://<machine>:8702/v1` and the same key in
`SWITCHYARD_VLLM_API_KEY`. See [ADR 0008](docs/adr/0008-serve-the-big-model-with-vllm-as-one-more-provider.md).

### GPU load test

Is a GPU model server worth it? The second part of the notebook gives the whole A100 first to vLLM and then to Ollama,
each serving the same 32B model in 4 bits (vLLM: `Qwen3-32B` AWQ; Ollama: `qwen3:32b`, Q4_K_M), and keeps 1, 8, 32
and 64 users streaming from it.

`uv run python -m loadtest.capacity` keeps N users busy against one OpenAI-compatible server: each user sends a
question, reads the streamed answer to the end and sends the next one. Unlike the gateway's load test this is a
closed loop on purpose, because here the number of requests in flight is the thing that changes. Every user asks a
different question for about 250 words, answers stop at 256 tokens and thinking is off. Each level runs 60 s, and
the first 10 s are not counted. For each level it reports:

- **Output tokens per second:** every answer token that arrived in the window, divided by its length. What the GPU
  produces. When a server packs several tokens into one streamed chunk, the answer's token count from `usage` is
  spread over its chunks.
- **Time to first token,** p50 and p95, from sending a question, including the requests that had no first token yet
  when the window closed.
- **Tokens per second of one answer** once it has started. What one user feels.
- **Request time** from sending to the end of the stream, the time after the last token, and tokens and chunks per
  answer, to check that the other numbers add up.
- **Peaks of server metrics** with `--metrics-url` and `--peak`, such as vLLM's running and waiting requests and KV
  cache use. The notebook adds how busy the GPU was and how much memory it used.

Ollama serves one request per model at a time by default (`OLLAMA_NUM_PARALLEL=1`) and queues the rest. In the test
it gets 64 parallel slots of 512 tokens each, so both servers have room for every user; vLLM gets up to 90 % of the
GPU. Before each run the notebook times every event of one stream on its own.

```bash
LOADTEST_API_KEY=the-vllm-key uv run python -m loadtest.capacity --name vllm \
  --base-url http://127.0.0.1:8702/v1 --model Qwen3-32B \
  --extra '{"chat_template_kwargs": {"enable_thinking": false}}' \
  --users 1 8 32 64 --json capacity-vllm.json
```

Measured on a Colab A100 40 GB (vLLM 0.35.0, Ollama 0.40):

| Users | vLLM tokens/s | Ollama tokens/s | vLLM / Ollama | TTFT p50, vLLM / Ollama | One answer, vLLM / Ollama |
| --- | --- | --- | --- | --- | --- |
| 1 | 57 | 39 | 1.5x | 33 / 102 ms | 57 / 40 tokens/s |
| 8 | 434 | 205 | 2.1x | 119 / 592 ms | 55 / 35 tokens/s |
| 32 | 1,366 | 377 | 3.6x | 341 / 1,598 ms | 45 / 13 tokens/s |
| 64 | 1,760 | 442 | 4.0x | 639 / 2,947 ms | 29 / 7 tokens/s |

- **Batching multiplies what one GPU produces.** From 1 to 64 users vLLM's output grew 31 times while one answer
  slowed to half: every step reads the 18 GiB of weights once, for one request or for 64.
- **vLLM kept the GPU busy all the time;** with more than one user Ollama left it idle 34 to 42 % of the time, and its
  output grew 11 times.
- **At 64 users** a user waited 0.6 s for the first token and 9.3 s for the whole answer on vLLM, 2.9 s and 38 s on
  Ollama. vLLM never queued a request, and its KV cache was a third full.
- **Warm up before measuring.** Ollama's first request after loading took 18 s for a 39-token prompt. In the first
  run it fell into the 1-user level and the numbers did not add up, which is why the tool reports the request time
  and the notebook times one stream before each run.

Method, both runs and the limits: [docs/gpu-load-test.md](docs/gpu-load-test.md).

## Design decisions

| Decision | Why | ADR |
|---|---|---|
| Python and FastAPI, async from end to end | A gateway mostly waits on providers, Redis and PostgreSQL; one process can hold thousands of waiting requests | [0001](docs/adr/0001-build-the-gateway-in-python-with-fastapi.md) |
| The OpenAI API is the only client contract; gateway details travel in `x-switchyard-*` headers | Every OpenAI client and SDK works unchanged | [0002](docs/adr/0002-use-the-openai-api-as-the-only-client-contract.md) |
| Reserve tokens before a request and settle after it; let requests pass when Redis is down | Concurrent requests cannot overspend a budget; a Redis outage does not stop traffic | [0003](docs/adr/0003-reserve-and-settle-a-daily-token-budget.md) |
| Fall back only before the first token, with a breaker per target | Another model would not continue a sentence; a dead target is skipped instead of tried on every request | [0004](docs/adr/0004-fall-back-before-the-first-token-with-a-breaker-per-target.md) |
| Semantic cache only for single questions, off by default, with a measured limit | A wrong answer is worse than a paid one | [0005](docs/adr/0005-match-single-questions-by-embedding-distance-in-postgres.md) |
| Metrics labelled by alias and model, cost per key read from PostgreSQL | A key label would multiply every time series by the number of keys | [0006](docs/adr/0006-label-metrics-by-model-and-read-cost-per-key-from-postgres.md) |
| Nothing on the request path runs in a thread; uvloop and httptools; scale with processes | With seven thread pool hops per request and a pure-Python HTTP parser, the gateway added 928 ms at p95 with 300 streams; now 18 ms | [0007](docs/adr/0007-keep-the-event-loop-free-and-scale-with-processes.md) |
| The big model runs on vLLM, 4-bit AWQ, as one more provider in the catalog | A GPU server shared by many clients: 4 times Ollama's tokens per second with 64 users on the same A100; AWQ fits a 32B model and the fallback model on one 40 GB card | [0008](docs/adr/0008-serve-the-big-model-with-vllm-as-one-more-provider.md) |

## Known limits

- **One process relays about 4,000 tokens per second** on a 4-vCPU machine. More traffic needs more gateway processes
  behind a load balancer, which this repository does not set up.
- **Some state is per process:** circuit breakers, and the 10-second key cache (a key revoked on one instance works on
  another for up to 10 s).
- **Limits fail open:** while Redis is down, requests pass without limits and are still recorded in PostgreSQL.
- **The semantic cache with `qwen3-embedding:0.6b` finds only nearly identical questions** at the limit that gives no
  wrong answers (1 of 30 reworded questions).
- **`/metrics`, the fake provider and Grafana have no login.** Keep their ports private. vLLM's `/health` and
  `/metrics` are open too; its `/v1` needs the key.
- **`chat-big` needs a GPU with 40 GB** for vLLM. The demo runs everything on one Colab machine for one session; it
  is not a long-running service.
- **Only OpenAI-compatible providers.** A provider with its own API needs an adapter.

## Checks

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
```

The database and Redis tests start PostgreSQL and Redis in Docker with Testcontainers, so Docker must be running.
CI also builds the image, starts everything with `docker compose --profile app up --wait`, and sends a key, a
cached request, a stream, a usage report and a metrics read through the running containers. It also checks
`colab/serve-vllm.sh` with ShellCheck; a test checks that every code cell of the notebook compiles.

## Roadmap

- Several gateway processes behind a load balancer, measured with the same load tool.
- Alert rules for time to first token, error rate and gateway CPU.

## Documentation

- [GLOSSARY.md](GLOSSARY.md): the words this project uses
- [docs/adr](docs/adr): architecture decisions
- [docs/measurements](docs/measurements): measured results the defaults come from
- [docs/load-test.md](docs/load-test.md): how much latency the gateway adds under load
- [docs/gpu-load-test.md](docs/gpu-load-test.md): vLLM and Ollama on one A100 with 1 to 64 users
- [colab/remote-gpu.ipynb](colab/remote-gpu.ipynb): the remote GPU demo
