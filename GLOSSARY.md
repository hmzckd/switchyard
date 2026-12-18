# Glossary

| Term | Meaning |
|---|---|
| **Gateway** | Switchyard itself: the single service that teams call instead of calling model providers directly. |
| **Provider** | A server that runs models and speaks the OpenAI API: Ollama, the fake provider, or any OpenAI-compatible service. |
| **Model** | A concrete model on a provider, for example `gemma3:4b` on Ollama. |
| **Target** | One provider and model pair that the gateway can send a request to. |
| **Alias** | The model name a team writes in its request, such as `chat-fast`. The gateway turns it into an ordered list of targets. |
| **Virtual key** | A key that Switchyard issues to a team (`sk-sy-...`). It is not a provider key; teams never see provider keys. The database keeps only its SHA-256 hash. |
| **Admin key** | The single key, set in `SWITCHYARD_ADMIN_KEY`, that may use the `/admin` endpoints to create, change and revoke virtual keys. It cannot call `/v1`. |
| **Allowed aliases** | The aliases one virtual key may use. Any other alias is refused with `403`. |
| **Key prefix** | The first ten characters of a key (`sk-sy-AbCd`), stored and shown so people can tell keys apart without seeing the secret. |
| **Token** | The unit models read and write and providers bill by. A word is usually one to three tokens. |
| **OpenAI-compatible API** | The request and response shapes of OpenAI's `/v1` API, which most providers and client libraries use. |
| **Stream** | An answer sent piece by piece as server-sent events (`data: {...}` lines ending with `data: [DONE]`), so the user sees the first words before the model has finished. |
| **Fake provider** | A small OpenAI-compatible server in this repository whose speed, answer length and failures can be set. Tests, CI and load tests use it instead of a real model. |
| **Upstream** | The provider a request is forwarded to, seen from the gateway. Upstream errors are the provider's failures, not the client's. |
| **Request ID** | A unique id (`x-request-id`) the gateway gives every request. It is returned to the client, sent to the provider and written to the logs, so one request can be followed everywhere. |
| **TTFT** | Time to first token: how long the client waits before the first visible piece of a streamed answer. It is what makes a chat feel fast or slow. |
| **Commit point** | The moment the gateway sends the first byte of a streamed answer. Before it, a failure can still become a normal error response; after it, the status is already 200 and a failure can only be reported inside the stream. |
| **Cold start** | The first request to a model that is not in GPU memory yet: the provider loads it from disk first, so the first token can take seconds to minutes instead of a fraction of a second. |
| **Model catalog** | `config/models.yaml`: the providers the gateway knows, the aliases clients may use, and the targets behind each alias. |
| **Migration** | A numbered script in `migrations/` that changes the database schema one step. Alembic records which ones have run, so every database reaches the same schema the same way. |
| **Usage record** | One row per request that reached a provider: who sent it, which model answered, tokens, cost, timing and outcome. Rows are only ever inserted. |
| **Micro-dollar** | One millionth of a US dollar, the unit costs are stored in as whole numbers. A price per million tokens in dollars is the same number in micro-dollars per token. |
| **Reference cost** | What a request would have cost on a hosted API, using the reference price in `config/models.yaml`. For local models it is the saving; for paid models it equals the real cost. |
| **Backpressure** | Slowing the producer down when the consumer cannot keep up. Here: when the usage queue is full, requests wait for space instead of losing records. |
| **Rate limit** | A cap on how much one key may use in a period. Here: requests per minute and open streams; a request over a limit gets `429`. |
| **Fixed window** | Counting requests per clock minute (`12:04:00` to `12:04:59`) and starting from zero at the next minute. Simple and cheap, but a key can send its limit at the end of one minute and again at the start of the next. |
| **Lease** | A slot that is taken for a limited time and ends by itself unless it is given back earlier. Open streams are leases, so a crashed gateway cannot keep a key's slots forever. |
| **Fail open** | Letting requests through when the system that checks a limit (Redis) is unreachable, instead of refusing them. The opposite, fail closed, refuses everything. |
| **Token budget** | The number of tokens one key may use per UTC day (`daily_token_limit`). It is the limit that caps spending; the request limit is only a coarse guard. |
| **Reservation** | The estimated tokens a request takes from the budget before it goes to a provider. When the request ends it is settled: the difference to the real count is given back or charged. |
| **Fallback** | Answering a request from the next target of its alias when the current target fails. Here it happens only before the first token of an answer has been sent. |
| **Circuit breaker** | A switch per target that stops sending requests to a target after 5 failures in a row (open), lets one trial request through after 30 s (half-open), and starts sending again when the trial succeeds (closed). Named after the electrical breaker that cuts power before the wiring burns. |
| **Trial request** | The single request a half-open breaker lets through to find out whether its target works again. |
| **Exact cache** | Answers kept in Redis for an hour and reused when the same key sends the same request again with `temperature: 0`. "Same" means the same fingerprint, not similar wording; that is the semantic cache. |
| **Fingerprint** | The SHA-256 of a request written as JSON with sorted keys, minus the fields that cannot change the answer (`stream`, `user`). Two requests with the same fingerprint must get the same answer. |
| **Cache hit / miss / bypass** | `hit`: the answer came from the cache. `semantic-hit`: it came from the semantic cache, for a question asked in other words. `miss`: the request could be cached but was not there yet, so a provider answered (and the answer was stored). `bypass`: the request may not use the cache at all. |
| **Saved cost** | What a cache hit would have cost if it had gone to the provider: the cost of the answer it reused. |
| **Embedding** | A list of numbers (here 1,024) that a model computes for a text so that texts with a similar meaning get similar numbers. |
| **Cosine distance** | How far apart two embeddings point: 0 for the same direction, 1 for unrelated, 2 for opposite. pgvector writes it `<=>`. |
| **Semantic cache** | Answers reused for a question that means the same as one asked before, found by the cosine distance between their embeddings. |
| **False match** | A semantic cache hit for a question that only looks like the stored one ("Istanbul" and "Ankara" weather): the user gets an answer to another question. |
| **HNSW** | Hierarchical Navigable Small World: the pgvector index that finds near vectors without comparing against every row. It is approximate. |
| **pgvector** | The PostgreSQL extension that adds the `vector` type, distance operators and vector indexes. |
| **Metric** | A number the gateway exposes on `/metrics` under a fixed name, such as `switchyard_requests_total`. |
| **Label** | A name and value attached to a metric (`alias="chat-fast"`). Each combination of label values is its own time series. |
| **Counter** | A metric that only goes up, such as requests or tokens. It restarts from zero when the process restarts; `rate()` and `increase()` in Prometheus see the reset and keep counting. |
| **Gauge** | A metric that goes up and down and shows a current state, such as open streams or whether a breaker is open. |
| **Histogram** | A metric that counts observations in buckets (`le="0.5"`: at most 0.5 seconds) and keeps their sum and count, so percentiles can be estimated later. |
| **Percentile** | The value a given share of observations stays under: p95 time to first token is the time 95 out of 100 requests were faster than. It shows the slow tail that an average hides. |
| **Cardinality** | The number of time series a metric produces: every combination of its label values. Labels with an open-ended list of values, such as API keys, make it grow without limit. |
| **Scrape** | Prometheus reading `/metrics` on a schedule (every 5 seconds here) and storing the values with a timestamp. |
| **Dashboard** | A Grafana page of panels, each one a query to Prometheus or PostgreSQL drawn as a graph, number or table. |
| **Load test** | Sending a planned amount of traffic to a system and measuring latency, errors and resource use. Here: the same streams straight to the fake provider and through the gateway, so the difference is what the gateway adds. |
| **Open loop** | Starting requests at a fixed rate whatever the system does, as independent users do. A closed loop starts a request only after the previous one answered, so it slows down with the system and hides the queue. |
| **Closed loop** | N users that each send a request, wait for the whole answer and then send the next one, so N requests are always in flight. It hides the queue in front of a service, but it answers what a model server does with N requests at once: the GPU load test uses it. |
| **Coordinated omission** | Measuring latency from when a request was actually sent, so the time it waited to be sent is lost. The load tool measures from when each request was due. |
| **Event loop** | The asyncio loop that runs all of the gateway's requests in turns on one thread. While one piece of code runs without awaiting, every other request waits. |
| **Thread pool** | The worker threads where FastAPI runs endpoints and dependencies written as `def`, so that they cannot block the event loop. Each trip there and back costs time; the gateway's are all `async def`. |
| **uvloop, httptools** | uvloop is an event loop for asyncio built on libuv. httptools is the HTTP parser of Node.js (llhttp) for Python. uvicorn uses both instead of the standard loop and h11. |
| **Compose profile** | A name on services in `compose.yaml` that start only when asked for (`--profile app`). Here: the migrations, the fake provider and the gateway. Without it, `docker compose up` starts only the databases and dashboards. |
| **Smoke test** | A short check that the whole system starts and answers, not a full test. CI's compose job creates a key and sends a few requests through the running containers. |
| **Warm-up** | Work done before measuring so that one-time costs, such as compiling GPU code or filling caches, are not counted. vLLM warms up while it starts; Ollama did it on its first request (18 s in the GPU load test). |
| **Model server** | A program that keeps a model in GPU memory and answers requests for it over HTTP: Ollama on one machine, vLLM on a shared GPU. |
| **vLLM** | A model server for GPUs that many clients share. It speaks the OpenAI API, checks a bearer key and exports Prometheus metrics. `chat-big` uses it. |
| **KV cache** | The attention keys and values of every token a running request has read or written. It lives in GPU memory and grows with each token, so it decides how many requests fit on the GPU at once. |
| **Continuous batching** | Running every active request together in one step on the GPU, and letting new requests join and finished ones leave between steps instead of waiting for a whole batch to end. |
| **Throughput** | The work a server finishes per second. For a model server: output tokens per second over all requests. Batching raises it, while each single answer may get slower. |
| **Quantization** | Storing weights with fewer bits. AWQ keeps 4 bits per weight, so `Qwen3-32B` takes about 19 GB instead of 65 GB, with a small loss in quality. |
| **GPU memory share** | The part of GPU memory vLLM may use (`--gpu-memory-utilization`). Here it is set from the memory that is free when vLLM starts, because Ollama uses the same GPU. |
