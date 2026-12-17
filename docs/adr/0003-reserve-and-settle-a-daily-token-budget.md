# 3. Reserve and settle a daily token budget, and let requests pass when Redis is down

Date: 2026-12-17

## Status

Accepted

## Context

Model providers bill by token, not by request. A request limit treats a one-line question and a 4,000-token answer
as the same thing, so it cannot cap what a key spends. A token limit has its own problem: the number of tokens is
known only after the answer, often after a stream of many seconds, while the decision to let a request in has to be
made before it starts. Many requests of the same key can be in flight at once, on several gateway instances.

Counting the exact prompt tokens up front is not possible either: every model family has its own tokenizer, and the
gateway would need all of them.

## Decision

Every key has a daily token budget (`daily_token_limit`), counted per UTC day in Redis under
`sy:tok:{key}:{YYYYMMDD}`, which expires after 48 hours.

1. **Estimate.** Before a request goes to a provider the gateway estimates its largest possible size: one token
   per three characters of the prompt, rounded up, plus `max_tokens` (the alias's cap when the client sends none).
   Embedding requests have no output, so only the prompt counts.
2. **Reserve.** A Lua script reads what the key has used today and adds the estimate only if the sum stays within
   the budget. The script runs in Redis without anything in between, so requests arriving at the same moment
   cannot all see the same remaining budget. If the estimate does not fit, the request gets
   `429 tokens_per_day` and never reaches the provider.
3. **Settle.** When the request ends, the difference between the real count and the estimate is added
   (`INCRBY`, usually negative). The real count comes from the provider; when a stream breaks before the provider
   reports it, the estimate from the text sent so far is used. A request that failed before producing anything
   gives its whole reservation back. Settling always goes to the day of the reservation, so an answer that ends
   after midnight is charged to the day it started.

**When Redis cannot be reached, requests pass without any of the three limits** (requests per minute, tokens per
day, open streams). The gateway logs once when Redis becomes unreachable and once when it is back, and counts the
requests that passed unchecked. Usage records keep going to PostgreSQL. Redis calls give up after 0.5 s with no
retries.

## Consequences

- A key can never spend more than its budget through concurrent requests: in the test, 50 reservations of 100
  tokens against a budget of 1,000 admit exactly 10. A version that read and then added in two commands admitted 37.
- The estimate is on the high side on purpose: `max_tokens` is the most an answer may use, and most answers stop well
  before it. A key close to its budget is refused a little early. A client that needs less can ask for a smaller
  `max_tokens`. The budget can be passed only by a prompt that needs more than one token per three characters; the
  extra is charged when the request settles, and the next request sees it.
- If a gateway crashes in the middle of a request, nothing settles the reservation and the estimate stays charged
  until the day ends. The error again stops the key early instead of letting it overspend.
- Compared with QuotaGate, which counted requests in a window, the unit here is the thing that costs money, and
  the count is corrected after the fact. The request-per-minute limit remains only as a coarse guard.
- Failing open means that during a Redis outage a key can spend beyond its budget; the usage records show how
  much, afterwards. Failing closed would turn a Redis outage into an outage of every AI feature behind the gateway.
  For a gateway in front of a company's products the second is worse. A deployment where a budget must never be
  exceeded (prepaid credit, for example) should fail closed instead; the choice sits in one place
  (`RedisLimiter.guarded`).
