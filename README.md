# Switchyard

Switchyard is an LLM gateway: one OpenAI-compatible endpoint in front of several model providers. Teams call it
with a virtual key instead of a provider key, and the gateway applies per-key token budgets and rate limits,
routes model aliases to real models with fallback, caches repeated prompts, and records the tokens, cost and
latency of every request.

It runs fully on a local machine: [Ollama](https://ollama.com) serves the real models, and a small fake provider
drives the tests, CI and load tests.

> Work in progress. The full README with the API overview, design decisions and measurements comes with the last step.

## Stack

| Area | Choice |
|---|---|
| Language | Python 3.14, uv |
| Web | FastAPI, Pydantic, uvicorn |
| Data | PostgreSQL 18 with pgvector, Redis 8 |
| Quality | pytest, ruff, mypy (strict) |

## Run locally

1. Install [uv](https://docs.astral.sh/uv/) and Docker.
2. Start PostgreSQL and Redis:

   ```bash
   docker compose up -d
   ```

3. Install the dependencies and start the gateway:

   ```bash
   uv sync
   uv run switchyard
   ```

4. Check it:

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

### Call the gateway

With the fake provider running, the gateway forwards OpenAI requests to it:

```bash
curl http://127.0.0.1:8700/v1/chat/completions \
  -H "content-type: application/json" \
  -d '{"model": "sim-large", "messages": [{"role": "user", "content": "hello"}]}'
```

Any OpenAI client works by changing its base URL:

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8700/v1", api_key="unused")
completion = client.chat.completions.create(
    model="sim-large", messages=[{"role": "user", "content": "hello"}]
)
```

Provider failures come back in the OpenAI error format: `400 upstream_rejected_request` when the provider refuses
the request itself, `502 upstream_error` when it fails or cannot be reached, `504 upstream_timeout` when it does not
answer in time. Responses carry an `x-request-id` header.

### Streaming

With `"stream": true` the gateway relays the provider's server-sent events as they arrive:

```bash
curl -N http://127.0.0.1:8700/v1/chat/completions \
  -H "content-type: application/json" \
  -d '{"model": "sim-large", "messages": [{"role": "user", "content": "hello"}], "stream": true}'
```

- The gateway waits for the first visible token before it answers. A failure or timeout before that point is a normal
  JSON error with a 4xx/5xx status; after it, the status is already 200, so a failure is sent as a final
  `data: {"error": {...}}` event followed by `data: [DONE]`.
- Four limits apply: connecting (`2 s`), the first token (`30 s`), the gap between two chunks (`15 s`) and the whole
  request (`300 s`). Each one is a `SWITCHYARD_UPSTREAM_*_TIMEOUT_SECONDS` setting.
- The gateway always asks the provider for token usage (`stream_options.include_usage`) so it can count tokens, and
  passes the usage chunk on only to clients that asked for it.
- When the client disconnects, the gateway closes the provider connection, so the model stops generating tokens
  nobody will read.
- Every stream is logged with its outcome, time to first token and token counts.

## Checks

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
```

## Documentation

- [GLOSSARY.md](GLOSSARY.md): the words this project uses
- [docs/adr](docs/adr): architecture decisions
