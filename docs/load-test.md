# Load test

How much latency does the gateway add to a streamed answer, and how many streams can one gateway process carry?

The load tool in [`loadtest/`](../loadtest) sends the same load twice: first straight to the fake provider, then
through the gateway to the same fake provider. The difference between the two is what the gateway adds.

## Method

- **Streams.** Every request is `stream: true` and asks for 50 tokens. The fake provider sends the first token after
  500 ms and then 10 tokens per second, so one stream takes 5.4 s. "100 streams" means about 100 streams are open at
  the same time.
- **Open loop.** Requests start at a fixed rate, streams / 5.4 s (Little's law: open streams = arrival rate x time
  per stream), whether earlier requests have answered or not. A closed loop (N workers that each wait for their
  answer before sending the next request) slows down with the system it measures and hides the queue that builds up.
- **Latency from the due time.** Time to first token (TTFT) is measured from the moment a request was due to start,
  not from when the tool managed to send it. If the tool itself falls behind, that delay counts against the result
  instead of disappearing (coordinated omission). The "Latest start" column shows how far behind the tool fell.
- **Steady window.** The load runs for 30 s. Requests due in the first 5.4 s are left out, while the number of open
  streams is still climbing.
- **The whole request path.** The gateway checks the virtual key, counts the request and reserves tokens in Redis,
  holds a stream slot, relays the stream, writes a usage row to PostgreSQL and updates the metrics. The requests have
  no `temperature: 0` and send `x-switchyard-cache: no-store`, so none is answered from the cache.
- **Gateway numbers.** The tool reads the gateway's `/metrics` once a second: resident memory, CPU seconds and open
  streams.
- **Percentiles** use the nearest rank: p95 is the value 95 % of requests stayed at or under.

## Machine

One cloud machine with 4 vCPUs (Intel Xeon, 2.1 GHz) and 16 GB of memory runs everything: the gateway (one process),
the fake provider (one process), the load tool, and PostgreSQL and Redis in Docker. Python 3.14.

## Results

```bash
uv run python -m loadtest
```

| Streams | Target | Requests | Errors | In flight | TTFT p50 | TTFT p95 | TTFT p99 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | direct | 453 | 0 | 100 | 503 ms | 504 ms | 505 ms |
| 100 | gateway | 453 | 0 | 100 | 507 ms | 512 ms | 525 ms |
| 300 | direct | 1359 | 0 | 300 | 502 ms | 504 ms | 505 ms |
| 300 | gateway | 1359 | 0 | 300 | 510 ms | 521 ms | 537 ms |
| 500 | direct | 2264 | 0 | 500 | 502 ms | 504 ms | 510 ms |
| 500 | gateway | 2265 | 0 | 539 | 700 ms | 1138 ms | 1704 ms |
| 1000 | direct | 4529 | 0 | 1015 | 520 ms | 591 ms | 660 ms |
| 1000 | gateway | 4530 | 0 | 2060 | 24115 ms | 28513 ms | 28859 ms |

| Streams | Added TTFT p50 | Added TTFT p95 | Added TTFT p99 | Gateway memory (peak) | Gateway CPU | Open streams (peak) | Latest start |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | +5 ms | +8 ms | +20 ms | 130 MB | 30 % | 91 | 17 ms |
| 300 | +7 ms | +18 ms | +32 ms | 145 MB | 71 % | 273 | 31 ms |
| 500 | +198 ms | +634 ms | +1194 ms | 169 MB | 98 % | 539 | 39 ms |
| 1000 | +23595 ms | +27922 ms | +28198 ms | 186 MB | - | 627 | 237 ms |

- **Up to 300 streams the gateway adds 18 ms at p95** and uses 71 % of one CPU core.
- **At 500 streams the process is at 98 % CPU.** Requests wait for the event loop, p95 grows to +634 ms and
  "In flight" is higher than 500 because streams take longer than 5.4 s.
- **At 1000 streams it falls behind for good.** Requests keep arriving faster than they finish, the queue grows for
  the whole run and TTFT reaches 24 to 28 s. No request failed, they only waited. The gateway answered fewer than two
  `/metrics` reads inside the window, so there is no CPU number.
- **Memory** is 117 MB at rest and grows by about 0.1 MB per open stream.
- The direct calls stay near 503 ms up to 500 streams; at 1000 the fake provider and the load tool, both single
  Python processes on the same machine, add up to 90 ms of their own at p95.

### The limit is events per second, not streams

Each token is one server-sent event that the gateway reads, parses, checks, re-encodes and writes. The same test with
faster streams (100 tokens at 50 tokens per second, 2.5 s per stream):

