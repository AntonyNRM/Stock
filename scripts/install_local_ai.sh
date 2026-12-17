#!/bin/bash
# Installs the local AI engine (no API credit needed):   ./scripts/install_local_ai.sh
#   1. Ollama LLMs: gemma3:4b (main) and llama3.2:3b (second opinion)
#   2. Python models: FinBERT (news) and Chronos-Bolt (price forecast), about 2 GB with PyTorch
set -e
cd "$(dirname "$0")/.."
if ! command -v ollama >/dev/null; then
  echo "Ollama is not installed. Installing with Homebrew ..."
  brew install --cask ollama
fi
open -a Ollama 2>/dev/null || true
sleep 3
for m in gemma3:4b llama3.2:3b; do
  echo "Pulling $m ..."
  ollama pull "$m"
done
echo "Installing PyTorch, transformers and Chronos into .venv ..."
.venv/bin/pip install -q -r requirements-local.txt
echo "Downloading FinBERT and Chronos-Bolt (first time only) ..."
.venv/bin/python - <<'PY'
from transformers import pipeline
pipeline("text-classification", model="ProsusAI/finbert")
import torch
from chronos import BaseChronosPipeline
p = BaseChronosPipeline.from_pretrained("amazon/chronos-bolt-small", device_map="cpu", torch_dtype=torch.float32)
q, m = p.predict_quantiles(torch.arange(60, dtype=torch.float32), prediction_length=12, quantile_levels=[0.1, 0.5, 0.9])
print("Chronos OK, forecast shape", tuple(q.shape))
PY
echo "Building trader-gemma (gemma3:4b with this app's rules, features and your track record) ..."
.venv/bin/python scripts/build_trader_model.py || true
echo "Done. In the dashboard top bar choose: Engine: Local (on this Mac). Ask questions in the Ask AI tab."
