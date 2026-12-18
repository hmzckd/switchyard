# 8. Serve the big model with vLLM as one more provider

Date: 2026-12-18

## Status

Accepted

## Context

Every model so far runs in Ollama on one machine for one user at a time. A company that hosts its own models puts a
model server on a GPU machine and lets many clients share it. The gateway should be able to send an alias to such a
server, and fall back when the machine goes away, without any code that knows about it.

The test machine is a Colab A100, 40 GB or 80 GB depending on what Colab assigns, and the whole demo (gateway,
PostgreSQL, Redis, Ollama and the model server) runs on that one machine for the length of one session.

Options for the model server:

- **Ollama (llama.cpp)** is what the project already uses. It is built for one machine and a few users: easy to
  install, any GPU or CPU, quantized GGUF files.
- **vLLM** schedules many requests into one batch on the GPU at every step (continuous batching) and keeps the
  attention memory of running requests in fixed-size pages (PagedAttention). It serves the OpenAI API, checks a
  bearer key, exports Prometheus metrics and loads AWQ, GPTQ and FP8 checkpoints.
- **SGLang** has the same feature set and is strong when many requests share a long prefix. It would fit as well.
- **Text Generation Inference** has been in maintenance mode since its maintainers moved to recommending vLLM and
  SGLang.

## Decision

1. **vLLM 0.35 serves `Qwen/Qwen3-32B-AWQ`** under the name `Qwen3-32B`, the larger sibling of `qwen3:8b`, so a
   fallback answer keeps the same style. `colab/serve-vllm.sh` installs it into its own environment (vLLM pins its
   own PyTorch), downloads the model and starts the server.
2. **4-bit AWQ weights.** The 16-bit weights take about 65 GB and do not fit on a 40 GB card at all. FP8 needs about
   33 GB, and the A100 has no FP8 arithmetic. AWQ needs about 19 GB and runs on fast Marlin kernels on the A100, which
   leaves room for the KV cache and for `qwen3:8b` on both card sizes.
3. **To the gateway it is configuration.** `config/models.yaml` gains a `vllm` provider (address and key from
   `SWITCHYARD_VLLM_URL` and `SWITCHYARD_VLLM_API_KEY`) and a `chat-big` alias: vLLM first, Ollama `qwen3:8b` second.
   No gateway code changed. The alias turns Qwen3's thinking off per request with
   `chat_template_kwargs: {enable_thinking: false}`, the way `chat-smart` sends `reasoning_effort: "none"` to Ollama.
4. **A key in front of the server.** vLLM reads it from `VLLM_API_KEY`, so it is not visible in the process list,
   and refuses `/v1` requests without it. Its `/health` and `/metrics` stay open.
5. **vLLM takes only the GPU memory that is free.** With Ollama on the same card, the script sets
   `--gpu-memory-utilization` from the free memory minus 2 GB when vLLM starts, so neither server runs the other out
   of memory. Ollama loads its model first and its context is fixed at 8,192 tokens.
6. **No tunnel.** The plan was to reach the GPU through a tunnel from a laptop. Everything runs on the Colab machine
   instead, which also keeps the session within Colab's terms: an interactive notebook, not a public service.

## Consequences

- `colab/remote-gpu.ipynb` ran the demo on an A100 40 GB in 10.4 minutes. Ollama with `qwen3:8b` took 6.3 GB, so
  vLLM's share was 0.77: 18.2 GiB of weights and 10.5 GiB of KV cache, room for 38,400 tokens. Starting vLLM took
  151 s the first time and 69 s after a kill, because the compiled model is kept on disk. With `USE_GPU = False` the
  fake provider stands in for vLLM and Ollama, and the same cells run on a CPU.
- When vLLM disappears, its port refuses connections and `chat-big` moves to `qwen3:8b` within milliseconds; after
  five failures the breaker skips vLLM until it is back (ADR 0004). A stream that is cut after its first token ends
  with an error event, as for any provider. On a separate machine a vanished host stays silent instead, and the 2 s
  connect timeout decides.
- One request at a time, the 32B model answers more slowly than the 8B one (58 against 127 tokens per second). Its
  advantage is the number of requests the GPU serves at once. The [GPU load test](../gpu-load-test.md) gave the same
  model in 4 bits to vLLM and to Ollama on the same A100: with 64 users vLLM produced 1,760 tokens per second against
  Ollama's 442, kept the GPU busy all the time (Ollama 58 %) and answered the first token in 0.6 s against 2.9 s.
  Even for one user it was 1.5 times as fast.
- The reference cost of `Qwen3-32B` uses a hosted price for the same model. The real cost of a GPU you run yourself
  is its time, whether it serves one request or a hundred.
- vLLM sends its own metrics (`vllm:` prefix: running requests, KV cache use, tokens). The Grafana dashboard does not
  show them yet.
