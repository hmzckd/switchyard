#!/usr/bin/env bash
set -euo pipefail

VLLM_VERSION="${VLLM_VERSION:-0.35.0}"
VLLM_MODEL="${VLLM_MODEL:-Qwen/Qwen3-32B-AWQ}"
VLLM_SERVED_MODEL_NAME="${VLLM_SERVED_MODEL_NAME:-Qwen3-32B}"
VLLM_HOST="${VLLM_HOST:-127.0.0.1}"
VLLM_PORT="${VLLM_PORT:-8702}"
VLLM_MAX_MODEL_LEN="${VLLM_MAX_MODEL_LEN:-8192}"
VLLM_VENV="${VLLM_VENV:-$HOME/.vllm-env}"
VLLM_SPARE_MIB="${VLLM_SPARE_MIB:-2048}"

install() {
  uv venv --quiet --allow-existing --python 3.12 "$VLLM_VENV"
  uv pip install --quiet --python "$VLLM_VENV/bin/python" "vllm==$VLLM_VERSION"
  "$VLLM_VENV/bin/vllm" --version
}

download() {
  "$VLLM_VENV/bin/hf" download "$VLLM_MODEL" --quiet > /dev/null
}

memory_fraction() {
  nvidia-smi --id=0 --query-gpu=memory.free,memory.total --format=csv,noheader,nounits |
    awk -F', ' -v spare="$VLLM_SPARE_MIB" '{
      fraction = int((($1 - spare) / $2) * 100) / 100
      if (fraction > 0.9) fraction = 0.9
      if (fraction <= 0) { print "not enough free GPU memory" > "/dev/stderr"; exit 1 }
      printf "%.2f\n", fraction
    }'
}

serve() {
  : "${VLLM_API_KEY:?set VLLM_API_KEY, the key the gateway sends as a bearer token}"
  export VLLM_API_KEY
  local fraction
  fraction="${VLLM_GPU_MEMORY_UTILIZATION:-$(memory_fraction)}"
  exec "$VLLM_VENV/bin/vllm" serve "$VLLM_MODEL" \
    --served-model-name "$VLLM_SERVED_MODEL_NAME" \
    --host "$VLLM_HOST" \
    --port "$VLLM_PORT" \
    --max-model-len "$VLLM_MAX_MODEL_LEN" \
    --gpu-memory-utilization "$fraction"
}

case "${1:-}" in
  install) install ;;
  download) download ;;
  memory-fraction) memory_fraction ;;
  serve) serve ;;
  *)
    echo "usage: $0 install | download | memory-fraction | serve" >&2
    exit 2
    ;;
esac
