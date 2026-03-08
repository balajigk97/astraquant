#!/bin/bash
# AstraQuant – External monitor launcher
# Starts ngrok tunnel so you can access the dashboard from any browser/phone
#
# Prerequisites:
#   1. Install ngrok: brew install ngrok
#   2. Sign up free at https://ngrok.com and get your auth token
#   3. Run once: ngrok config add-authtoken <your_token>
#
# Usage:
#   ./monitor.sh            # start tunnel (prints public URL)
#   ./monitor.sh --qr       # print QR code for mobile

set -e

PORT=8501

# Check Streamlit is running
if ! lsof -i :$PORT -sTCP:LISTEN -t > /dev/null 2>&1; then
    echo "⚠️  Streamlit not running on port $PORT — starting it..."
    cd "$(dirname "$0")"
    source .venv/bin/activate
    nohup streamlit run ui.py --server.headless true --server.port $PORT > /tmp/streamlit.log 2>&1 &
    sleep 4
    echo "✅  Streamlit started."
fi

# Check ngrok is installed
if ! command -v ngrok &>/dev/null; then
    echo "❌  ngrok not found."
    echo "   Install: brew install ngrok"
    echo "   Sign up: https://ngrok.com  (free tier is enough)"
    echo "   Auth:    ngrok config add-authtoken <your_token>"
    exit 1
fi

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║  AstraQuant – External Access via ngrok              ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""
echo "  Starting tunnel on port $PORT ..."
echo "  The public URL will appear below."
echo "  Share it with yourself or open on your phone."
echo "  Press Ctrl+C to stop."
echo ""

if [ "$1" == "--qr" ]; then
    # Print QR code if qrencode is available
    URL=$(ngrok http $PORT --log=stdout 2>/dev/null | grep -o "https://[^\"]*ngrok[^\"]*" | head -1)
    if command -v qrencode &>/dev/null; then
        qrencode -t ANSI "$URL"
    fi
fi

ngrok http $PORT
