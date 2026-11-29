#!/bin/bash
set -e
cd "$(dirname "$0")"

MODEL_FILE="my-model.gguf"
MODEL_URL="https://github.com/nicatakbarov/fristguard-offline-mailroom/releases/download/v1.0.0/my-model.gguf"

if [ "$1" = "--download-model" ] && [ ! -f "$MODEL_FILE" ]; then
  echo "Downloading FristGuard Qwen3.5-2B Iter 2 (92.30%, Q8_0 GGUF, ~1.9 GB)..."
  curl -fL --progress-bar -o "$MODEL_FILE" "$MODEL_URL"
fi

# Enforce offline HuggingFace mode once local cache exists (safe for Airplane Mode demos)
if [ -d "$HOME/.cache/huggingface/hub" ]; then
  export HF_HUB_OFFLINE=1
  export TRANSFORMERS_OFFLINE=1
fi

pkill -9 -f llama-server 2>/dev/null || true
pkill -9 -f uvicorn 2>/dev/null || true
sleep 1

SLM_PID=""
cleanup() {
  if [ -n "$SLM_PID" ]; then
    kill "$SLM_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if [ -f "$MODEL_FILE" ] && command -v llama-server >/dev/null 2>&1; then
  echo "1/2: Fine-tuned SLM (port 8080, 2 parallel Metal slots) starting..."
  llama-server -m "$MODEL_FILE" -c 4096 -np 2 --jinja --port 8080 --chat-template-kwargs '{"enable_thinking": false}' > b2b-app/llama.log 2>&1 &
  SLM_PID=$!
  for _ in $(seq 1 20); do
    if curl -sf http://127.0.0.1:8080/health >/dev/null 2>&1; then
      echo "✅ SLM (:8080) READY!"
      break
    fi
    sleep 1
  done
else
  echo "1/2: '$MODEL_FILE' or llama-server not found — starting in Offline Fallback mode."
  echo "     Tip: run './start.sh --download-model' to fetch the fine-tuned 92.30% GGUF model."
fi

# Auto-detect uvicorn across .venv312, .venv, or PATH
if [ -x ".venv312/bin/uvicorn" ]; then
  UVICORN_BIN=".venv312/bin/uvicorn"
elif [ -x ".venv/bin/uvicorn" ]; then
  UVICORN_BIN=".venv/bin/uvicorn"
elif command -v uvicorn >/dev/null 2>&1; then
  UVICORN_BIN="$(command -v uvicorn)"
else
  echo "❌ uvicorn not found. Run: python3 -m venv .venv312 && .venv312/bin/pip install -r b2b-app/requirements.txt"
  exit 1
fi

echo "2/2: Web App (:8000) starting -> http://127.0.0.1:8000"
"$UVICORN_BIN" --app-dir b2b-app server:app --host 0.0.0.0 --port 8000
