# 7. Keep the event loop free and scale with processes

Date: 2026-12-18

## Status

Accepted

## Context

The gateway is one Python process with one asyncio event loop. Every streamed token passes through that loop twice:
once read from the provider, once written to the client. The [load test](../load-test.md) sent the same open-loop
load to the fake provider directly and through the gateway (50-token streams at 10 tokens per second). The first run
added 19 ms at p95 with 100 streams, 928 ms with 300 and 14 s with 500, with the process at 100 % of one core.

A profile at 300 streams showed two problems besides the expected work per token:

- Seven FastAPI dependencies of `/v1/chat/completions` were plain `def` functions that only read `app.state`. FastAPI
  runs those in a worker thread, so every request made seven trips to the thread pool and back.
- uvicorn ran on the standard asyncio loop and h11, an HTTP parser written in Python.

## Decision

1. **Nothing on the request path runs in a thread.** Endpoints and dependencies are `async def`. A test sends one
   request to every client endpoint and fails if any gateway code ran in a thread. Blocking work, if it is ever
   needed, goes to a thread on purpose and visibly (`asyncio.to_thread`), not by accident through a `def`.
2. **uvicorn runs on uvloop and httptools.** They are set explicitly instead of left to uvicorn's automatic choice,
   so a missing package stops the gateway at start instead of quietly costing half its capacity. On Windows, where
   uvloop does not exist, the standard loop is used.
3. **One process per core; more capacity means more processes.** One process relays about 4,000 events per second on
   the test machine. Above that, run more gateway processes (containers or replicas) behind a load balancer, not
   uvicorn `--workers` inside one container. Keys, limits, budgets, caches and usage are in Redis and PostgreSQL and
   are shared already. Breakers and metrics stay per process, and Prometheus reads each process as its own target.
4. **Not now:** passing provider bytes through without parsing them, a faster JSON library, or another HTTP client.
   The second profile, at 400 streams, has no single hot spot left. The time is spread over framework code that runs
   once per event (reading the provider's stream, the middleware on every write, task switching).

## Consequences

- With the same test, the gateway adds 18 ms at p95 with 300 streams (71 % CPU) and 634 ms with 500, instead of
  928 ms and 14 s.
- The capacity of one process is a number to watch: `rate(process_cpu_seconds_total[1m])` near 1 means requests are
  waiting for the event loop. Time to first token grows long before any request fails.
- With several processes, each one trips its own breakers after 5 failures, so a dead target gets up to 5 failed
  requests per process. Prometheus sums counters and histograms across processes; the breaker gauge shows one series
  per process.
- `uvicorn --workers` would share one port between processes in one container, and each Prometheus scrape would
  reach whichever process accepted it, with its own registry. Making that work needs the multiprocess mode of
  prometheus-client, which supports no custom collectors: neither the breaker gauge nor the process CPU and memory
  metrics.
- Several processes were not measured here. A local model on one GPU serves fewer streams than one gateway process
  can relay, so in front of Ollama one process is enough.
