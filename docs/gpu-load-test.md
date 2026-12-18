# GPU load test

How many tokens per second does one GPU produce for 1 to 64 users at once, and how much of that depends on the model
server? The same 32B model in 4 bits, on the same A100, served by vLLM and then by Ollama.

The load tool is [`loadtest/capacity.py`](../loadtest/capacity.py);
[`colab/remote-gpu.ipynb`](../colab/remote-gpu.ipynb) runs the whole test on Colab (sections 11 to 14).

## Method

- **Closed loop.** N users each send a question, read the streamed answer to the end and send the next one, so N
  requests are always in flight. Here the number of requests at once is the thing that changes. With an open loop,
  as in the gateway's [load test](load-test.md), the slower server would collect more requests in flight than the
  faster one, and the two would not be compared at the same load.
- **Questions.** 64 different questions, "Explain {topic} to a new backend developer in about 250 words, with one
  example.", about 35 to 40 prompt tokens with the chat template. Thinking is off (vLLM:
  `chat_template_kwargs: {"enable_thinking": false}`, Ollama: `reasoning_effort: "none"`). Answers stop at 256 tokens,
  and every answer reached that limit.
- **Levels.** 1, 8, 32 and 64 users, 60 s each. The first 10 s are not counted.
- **Output tokens per second.** Every answer token that arrived inside the window, divided by its length. When a
  chunk carries several tokens, the answer's `usage.completion_tokens` is spread over its chunks. Here every chunk
  carried one token.
- **Time to first token (TTFT)** from sending a question, for the questions sent inside the window, including the
  ones still waiting when it closed.
- **Per request,** for the answers that ended inside the window: time from sending to the end of the stream, and
  tokens per second between the first and the last token (what one user sees), both p50.
- **Server and GPU.** vLLM's running and waiting requests and KV cache use (highest values of `/metrics`, read every
  second). GPU busy: the share of time any kernel ran, from `nvidia-smi` every second; it says when the GPU was idle,
  not how much of it was used.
- **One stream on its own** before each run, with every event timed and the server's own timings where it sends them.
- **Each server alone on the GPU.** Nothing else held GPU memory while it was measured.
- **Percentiles** use the nearest rank.

## Setup

| | vLLM | Ollama |
| --- | --- | --- |
| Version | vLLM 0.35.0 | Ollama 0.40, llama.cpp runner (the release its install script fetched on 18 December 2026) |
| Model | `Qwen/Qwen3-32B-AWQ`, 4-bit AWQ, 18.2 GiB of weights | `qwen3:32b`, 4-bit Q4_K_M |
| Memory settings | up to 90 % of the GPU (`--gpu-memory-utilization 0.90`), KV cache 16.75 GiB = 61,952 tokens, given out as tokens arrive | 64 slots of 512 tokens (`OLLAMA_NUM_PARALLEL=64`, `OLLAMA_CONTEXT_LENGTH=512`), reserved when the model loads, flash attention on |
| GPU memory in use (`nvidia-smi`) | 36,000 to 36,602 MiB | 27,906 to 27,928 MiB |

Colab, NVIDIA A100-SXM4-40GB, driver 580.82.07. The load tool ran on the same machine. 18 December 2026.

Ollama serves one request per model at a time by default (`OLLAMA_NUM_PARALLEL=1`). The test gives it a slot for
every user, so it compares the servers, not their defaults.

## Results

| Users | vLLM tokens/s | Ollama tokens/s | vLLM / Ollama | TTFT p50, vLLM / Ollama | One answer, vLLM / Ollama |
| --- | --- | --- | --- | --- | --- |
| 1 | 57 | 39 | 1.5x | 33 / 102 ms | 57 / 40 tokens/s, 4.5 / 6.5 s |
| 8 | 434 | 205 | 2.1x | 119 / 592 ms | 55 / 35 tokens/s, 4.7 / 9.2 s |
| 32 | 1,366 | 377 | 3.6x | 341 / 1,598 ms | 45 / 13 tokens/s, 6.0 / 22.9 s |
| 64 | 1,760 | 442 | 4.0x | 639 / 2,947 ms | 29 / 7 tokens/s, 9.3 / 38.3 s |

vLLM:

| Users | Requests | Output tokens/s | TTFT p50 | TTFT p95 | Request time p50 | Tokens/s per request (p50) | GPU busy | Running (peak) | Waiting (peak) | KV cache (peak) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 11 | 57 | 33 ms | 34 ms | 4.5 s | 57.3 | 100 % | 1 | 0 | 0.5 % |
| 8 | 80 | 434 | 119 ms | 122 ms | 4.7 s | 55.4 | 100 % | 8 | 0 | 4.1 % |
| 32 | 260 | 1,366 | 341 ms | 434 ms | 6.0 s | 45.2 | 100 % | 32 | 0 | 16.5 % |
| 64 | 320 | 1,760 | 639 ms | 847 ms | 9.3 s | 29.3 | 100 % | 64 | 0 | 33.1 % |

