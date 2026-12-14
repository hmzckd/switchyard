# Glossary

| Term | Meaning |
|---|---|
| **Gateway** | Switchyard itself: the single service that teams call instead of calling model providers directly. |
| **Provider** | A server that runs models and speaks the OpenAI API: Ollama, the fake provider, or any OpenAI-compatible service. |
| **Model** | A concrete model on a provider, for example `gemma3:4b` on Ollama. |
| **Target** | One provider and model pair that the gateway can send a request to. |
| **Alias** | The model name a team writes in its request, such as `chat-fast`. The gateway turns it into an ordered list of targets. |
| **Virtual key** | A key that Switchyard issues to a team. It is not a provider key; teams never see provider keys. |
| **Token** | The unit models read and write and providers bill by. A word is usually one to three tokens. |
| **OpenAI-compatible API** | The request and response shapes of OpenAI's `/v1` API, which most providers and client libraries use. |
| **Stream** | An answer sent piece by piece as server-sent events (`data: {...}` lines ending with `data: [DONE]`), so the user sees the first words before the model has finished. |
| **Fake provider** | A small OpenAI-compatible server in this repository whose speed, answer length and failures can be set. Tests, CI and load tests use it instead of a real model. |
| **Upstream** | The provider a request is forwarded to, seen from the gateway. Upstream errors are the provider's failures, not the client's. |
| **Request ID** | A unique id (`x-request-id`) the gateway gives every request. It is returned to the client, sent to the provider and written to the logs, so one request can be followed everywhere. |
