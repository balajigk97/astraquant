#!/bin/bash
# AstraQuant – External monitor launcher
# Uses Cloudflare Tunnel — no account needed, no SSL issues, no interstitial
#
# Usage:
#   ./monitor.sh            # start everything (safe to re-run)
#   ./monitor.sh --stop     # stop everything
#   ./monitor.sh --url      # print the current public URL

PORT=8501
DIR="$(cd "$(dirname "$0")" && pwd)"
URL_FILE="/tmp/astraquant_url.txt"

# ── --url flag ────────────────────────────────────────────────────────────────
if [ "$1" == "--url" ]; then
    if [ -f "$URL_FILE" ]; then
        echo "AstraQuant dashboard: $(cat $URL_FILE)"
    else
        echo "Tunnel not running. Start with: ./monitor.sh"
    fi
    exit 0
fi

# ── --stop flag ───────────────────────────────────────────────────────────────
if [ "$1" == "--stop" ]; then
    echo "Stopping AstraQuant services..."
    if [ -f /tmp/streamlit.pid ]; then
        kill "$(cat /tmp/streamlit.pid)" 2>/dev/null || true
        rm -f /tmp/streamlit.pid
        echo "  ✅ Streamlit stopped."
    fi
    if [ -f /tmp/cloudflared.pid ]; then
        kill "$(cat /tmp/cloudflared.pid)" 2>/dev/null || true
        rm -f /tmp/cloudflared.pid
        echo "  ✅ Tunnel stopped."
    fi
    rm -f "$URL_FILE"
    exit 0
fi

# ── Check cloudflared is installed ───────────────────────────────────────────
if ! command -v cloudflared &>/dev/null; then
    echo "❌  cloudflared not found."
    echo "   Install: brew install cloudflared"
    exit 1
fi

# ── Start Streamlit ───────────────────────────────────────────────────────────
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
    echo "✅  Streamlit started."
fi

# ── Start Cloudflare Tunnel ───────────────────────────────────────────────────
if pgrep -f "cloudflared tunnel" > /dev/null 2>&1; then
    echo "✅  Tunnel already running."
    PUBLIC_URL=$(cat "$URL_FILE" 2>/dev/null || echo "unknown — check /tmp/cloudflared.log")
else
    echo "▶  Starting Cloudflare tunnel..."
    rm -f "$URL_FILE"
    nohup cloudflared tunnel --url http://localhost:$PORT \
        > /tmp/cloudflared.log 2>&1 &
    echo $! > /tmp/cloudflared.pid

    # Wait for URL to appear in log (up to 15 seconds)
    for i in $(seq 1 15); do
        PUBLIC_URL=$(grep -o 'https://[a-zA-Z0-9._-]*\.trycloudflare\.com' /tmp/cloudflared.log 2>/dev/null | tail -1)
        [ -n "$PUBLIC_URL" ] && break
        sleep 1
    done

    if [ -n "$PUBLIC_URL" ]; then
        echo "$PUBLIC_URL" > "$URL_FILE"
        echo "✅  Tunnel started."
    else
        PUBLIC_URL="Check /tmp/cloudflared.log for the URL"
    fi
fi

echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║  AstraQuant – External Access                                ║"
echo "║                                                              ║"
printf  "║  %-62s║\n" "  $PUBLIC_URL"
echo "║                                                              ║"
echo "║  Both services run in background — close terminal safely.   ║"
echo "║                                                              ║"
echo "║  Next time, get URL with:  ./monitor.sh --url               ║"
echo "║  To stop:                  ./monitor.sh --stop              ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""
