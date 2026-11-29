#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"

MODEL_FILE="my-model.gguf"
MODEL_URL="https://github.com/nicatakbarov/fristguard-offline-mailroom/releases/download/v1.0.0/my-model.gguf"
MODEL_SHA256="e19b60eba9c29027c8a8e619a2885be74ab57a8d80988b226e0535f08c15132d"
BIND_HOST="${FG_HOST:-127.0.0.1}"
BIND_PORT="${FG_PORT:-8000}"

verify_sha256() {
  local file="$1"
  local expected="$2"
  local actual=""
  if command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "$file" | awk '{print $1}')"
  elif command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$file" | awk '{print $1}')"
  else
    echo "❌ Neither shasum nor sha256sum found to verify model integrity."
    return 1
  fi
  if [ "$actual" != "$expected" ]; then
    echo "❌ SHA-256 verification failed for $file!"
    echo "   Expected: $expected"
    echo "   Actual:   $actual"
    return 1
  fi
  echo "✅ SHA-256 verified for $file"
}

if [ "${1:-}" = "--download-model" ] && [ ! -f "$MODEL_FILE" ]; then
  echo "Downloading FristGuard Qwen3.5-2B Iter 2 (92.30%, Q8_0 GGUF, ~1.9 GB)..."
  TMP_MODEL="${MODEL_FILE}.tmp.$$"
  trap 'rm -f "$TMP_MODEL"' ERR INT TERM
  curl --proto '=https' --tlsv1.2 -fL --progress-bar -o "$TMP_MODEL" "$MODEL_URL"
  verify_sha256 "$TMP_MODEL" "$MODEL_SHA256"
  mv "$TMP_MODEL" "$MODEL_FILE"
  chmod 600 "$MODEL_FILE"
fi

# Enforce strict owner-only permissions on local credentials, keys, and vault files
for secret_file in ".env" "b2b-app/.env" "b2b-app/.vault.key" "b2b-app/.bootstrap_credentials.txt" "b2b-app/mailroom.db" "b2b-app/audit_events.jsonl"; do
  if [ -f "$secret_file" ]; then
    chmod 600 "$secret_file"
  fi
done
mkdir -p b2b-app/uploads
chmod 700 b2b-app/uploads

# Enforce offline HuggingFace mode once local cache exists (safe for Airplane Mode demos)
if [ -d "$HOME/.cache/huggingface/hub" ]; then
  export HF_HUB_OFFLINE=1
  export TRANSFORMERS_OFFLINE=1
fi

pkill -f "llama-server.*--port 8080" 2>/dev/null || true
pkill -f "uvicorn.*server:app.*--port ${BIND_PORT}" 2>/dev/null || true
sleep 1

SLM_PID=""
cleanup() {
  if [ -n "$SLM_PID" ]; then
    kill "$SLM_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if [ -f "$MODEL_FILE" ] && command -v llama-server >/dev/null 2>&1; then
  echo "1/2: Fine-tuned SLM (127.0.0.1:8080, 2 parallel Metal slots) starting..."
  llama-server -m "$MODEL_FILE" --host 127.0.0.1 --port 8080 -c 4096 -np 2 --jinja --chat-template-kwargs '{"enable_thinking": false}' > b2b-app/llama.log 2>&1 &
  SLM_PID=$!
  chmod 600 b2b-app/llama.log 2>/dev/null || true
  for _ in $(seq 1 20); do
    if curl -sf http://127.0.0.1:8080/health >/dev/null 2>&1; then
      echo "✅ SLM (127.0.0.1:8080) READY!"
      break
    fi
    sleep 1
  done
else
  echo "1/2: '$MODEL_FILE' or llama-server not found — starting in Offline Fallback mode."
  echo "     Tip: run './start.sh --download-model' to fetch the verified 92.30% GGUF model."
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

echo "2/2: Web App starting -> http://${BIND_HOST}:${BIND_PORT} (loopback-protected)"
if [ -f "b2b-app/.bootstrap_credentials.txt" ]; then
  echo "     First-run login credentials: b2b-app/.bootstrap_credentials.txt"
elif [ ! -f "b2b-app/mailroom.db" ]; then
  echo "     First run detected — unique local passwords will be written to b2b-app/.bootstrap_credentials.txt (chmod 600)"
fi
"$UVICORN_BIN" --app-dir b2b-app server:app --host "$BIND_HOST" --port "$BIND_PORT"