| Streams | Events per second | Added TTFT p50 | Added TTFT p95 | Gateway CPU |
| --- | --- | --- | --- | --- |
| 50 | 2,500 | +9 ms | +18 ms | 50 % |
| 100 | 5,000 | +61 ms | +406 ms | 95 % |

With 10 tokens per second, 300 streams (3,000 events per second) fit and 500 (5,000) did not. One gateway process
on this machine relays about 4,000 events per second before latency grows: about 400 streams of a slow local model,
about 80 streams of a hosted model that writes 50 tokens per second.

### A smaller machine

The same tool on a Google Colab machine with 2 vCPUs, which also ran Ollama with three models loaded, Prometheus and
Grafana (20 s per level):

| Streams | Added TTFT p50 | Added TTFT p95 | Added TTFT p99 | Gateway CPU |
| --- | --- | --- | --- | --- |
| 50 | +8 ms | +33 ms | +56 ms | 21 % |
| 100 | +7 ms | +60 ms | +108 ms | 41 % |
| 200 | +1,705 ms | +4,167 ms | +5,120 ms | 59 % |

At 200 streams the time to first token grew by seconds while the gateway used only 59 % of one core. Its event loop
was not full; it was waiting for a core. Two vCPUs were shared by the gateway, the fake provider, the load tool,
PostgreSQL, Redis, Prometheus, Grafana and Ollama, and the gateway's own work doubles the work on the machine (the fake
provider still writes every event, the tool still reads it, and the gateway reads and writes it in between). A process
below 100 % CPU with growing latency points at the machine, not the process.

## What was changed

The first run of the same test saturated the gateway at 300 streams:

| Streams | Added TTFT p95 before | Added TTFT p95 after | Gateway CPU before | Gateway CPU after |
| --- | --- | --- | --- | --- |
| 100 | +19 ms | +8 ms | 41 % | 30 % |
| 300 | +928 ms | +18 ms | 100 % | 71 % |
| 500 | +14,255 ms | +634 ms | 99 % | 98 % |
| 1000 | +51,804 ms | +27,922 ms | 98 % | - |

A profile of the gateway at 300 streams (py-spy, 200 samples per second) showed where the time went:

1. **Thread pool hops.** FastAPI runs a dependency written as `def` in a worker thread so that it cannot block the
   event loop. Seven dependencies of `/v1/chat/completions` only read an object from `app.state`, and each one cost a
   trip to a thread and back. They are `async def` now and run on the event loop. A test fails if a client request
   runs any gateway code in a thread.
2. **Event loop and HTTP parser.** uvicorn ran on the standard asyncio loop with h11, an HTTP parser written in
   Python. It now runs on uvloop (an event loop built on libuv) with httptools (the C parser from Node.js). On Windows
   uvloop does not exist and the standard loop is used.

The second profile, at 400 streams, has no single hot spot left: about 30 % reading the provider's stream (httpx,
httpcore and h11), 16 % setting requests up, about 10 % sending events through Starlette's middleware and uvicorn,
7 % in the Redis limiter, 6 % JSON, and much of the rest switching between tasks in asyncio and anyio. Most of it is
framework code that runs once per event.

## Beyond one process

One Python process runs one event loop on one core. More streams need more processes, each with its own port or
container, behind a load balancer. Keys, limits, budgets, caches and usage already live in Redis and PostgreSQL, so
processes share them. Breakers and metrics stay per process: each process finds out about a failing target on its
own, and Prometheus reads each process as its own target. See
[ADR 0007](adr/0007-keep-the-event-loop-free-and-scale-with-processes.md).

Not measured here: several gateway processes, and a real model. A local model on one GPU serves far fewer streams
than one gateway process can relay, so in front of Ollama the gateway is not the bottleneck.

## Run it yourself

1. Start PostgreSQL, Redis, the fake provider and the gateway as in [Run locally](../README.md#run-locally).
2. Run the tool with the admin key. It creates a key without limits for the run, revokes it at the end, and sets the
   fake provider's speed through `PUT /_behavior`:

   ```bash
   SWITCHYARD_ADMIN_KEY=... uv run python -m loadtest
   uv run python -m loadtest --concurrency 50 100 --tokens-per-second 50 --max-tokens 100
   ```

Options: `--concurrency` (streams, default 100 300 500 1000), `--seconds` (30), `--max-tokens` (50),
`--first-token-ms` (500), `--tokens-per-second` (10), `--pause` between runs (5 s). The tool prints both tables as
Markdown. Run it on a machine where the gateway is not competing with other work, and treat the numbers as this
machine's numbers.
