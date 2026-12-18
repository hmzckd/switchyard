# 6. Label metrics by alias and model, and read cost per key from PostgreSQL

Date: 2026-12-17

## Status

Accepted

## Context

The gateway already writes one usage row per request to PostgreSQL (tokens, cost, timing, outcome, key). Operators
also need live numbers: requests per second, time to first token, errors, cache hits, fallbacks, breaker states. Those
come from Prometheus, which reads `/metrics` every few seconds and stores each label combination as its own time
series.

Three questions need an answer:

- Which labels do the metrics carry? "Cost per API key" is the first thing people ask for, and a `key_id` label would
  give it straight from Prometheus.
- How is latency measured: an average, a summary computed in the gateway, or a histogram?
- Where are the numbers counted, so that a request is counted once whether it was answered, refused or cached?

## Decision

1. **Labels are a fixed, short list:** alias, provider, model, plus status, token direction or cache result. No key
   id, key name, request id or user. The default catalog has 4 aliases and 4 targets, so
   `switchyard_request_duration_seconds` stays at a few hundred series however many keys exist.
2. **Cost and tokens per key come from PostgreSQL.** The Grafana dashboard has a PostgreSQL data source and reads
   `usage_records` joined with `api_keys`. The database is the record of what each key spent; Prometheus shows how
   the system behaves.
3. **Histograms for durations and distances.** Time to first token, request duration and the semantic cache distance
   are histograms with fixed buckets. Percentiles are estimated in Prometheus with `histogram_quantile`, so they can
   be summed across aliases, models and gateway instances. A summary computes percentiles inside one process and
   cannot be added up.
4. **Counted from the usage entry.** The recorder that writes usage rows also hands each entry to the metrics, so
   `/metrics` and `usage_records` count the same requests: everything that reached the router, including requests
   refused by a limit and cache hits. Requests refused earlier (no key, unknown alias, invalid body) are in neither.
5. **State is read when Prometheus asks.** The breaker gauge reads the router's breakers at scrape time instead of
   being updated on every state change. Open streams is a gauge that the relay raises and lowers in a `finally`, so a
   client that leaves half way does not leave it raised.
6. **Known series start at 0.** At startup the gateway creates the series of every alias, target and status the
   catalog allows. Added after the first run on Colab: a model that got one request showed 0 in Prometheus, because
   a series that appears with the value 1 has no earlier sample for `increase()` to compare with.
7. **`/metrics` needs no key.** Prometheus would need a secret otherwise, and the metrics contain no key, prompt or
   answer. The port is meant to stay private.

## Consequences

- A per-key panel queries PostgreSQL. That is slower than Prometheus and puts load on the database. The dashboard
  reads only the selected time range, grouped, every time it refreshes. The table's index is `(key_id, created_at)`,
  made for one key's report, so the dashboard's query reads the rows of the time range without it. That is fine at
  this size; with millions of rows the next step is an index on `created_at` or a table of totals per hour.
- A new alias or model adds series; a new key does not.
- Percentiles are estimates: a p95 inside the 0.25 to 0.5 second bucket is interpolated within that bucket. Buckets
  were chosen for the range we see (50 ms warm local model to 120 s cold start).
- Counters restart from zero when the gateway restarts; `rate()` and `increase()` handle the reset. What happened
  in the last seconds before a crash never reaches Prometheus.
- `/metrics` has about 600 `switchyard_*` lines at startup with the default catalog, most of them 0. Rate panels on the
  dashboard hide series at 0.
- A process restart loses nothing important: the database still has every request.
