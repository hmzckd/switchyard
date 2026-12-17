# 4. Fall back to the next target only before the first token, with a circuit breaker per target

Date: 2026-12-17

## Status

Accepted

## Context

Providers fail: a cloud API has an outage or answers `429` when it is overloaded, a local server is restarted, a
model takes too long to load. An alias already lists its targets in order (for example `cloud-sim`: the cloud model
first, the local `gemma3:4b` second), so the gateway can answer from another target when the first one fails. Two
questions need an answer:

- Which failures move a request to the next target, and until which moment is that still possible?
- How does the gateway stop sending requests to a target that is down, instead of waiting for it to fail every time?

A streamed answer adds a constraint. Once the first token has been sent, the client has part of one model's answer
and a `200` status. Another model would not continue that sentence; it would start its own.

## Decision

1. **Fall back on failures of the provider, not of the request.** A connection that cannot be made, a timeout,
   `5xx`, `429`, an invalid answer, or a stream that breaks before its first token moves the request to the next
   target. Any other `4xx` (bad request, wrong provider key, unknown model) goes to the client as it is: the next
   target would refuse the same request, or the backup would hide a configuration mistake of our own.
2. **No retry on the same target.** The request goes straight to the next target. A model call is slow and costly;
   asking the same failing provider again doubles the wait.
3. **Only before the first token.** For a stream, the fallback covers opening the stream up to its first visible
   token. A failure after that ends the stream with an error event and `[DONE]`, as before. The test written first
   wrapped the whole stream in the fallback instead; when the first provider broke after three words, the client
   got `signal station platform` from `sim-large` followed by a complete, different answer from `sim-small` in the
   same message.
4. **A circuit breaker per target** (provider and model), shared by every alias that uses the target. Five failures
   in a row open it for 30 seconds: the target is skipped without being called. After that one trial request goes
   to it (half-open); success closes the breaker, failure opens it for another 30 seconds. A trial that never
   reports back, because its client left, is replaced by a new one after 30 seconds. A non-streamed answer counts
   as success when it arrives; a stream counts at its end, so a provider that keeps breaking streams half way is
   skipped too. A `4xx` answer counts as success: the provider is up. The numbers are settings
   (`SWITCHYARD_BREAKER_FAILURES`, `SWITCHYARD_BREAKER_OPEN_SECONDS`) and the clock is injected, so the tests do not
   wait.
5. **Breakers live in the memory of each gateway instance**, not in Redis.
6. **When every target of an alias is skipped**, the gateway answers `503 no_available_target` at once, with
   `retry-after` set to the seconds until the earliest trial.
7. **Timeouts.** The first-token and idle limits apply to each target. The 300 s total applies to the whole request:
   the time spent on a failed target is taken off the backup's total. A stream therefore never outlives its 300 s
   lease in the open-stream limit (ADR 0003).
8. **The usage record** names the target that answered (or the last one tried, or the first when all were
   skipped) and its price, and
   `fallback_used` tells whether it was a backup. `/admin/usage` counts them as `fallbacks`.

## Consequences

- When one provider is down, users still get an answer, from another model. The `x-switchyard-provider` and
  `x-switchyard-model` headers and the usage records show which one. Its quality and style can differ; that is the
  price of availability, and it is why the order of targets is a product decision.
- The breaker turns a slow failure into a fast one. A cloud model that hangs costs the first-token timeout (30 s)
  before the backup starts; with the breaker only the first five requests pay it, and the rest go straight to the
  backup until the trial.
- An embedding alias should list only targets that serve the same model. Vectors from two different models cannot
  be compared, so a backup model would silently break every search that mixes them. `embed` has one target.
- With N gateway instances, a dead target receives up to 5 × N failing requests before every instance skips it.
  Keeping the count in Redis would save those few requests, at the price of a network call on every request and one
  more component that can fail.
- "Five in a row" is easy to explain and to test, but a target that fails every third request never opens its
  breaker. A rate over a window (half of the last 20 requests, for example) would catch that; it can replace the
  counter inside `Breaker` without changing its callers.
- A request can wait for several targets. With the default catalog the longest path is a hanging cloud model (30 s)
  followed by a slow local model, still within the 300 s total.
