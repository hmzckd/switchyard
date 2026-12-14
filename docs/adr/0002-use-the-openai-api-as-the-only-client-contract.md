# 2. Use the OpenAI API as the only client contract

Date: 2026-12-14

## Status

Accepted

## Context

Clients need one stable API no matter which provider answers. A custom API would force every team to write its
own client. The OpenAI `/v1` API has become the common shape: Ollama, vLLM and most hosted providers accept it,
and the official client libraries can point at any base URL.

## Decision

Clients talk to Switchyard only through the OpenAI-compatible endpoints `/v1/chat/completions`,
`/v1/embeddings` and `/v1/models`, including streaming and the OpenAI error format. Providers are reached through
the same shape. Gateway-specific information travels in `x-switchyard-*` headers, never in new body fields.
Administration lives under a separate `/admin` path.

## Consequences

- A team switches to Switchyard by changing the base URL and the key, nothing else.
- An acceptance test calls the gateway with the official `openai` Python library, so compatibility is checked,
  not claimed.
- Features that the OpenAI API cannot express are out of scope unless they fit in a header.
