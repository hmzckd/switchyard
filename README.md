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
