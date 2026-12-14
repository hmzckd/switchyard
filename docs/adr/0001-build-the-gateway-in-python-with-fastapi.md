# 1. Build the gateway in Python with FastAPI

Date: 2026-12-14

## Status

Accepted

## Context

The gateway sits between application teams and model providers. Almost all of a request's time is spent waiting
for the model: one to thirty seconds per answer, while the gateway's own work (key check, limits, cache lookup)
takes a few milliseconds. The teams that will call it, and the retrieval and agent services planned next, are
written in Python, which is also the language of most AI tooling.

The options were Go, .NET and Python. Go and .NET are faster per request, but the gateway is bound by waiting on
I/O, not by CPU.

## Decision

Write the gateway in Python 3.14 with FastAPI, async from the start: every call to a provider, PostgreSQL or Redis
is `await`ed, so one process can hold thousands of waiting requests. Use Pydantic for request and response models,
httpx as the HTTP client, uv for dependencies, and mypy in strict mode so that types are checked as in a compiled
language.

## Consequences

- The overhead the gateway adds to each request must be measured, not assumed; the load test reports it.
- A blocking call inside an async handler would stall every request in the process, so libraries must be async
  (httpx, psycopg 3, redis.asyncio).
- The same language and tooling serve the services that will use the gateway.
