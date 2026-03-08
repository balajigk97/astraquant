#!/bin/bash
# AstraQuant – One-time Mac mini setup
set -e

echo "╔══════════════════════════════════════╗"
echo "║  AstraQuant Setup                    ║"
echo "╚══════════════════════════════════════╝"

# Python venv
python3 -m venv .venv
source .venv/bin/activate

# Dependencies
pip install --upgrade pip
pip install -r requirements.txt

echo ""
echo "✅  Python environment ready."
echo ""

# Ollama check
if command -v ollama &>/dev/null; then
    echo "✅  Ollama found: $(ollama --version)"
    echo "   Pulling llama3 (this may take a while if not cached)…"
    ollama pull llama3
else
    echo "⚠️  Ollama not found. Install from https://ollama.com"
    echo "   After installing, run: ollama pull llama3"
    echo "   Then set llm.enabled: true in config.yaml"
fi

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║  Setup complete. Next steps:                         ║"
echo "║                                                      ║"
echo "║  1. Edit data/watchlist.csv with your tickers        ║"
echo "║  2. Run: source .venv/bin/activate                   ║"
echo "║  3. Run: python main.py --no-llm   (fast first run)  ║"
echo "║  4. Run: streamlit run ui.py       (dashboard)       ║"
echo "╚══════════════════════════════════════════════════════╝"
