#!/bin/bash
cd "$(dirname "$0")"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
pkill -9 -f llama-server 2>/dev/null || true
pkill -9 -f uvicorn 2>/dev/null || true
sleep 1

echo "1/2: Fine-tuned SLM (port 8080, 2 paralel Metal slot) basladilir..."
llama-server -m my-model.gguf -c 4096 -np 2 --jinja --port 8080 --chat-template-kwargs '{"enable_thinking": false}' > b2b-app/llama.log 2>&1 &
SLM_PID=$!
trap "kill $SLM_PID 2>/dev/null" EXIT

for i in $(seq 1 20); do
  if curl -s http://127.0.0.1:8080/health >/dev/null 2>&1; then
    echo "✅ SLM (8080) HAZIRDIR!"
    break
  fi
  sleep 1
done

echo "2/2: Web App (port 8000) acilir -> http://127.0.0.1:8000"
.venv312/bin/uvicorn --app-dir b2b-app server:app --host 0.0.0.0 --port 8000