Ollama:

| Users | Requests | Output tokens/s | TTFT p50 | TTFT p95 | Request time p50 | Tokens/s per request (p50) | GPU busy |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 8 | 39 | 102 ms | 104 ms | 6.5 s | 39.8 | 97 % |
| 8 | 40 | 205 | 592 ms | 2,071 ms | 9.2 s | 34.7 | 65 % |
| 32 | 64 | 377 | 1,598 ms | 3,136 ms | 22.9 s | 12.9 | 66 % |
| 64 | 64 | 442 | 2,947 ms | 2,970 ms | 38.3 s | 7.1 | 58 % |

No request failed on either server, every answer had 256 tokens in 256 chunks, and streams ended with their last
token (0 ms after it, p50).

### What the numbers say

- **Batching multiplies what one GPU produces.** From 1 to 64 users vLLM's output grew 31 times (57 to 1,760 tokens
  per second), while one answer slowed to half (57 to 29 tokens per second). To compute the next token the GPU reads
  all 18 GiB of weights from its memory, and it reads them once per step whether the step serves one request or 64.
  An A100 40 GB reads about 1,555 GB/s, which limits a single stream of this model to about 80 tokens per second;
  vLLM reached 57.
- **vLLM kept the GPU busy all the time.** With more than one user, Ollama left it idle 34 to 42 % of the time. Ollama
  batches too (39 to 442 tokens per second), but its output grew 11 times where vLLM's grew 31 times.
- **What a user waits for at 64 users:** on vLLM 0.6 s for the first token and 9.3 s for the whole answer, on Ollama
  2.9 s and 38 s.
- **vLLM never queued a request.** All of them ran at once (running = users, waiting 0), and at 64 users the KV cache
  was a third full: it had room for about three times as many answers of this length.
- **Even for one user vLLM was 1.5 times as fast** (57 against 40 tokens per second, first token 33 against 102 ms).
- **Where each fits.** Ollama is the easy way to run a model for one user on one machine, on any GPU or CPU. On a GPU
  that many clients share, vLLM got four times the tokens out of the same card. This is the reason `chat-big` uses it
  ([ADR 0008](adr/0008-serve-the-big-model-with-vllm-as-one-more-provider.md)).

### The first run and warming up

The first run, before the per-request columns existed, gave Ollama 20 tokens per second for one user while that
user's answers were written at 39.6 tokens per second, and only 2 answers ended in 50 s instead of about 7. The
numbers did not add up, so the tool gained the request time, the time after the last token and the chunk count, and
the notebook gained the timed single stream.

The second run showed the cause in that single stream: Ollama's first request after loading the model spent 18 s on
a 39-token prompt (2 tokens per second) and wrote its answer at 11 tokens per second. Every later request was
normal. vLLM does this kind of preparation while it starts (compiling the model and capturing CUDA graphs, part of
its "warmup model" step), Ollama did it on its first request, which in the first run fell into the 1-user level. In
the second run the single stream was that first request, and every row adds up: users x tokens per answer / request
time is close to the measured total.

Two runs agree within 3 % where both were valid: vLLM 1,709 and 1,760 tokens per second at 64 users, Ollama 367 and
377 at 32, 444 and 442 at 64.

## Limits

- **One kind of request:** short questions and 256-token answers. Long prompts, as in retrieval-augmented generation,
  move the work to reading the prompt and fill the KV cache much sooner.
- **AWQ and Q4_K_M are different 4-bit formats** of the same model. Only speed was compared, not answer quality.
- **Ollama's slots hold 512 tokens.** A longer conversation would not fit; vLLM gives memory out as tokens arrive, up
  to 8,192 per request.
- **Two runs on one Colab A100 40 GB.** An A100 80 GB reads memory faster (about 2,000 GB/s) and has room for a much
  larger KV cache.
- **The gateway is not in the path.** It adds 18 ms at p95 with 300 streams ([load test](load-test.md)).

## Run it yourself

Open [`colab/remote-gpu.ipynb`](../colab/remote-gpu.ipynb) in Colab on an A100 and run all cells (about 25 minutes).
Against any OpenAI-compatible server:

```bash
LOADTEST_API_KEY=the-vllm-key uv run python -m loadtest.capacity --name vllm \
  --base-url http://127.0.0.1:8702/v1 --model Qwen3-32B \
  --extra '{"chat_template_kwargs": {"enable_thinking": false}}' \
  --metrics-url http://127.0.0.1:8702/metrics --peak vllm:num_requests_running \
  --users 1 8 32 64 --json capacity-vllm.json
```
