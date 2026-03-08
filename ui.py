"""
AstraQuant – Streamlit Dashboard
Run: streamlit run ui.py
"""
from __future__ import annotations

import glob
import json
import os

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# ── Config ─────────────────────────────────────────────────────────────────────
ALLOC_DIR  = "outputs/allocations"
REPORT_DIR = "outputs/reports"
LOG_DIR    = "outputs/logs"
TRADE_DIR  = "outputs/trades"

st.set_page_config(
    page_title="AstraQuant",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_data(ttl=60)
def load_latest_alloc() -> dict | None:
    files = sorted(glob.glob(os.path.join(ALLOC_DIR, "alloc_*.json")), reverse=True)
    if not files:
        return None
    with open(files[0]) as f:
        return json.load(f)


@st.cache_data(ttl=60)
def load_all_runs() -> list[dict]:
    files = sorted(glob.glob(os.path.join(LOG_DIR, "run_*.json")), reverse=True)
    runs = []
    for fp in files[:20]:
        try:
            with open(fp) as f:
                runs.append(json.load(f))
        except Exception:
            pass
    return runs


@st.cache_data(ttl=30)
def load_trade_log() -> list[dict]:
    """Load all trade log entries across all daily files (most recent first)."""
    files = sorted(glob.glob(os.path.join(TRADE_DIR, "trades_*.json")), reverse=True)
    trades = []
    for fp in files[:7]:   # last 7 days
        try:
            with open(fp) as f:
                trades.extend(json.load(f))
        except Exception:
            pass
    return list(reversed(trades))  # oldest-first → newest-first


# ── Sidebar ────────────────────────────────────────────────────────────────────
st.sidebar.image("https://via.placeholder.com/250x60/1a1a2e/00d4ff?text=AstraQuant", use_container_width=True)
st.sidebar.markdown("### Institutional Portfolio Intelligence")
st.sidebar.markdown("---")
page = st.sidebar.radio(
    "Navigate",
    ["📊 Portfolio", "📈 Live Positions", "📋 Runs History", "⚙️ Run Agent", "ℹ️ About"],
)

# ── Portfolio Page ─────────────────────────────────────────────────────────────
if page == "📊 Portfolio":
    st.title("📊 Portfolio Overview")

    data = load_latest_alloc()
    if data is None:
        st.warning("No allocation found. Run `python main.py` first.")
        st.stop()

    rg = data.get("risk_gate", {})
    gate_ok = rg.get("pass", False)

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Positions", data.get("selected_count", 0))
    col2.metric("Cash Buffer", f"{data.get('cash_weight', 0):.2%}")
    col3.metric("Universe", data.get("universe_count", 0))
    col4.metric("Risk Gate", "✅ PASS" if gate_ok else "❌ FAIL")

    if not gate_ok:
        st.error("**Risk Gate Failed** – Do not execute trades until resolved.")
        for r in rg.get("fail_reasons", []):
            st.error(f"• {r}")

    st.markdown("---")

    weights = data.get("weights", {})
    meta = data.get("position_meta", {})

    st.subheader("Allocations")
    rows = []
    for tk, w in weights.items():
        m = meta.get(tk, {})
        rows.append({
            "Ticker": tk,
            "Sector": m.get("sector") or "—",
            "Weight": f"{w:.2%}",
            "Conviction": f"{m.get('conviction', '—')}/10",
            "AlphaScore": round(m.get("alpha_score", 0), 3),
            "Vol (ann)": f"{m.get('vol_ann', 0):.2%}",
            "Max DD": f"{m.get('max_dd', 0):.2%}",
            "P/E": m.get("pe") or "—",
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    col_l, col_r = st.columns(2)
    with col_l:
        st.subheader("Weight Distribution")
        fig = px.pie(
            names=list(weights.keys()) + ["CASH"],
            values=list(weights.values()) + [data.get("cash_weight", 0)],
            hole=0.4,
        )
        fig.update_layout(margin=dict(t=10, b=10, l=10, r=10))
        st.plotly_chart(fig, use_container_width=True)

    with col_r:
        st.subheader("Sector Exposure")
        sec = rg.get("sector_exposure", {})
        if sec:
            fig2 = px.bar(
                x=list(sec.values()),
                y=list(sec.keys()),
                orientation="h",
                labels={"x": "Weight", "y": "Sector"},
                color=list(sec.values()),
                color_continuous_scale="Blues",
            )
            fig2.update_layout(margin=dict(t=10, b=10, l=10, r=10), showlegend=False)
            st.plotly_chart(fig2, use_container_width=True)

    if rg.get("warnings"):
        with st.expander("⚠️ Risk Warnings"):
            for w in rg["warnings"]:
                st.warning(w)

# ── Live Positions Page ─────────────────────────────────────────────────────────
elif page == "📈 Live Positions":
    st.title("📈 Live Robinhood Positions")

    st.info(
        "This page shows your live Robinhood portfolio vs. AstraQuant's latest recommendations. "
        "To start the auto-trader run: `python trader.py` (paper) or `python trader.py --live` (real orders)."
    )

    # Load latest allocation for comparison
    allocation = load_latest_alloc()
    recommended = set(allocation.get("weights", {}).keys()) if allocation else set()
    target_weights = allocation.get("weights", {}) if allocation else {}

    # ── Live positions from Robinhood (if robin-stocks is available) ────────────
    st.subheader("Current Robinhood Holdings")
    try:
        from dotenv import load_dotenv
        load_dotenv()
        import robin_stocks.robinhood as rh_lib

        username = os.getenv("ROBINHOOD_USERNAME", "")
        password = os.getenv("ROBINHOOD_PASSWORD", "")

        if not username or not password:
            st.warning(
                "Robinhood credentials not found.\n\n"
                "1. Copy `.env.example` → `.env`\n"
                "2. Fill in your `ROBINHOOD_USERNAME` and `ROBINHOOD_PASSWORD`\n"
                "3. Restart the dashboard"
            )
        else:
            from app.broker.robinhood import get_positions, get_buying_power, get_portfolio_value

            # Try silent login (uses cached session token if available)
            try:
                rh_lib.login(username=username, password=password,
                              expiresIn=86400 * 7, store_session=True)
            except Exception:
                pass

            buying_power = get_buying_power()
            portfolio_value = get_portfolio_value()

            kc1, kc2, kc3 = st.columns(3)
            kc1.metric("Buying Power",    f"${buying_power:,.2f}")
            kc2.metric("Portfolio Value", f"${portfolio_value:,.2f}")
            kc3.metric("Total Capital",   f"${buying_power + portfolio_value:,.2f}")

            positions = get_positions()

            if not positions:
                st.info("No open positions in your Robinhood account.")
            else:
                rows = []
                for p in positions:
                    sym = p["symbol"]
                    pnl = p["pnl_pct"]
                    tw  = target_weights.get(sym, 0.0)
                    signal = "✅ Hold" if sym in recommended else "🔴 Exit (dropped)"
                    rows.append({
                        "Symbol":         sym,
                        "Qty":            round(p["quantity"], 4),
                        "Avg Cost":       f"${p['avg_cost']:.2f}",
                        "Current Price":  f"${p['current_price']:.2f}",
                        "Market Value":   f"${p['market_value']:,.2f}",
                        "P&L":            f"{pnl:+.1%}",
                        "Target Weight":  f"{tw:.2%}" if tw else "—",
                        "Signal":         signal,
                    })

                df = pd.DataFrame(rows)
                st.dataframe(df, use_container_width=True, hide_index=True)

                # P&L bar chart
                st.subheader("P&L by Position")
                pnls = [p["pnl_pct"] * 100 for p in positions]
                syms = [p["symbol"] for p in positions]
                colors = ["green" if v >= 0 else "red" for v in pnls]
                fig = go.Figure(go.Bar(x=syms, y=pnls, marker_color=colors))
                fig.update_layout(
                    yaxis_title="P&L (%)",
                    xaxis_title="Symbol",
                    margin=dict(t=10, b=10),
                    shapes=[
                        dict(type="line", x0=-0.5, x1=len(syms) - 0.5,
                             y0=12, y1=12, line=dict(color="gold", dash="dash", width=1.5)),
                        dict(type="line", x0=-0.5, x1=len(syms) - 0.5,
                             y0=-7, y1=-7, line=dict(color="red", dash="dash", width=1.5)),
                    ],
                    annotations=[
                        dict(x=len(syms) - 1, y=12, text="Profit target (12%)",
                             showarrow=False, font=dict(color="gold"), xanchor="right"),
                        dict(x=len(syms) - 1, y=-7, text="Stop-loss (-7%)",
                             showarrow=False, font=dict(color="red"), xanchor="right"),
                    ],
                )
                st.plotly_chart(fig, use_container_width=True)

    except ImportError:
        st.warning(
            "robin-stocks not installed. Run:\n```\npip install robin-stocks python-dotenv pytz\n```\n"
            "Then restart the dashboard."
        )

    # ── Trade log ──────────────────────────────────────────────────────────────
    st.markdown("---")
    st.subheader("Trade Log (last 7 days)")
    trades = load_trade_log()
    if not trades:
        st.info("No trades logged yet. The trader daemon writes here when it runs.")
    else:
        rows = []
        for t in reversed(trades):   # most recent first
            order = t.get("order", {})
            rows.append({
                "Time (UTC)":  t.get("timestamp_utc", "")[:19],
                "Action":      t.get("action"),
                "Symbol":      t.get("symbol"),
                "Mode":        "PAPER" if t.get("dry_run") else "LIVE",
                "P&L":         f"{t['pnl_pct']:+.1%}" if "pnl_pct" in t else "—",
                "$":           f"${t['dollars']:.2f}" if "dollars" in t else "—",
                "Reason":      t.get("reason") or t.get("news_sentiment", "—"),
                "Order":       order.get("status", "—"),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    # ── Trigger a trading cycle from UI ────────────────────────────────────────
    st.markdown("---")
    st.subheader("Manual Trading Cycle")
    col_a, col_b = st.columns(2)
    with col_a:
        live_mode = st.checkbox("Enable LIVE trading (real orders)", value=False)
    with col_b:
        st.caption("Leave unchecked for paper/simulation mode.")

    if st.button("▶️ Run One Trading Cycle", type="primary"):
        import subprocess, sys
        cmd = [sys.executable, "trader.py", "--once"]
        if live_mode:
            cmd.append("--live")
        with st.spinner("Running trading cycle…"):
            result = subprocess.run(cmd, capture_output=True, text=True, cwd=os.getcwd())
        if result.returncode == 0:
            st.success("Cycle complete!")
            st.cache_data.clear()
        else:
            st.error("Cycle failed — check output below.")
        with st.expander("Output"):
            st.code(result.stdout + result.stderr)

# ── Runs History ───────────────────────────────────────────────────────────────
elif page == "📋 Runs History":
    st.title("📋 Runs History")
    runs = load_all_runs()
    if not runs:
        st.info("No runs yet. Execute `python main.py` to generate data.")
    else:
        rows = []
        for r in runs:
            rows.append({
                "Run ID":       r.get("run_id"),
                "Created (UTC)": r.get("created_utc", "")[:19],
                "Positions":    r.get("positions"),
                "Cash":         f"{r.get('cash_weight', 0):.2%}",
                "Risk Gate":    "✅" if r.get("risk_pass") else "❌",
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        st.subheader("Latest Report")
        reports = sorted(glob.glob(os.path.join(REPORT_DIR, "report_*.md")), reverse=True)
        if reports:
            with open(reports[0]) as f:
                st.markdown(f.read())

# ── Run Agent ──────────────────────────────────────────────────────────────────
elif page == "⚙️ Run Agent":
    st.title("⚙️ Run Agent")
    st.info("Trigger a new portfolio analysis run from the UI.")

    col1, col2 = st.columns(2)
    with col1:
        refresh = st.checkbox("Force cache refresh", value=False)
        no_llm = st.checkbox("Disable LLM narratives", value=False)
    with col2:
        custom_tickers = st.text_input("Custom tickers (comma-separated, leave blank for full universe)", "")

    if st.button("🚀 Run AstraQuant", type="primary"):
        import subprocess, sys
        cmd = [sys.executable, "main.py"]
        if refresh:
            cmd.append("--refresh")
        if no_llm:
            cmd.append("--no-llm")
        if custom_tickers.strip():
            tickers = [t.strip().upper() for t in custom_tickers.split(",") if t.strip()]
            cmd += ["--tickers"] + tickers
        with st.spinner("Running agent… (this may take several minutes for full S&P 500)"):
            result = subprocess.run(cmd, capture_output=True, text=True, cwd=os.getcwd())
        if result.returncode == 0:
            st.success("Run completed!")
            st.cache_data.clear()
        else:
            st.error("Run failed.")
        with st.expander("Output"):
            st.code(result.stdout + result.stderr)

# ── About ──────────────────────────────────────────────────────────────────────
elif page == "ℹ️ About":
    st.title("ℹ️ About AstraQuant")
    st.markdown("""
## AstraQuant – Institutional Portfolio Intelligence Agent

Built with 100% free, open-source tools.

### Architecture
| Layer | Tool |
|---|---|
| LLM | Ollama (Llama 3 / Mistral / DeepSeek) |
| Market Data | yfinance (Yahoo Finance) |
| Broker | Robinhood via robin-stocks |
| Optimiser | scipy (SLSQP) |
| Signals | pandas + numpy |
| UI | Streamlit |

### Agent Design
- **Research Agent** – company thesis, moat analysis
- **Valuation Agent** – intrinsic value, margin of safety
- **Risk Agent** – stop-loss, take-profit, risk triggers
- **PM Agent** – final portfolio decision memo
- **Trader Daemon** – autonomous buy/sell execution via Robinhood

### Trading Logic
1. Every 30 min during market hours, the daemon checks all open positions
2. **Sell signals**: profit ≥ 12% → take profit | loss ≥ 7% → stop-loss | dropped from model + news not positive → rebalance
3. **Buy signals**: AstraQuant-recommended tickers not yet held, sized by target weight, gated by news sentiment
4. All trades logged to `outputs/trades/`

### Disclaimer
This system provides **educational analysis only**.
You retain full responsibility for all investment decisions.
Paper-trading mode is the default — set `paper_trading: false` in `config.yaml` to enable real orders.
""")
