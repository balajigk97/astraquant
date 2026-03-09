#!/bin/bash
# AstraQuant – External monitor launcher
# Starts ngrok tunnel so you can access the dashboard from any browser/phone
#
# Your permanent dashboard URL (never changes):
#   https://nonpersuadable-dylan-unsavorily.ngrok-free.dev
#
# Prerequisites:
#   1. Install ngrok: brew install ngrok
#   2. Run once: ngrok config add-authtoken <your_token>
#
# Usage:
#   ./monitor.sh            # start tunnel

PORT=8501
DOMAIN="nonpersuadable-dylan-unsavorily.ngrok-free.dev"
DIR="$(cd "$(dirname "$0")" && pwd)"

# Check ngrok is installed
if ! command -v ngrok &>/dev/null; then
    echo "❌  ngrok not found."
    echo "   Install: brew install ngrok"
    echo "   Auth:    ngrok config add-authtoken <your_token>"
    exit 1
fi

# Start Streamlit in background (persists after terminal closes)
if lsof -i :$PORT -sTCP:LISTEN -t > /dev/null 2>&1; then
    echo "✅  Streamlit already running on port $PORT."
else
    echo "▶  Starting Streamlit..."
    cd "$DIR"
    source .venv/bin/activate
    nohup streamlit run ui.py --server.headless true --server.port $PORT \
        > /tmp/streamlit.log 2>&1 &
    echo $! > /tmp/streamlit.pid
    sleep 4
    echo "✅  Streamlit started (PID $(cat /tmp/streamlit.pid))."
fi

# Start ngrok in background (persists after terminal closes)
if pgrep -f "ngrok http --domain=$DOMAIN" > /dev/null 2>&1; then
    echo "✅  ngrok tunnel already running."
else
    echo "▶  Starting ngrok tunnel..."
    nohup ngrok http --domain=$DOMAIN $PORT \
        > /tmp/ngrok.log 2>&1 &
    echo $! > /tmp/ngrok.pid
    sleep 3
    echo "✅  ngrok started (PID $(cat /tmp/ngrok.pid))."
fi

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║  AstraQuant – External Access                        ║"
echo "║                                                      ║"
echo "║  https://nonpersuadable-dylan-unsavorily             ║"
echo "║            .ngrok-free.dev                           ║"
echo "║                                                      ║"
echo "║  Both services run in the background.                ║"
echo "║  Close this terminal — they will keep running.       ║"
echo "║                                                      ║"
echo "║  To stop:  ./monitor.sh --stop                       ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

# Handle --stop flag
if [ "$1" == "--stop" ]; then
    echo "Stopping Streamlit and ngrok..."
    [ -f /tmp/streamlit.pid ] && kill "$(cat /tmp/streamlit.pid)" 2>/dev/null && rm /tmp/streamlit.pid && echo "✅  Streamlit stopped."
    [ -f /tmp/ngrok.pid ]     && kill "$(cat /tmp/ngrok.pid)"     2>/dev/null && rm /tmp/ngrok.pid     && echo "✅  ngrok stopped."
    exit 0
fi
