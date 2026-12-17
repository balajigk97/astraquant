"""
AstraQuant – Multi-user Streamlit Dashboard
"""
from __future__ import annotations

import glob, json, os, re, subprocess, sys
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from app.auth.db import (
    authenticate, count_users, create_user, get_settings, save_settings,
    save_broker_creds, load_broker_creds, list_connected_brokers,
    delete_broker_creds,
)
from app.broker.registry import BROKERS, get_broker_instance

# ── Page config ────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="AstraQuant",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

ALLOC_DIR  = "outputs/allocations"
REPORT_DIR = "outputs/reports"
LOG_DIR    = "outputs/logs"
TRADE_DIR  = "outputs/trades"

# ── Session helpers ────────────────────────────────────────────────────────────

def is_logged_in() -> bool:
    return bool(st.session_state.get("user_id"))


def current_user() -> dict:
    return st.session_state.get("user", {})


def do_logout():
    for k in ["user_id", "user", "page_after_login"]:
        st.session_state.pop(k, None)
    st.rerun()


# ── Auth pages ─────────────────────────────────────────────────────────────────

def page_login():
    st.markdown(
        "<h1 style='text-align:center;'>📊 AstraQuant</h1>"
        "<p style='text-align:center; color:#888;'>Institutional Portfolio Intelligence</p>",
        unsafe_allow_html=True,
    )
    st.markdown("---")

    tab_login, tab_register = st.tabs(["Sign In", "Create Account"])

    with tab_login:
        with st.form("login_form"):
            email    = st.text_input("Email")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign In", use_container_width=True, type="primary")
        if submitted:
            user = authenticate(email, password)
            if user:
                st.session_state["user_id"] = user["id"]
                st.session_state["user"]    = user
                st.rerun()
            else:
                st.error("Invalid email or password.")

    with tab_register:
        allow_signup = count_users() == 0 or os.getenv("ASTRAQUANT_ALLOW_SIGNUP", "").lower() == "true"
        if not allow_signup:
            st.info(
                "Account registration is locked because an administrator account already exists. "
                "Set `ASTRAQUANT_ALLOW_SIGNUP=true` in `.env` to enable new signups."
            )
        else:
            with st.form("register_form"):
                name      = st.text_input("Full Name")
                email_r   = st.text_input("Email", key="reg_email")
                pw1       = st.text_input("Password", type="password", key="reg_pw1")
                pw2       = st.text_input("Confirm Password", type="password", key="reg_pw2")
                submitted_r = st.form_submit_button("Create Account", use_container_width=True, type="primary")
            if submitted_r:
                if not name or not email_r or not pw1:
                    st.error("All fields are required.")
                elif pw1 != pw2:
                    st.error("Passwords do not match.")
                elif len(pw1) < 8:
                    st.error("Password must be at least 8 characters.")
                else:
                    uid = create_user(email_r, name, pw1)
                    if uid:
                        st.success("Account created! Please sign in.")
                    else:
                        st.error("Email already registered.")


# ── Data loaders ───────────────────────────────────────────────────────────────

@st.cache_data(ttl=60)
def load_latest_alloc():
    files = sorted(glob.glob(os.path.join(ALLOC_DIR, "alloc_*.json")), reverse=True)
    if not files:
        return None
    with open(files[0]) as f:
        return json.load(f)


@st.cache_data(ttl=60)
def load_all_runs():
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
def load_trade_log():
    files = sorted(glob.glob(os.path.join(TRADE_DIR, "trades_*.json")), reverse=True)
    trades = []
    for fp in files[:7]:
        try:
            with open(fp) as f:
                trades.extend(json.load(f))
        except Exception:
            pass
    return sorted(trades, key=lambda t: t.get("timestamp_utc", ""), reverse=True)


# ── Sidebar ────────────────────────────────────────────────────────────────────

def render_sidebar():
    st.sidebar.markdown(
        "<h2 style='color:#00d4ff;'>📊 AstraQuant</h2>", unsafe_allow_html=True
    )
    user = current_user()
    st.sidebar.markdown(f"👤 **{user.get('name', 'User')}**")
    st.sidebar.markdown(f"<small>{user.get('email','')}</small>", unsafe_allow_html=True)
    st.sidebar.markdown("---")

    page = st.sidebar.radio(
        "Navigate",
        ["📊 Portfolio", "📈 Live Positions", "📋 Runs History",
         "⚙️ Run Agent", "🔗 Broker Settings", "👤 Account", "ℹ️ About"],
    )
    st.sidebar.markdown("---")
    if st.sidebar.button("Sign Out", use_container_width=True):
        do_logout()
    return page


# ── Portfolio page ─────────────────────────────────────────────────────────────

def page_portfolio():
    st.title("📊 Portfolio Overview")
    data = load_latest_alloc()
    if data is None:
        st.warning("No allocation found. Run `python main.py` first.")
        return

    rg = data.get("risk_gate", {})
    gate_ok = rg.get("pass", False)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Positions",   data.get("selected_count", 0))
    col2.metric("Cash Buffer", f"{data.get('cash_weight', 0):.2%}")
    col3.metric("Universe",    data.get("universe_count", 0))
    col4.metric("Risk Gate",   "✅ PASS" if gate_ok else "❌ FAIL")

    if not gate_ok:
        st.error("**Risk Gate Failed** — do not execute trades until resolved.")
        for r in rg.get("fail_reasons", []):
            st.error(f"• {r}")

    st.markdown("---")
    weights = data.get("weights", {})
    meta    = data.get("position_meta", {})

    st.subheader("Allocations")
    rows = []
    for tk, w in weights.items():
        m = meta.get(tk, {})
        rows.append({
            "Ticker":     tk,
            "Sector":     m.get("sector") or "—",
            "Weight":     f"{w:.2%}",
            "Conviction": f"{m.get('conviction', '—')}/10",
            "AlphaScore": round(m.get("alpha_score", 0), 3),
            "Vol (ann)":  f"{m.get('vol_ann', 0):.2%}",
            "Max DD":     f"{m.get('max_dd', 0):.2%}",
            "P/E":        m.get("pe") or "—",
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
                x=list(sec.values()), y=list(sec.keys()), orientation="h",
                labels={"x": "Weight", "y": "Sector"},
                color=list(sec.values()), color_continuous_scale="Blues",
            )
            fig2.update_layout(margin=dict(t=10, b=10, l=10, r=10), showlegend=False)
            st.plotly_chart(fig2, use_container_width=True)


# ── Live Positions page ────────────────────────────────────────────────────────

def page_live_positions():
    st.title("📈 Live Positions")
    uid = st.session_state["user_id"]
    connected = list_connected_brokers(uid)

    if not connected:
        st.info("No broker connected yet. Go to **🔗 Broker Settings** to connect your account.")
        return

    if len(connected) > 1:
        broker_key = st.selectbox(
            "Select Broker",
            connected,
            format_func=lambda k: f"{BROKERS.get(k, {}).get('logo', '')} {BROKERS.get(k, {}).get('label', k)}",
        )
    else:
        broker_key = connected[0]
    broker_info = BROKERS.get(broker_key, {})
    st.markdown(f"**Broker:** {broker_info.get('logo','')} {broker_info.get('label', broker_key)}")

    creds  = load_broker_creds(uid, broker_key)
    broker = get_broker_instance(broker_key)
    if not broker:
        st.error("Broker not yet supported for live data.")
        return

    with st.spinner("Connecting to broker…"):
        ok = broker.login(creds)
    if not ok:
        st.error("Could not connect to broker. Check your credentials in Broker Settings.")
        return

    bal = broker.get_account_balances()
    c1, c2, c3 = st.columns(3)
    c1.metric("Cash",          f"${bal['cash']:,.2f}")
    c2.metric("Portfolio Value", f"${bal['market_value']:,.2f}")
    c3.metric("Total Equity",    f"${bal['equity']:,.2f}")

    positions = broker.get_positions()
    allocation = load_latest_alloc()
    recommended   = set(allocation.get("weights", {}).keys()) if allocation else set()
    target_weights = allocation.get("weights", {}) if allocation else {}

    if not positions:
        st.info("No open positions.")
    else:
        rows = []
        for p in positions:
            sym = p["symbol"]
            rows.append({
                "Symbol":        sym,
                "Qty":           round(p["quantity"], 4),
                "Avg Cost":      f"${p['avg_cost']:.2f}",
                "Current Price": f"${p['current_price']:.2f}",
                "Market Value":  f"${p['market_value']:,.2f}",
                "P&L":           f"{p['pnl_pct']:+.1%}",
                "Target Weight": f"{target_weights.get(sym,0):.2%}" if sym in target_weights else "—",
                "Signal":        "✅ Hold" if sym in recommended else "🔴 Exit",
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        user_settings = get_settings(uid)
        pt_pct = float(user_settings.get("profit_target", 0.12)) * 100
        sl_pct = float(user_settings.get("stop_loss", 0.07)) * 100
        pnls = [p["pnl_pct"] * 100 for p in positions]
        syms = [p["symbol"] for p in positions]
        colors = ["green" if v >= 0 else "red" for v in pnls]
        fig = go.Figure(go.Bar(x=syms, y=pnls, marker_color=colors))
        fig.update_layout(
            yaxis_title="P&L (%)", xaxis_title="Symbol",
            margin=dict(t=10, b=10),
            shapes=[
                dict(type="line", x0=-0.5, x1=len(syms)-0.5, y0=pt_pct,  y1=pt_pct,
                     line=dict(color="gold", dash="dash", width=1.5)),
                dict(type="line", x0=-0.5, x1=len(syms)-0.5, y0=-sl_pct, y1=-sl_pct,
                     line=dict(color="red",  dash="dash", width=1.5)),
            ],
        )
        st.plotly_chart(fig, use_container_width=True)

    broker.logout()

    st.markdown("---")
    st.subheader("Trade Log (last 7 days)")
    trades = load_trade_log()
    if trades:
        rows = []
        for t in trades:
            order = t.get("order", {})
            rows.append({
                "Time (UTC)": t.get("timestamp_utc","")[:19],
                "Action":     t.get("action"),
                "Symbol":     t.get("symbol"),
                "Mode":       "PAPER" if t.get("dry_run") else "LIVE",
                "P&L":        f"{t['pnl_pct']:+.1%}" if "pnl_pct" in t else "—",
                "$":          f"${t['dollars']:.2f}" if "dollars" in t else "—",
                "Reason":     t.get("reason") or "—",
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


# ── Broker Settings page ───────────────────────────────────────────────────────

def page_broker_settings():
    st.title("🔗 Broker Settings")
    uid = st.session_state["user_id"]
    connected = list_connected_brokers(uid)

    st.subheader("Supported Brokers")
    for bkey, binfo in BROKERS.items():
        is_conn = bkey in connected
        coming  = binfo["class"] is None

        with st.expander(
            f"{binfo['logo']} {binfo['label']}  {'✅ Connected' if is_conn else ('🔜 Coming Soon' if coming else '⬜ Not Connected')}",
            expanded=is_conn,
        ):
            st.caption(binfo["notes"])

            if coming:
                st.info("Support for this broker is coming soon.")
                continue

            if is_conn:
                st.success(f"✅ Your {binfo['label']} account is connected.")
                col_a, col_b = st.columns(2)
                with col_a:
                    if st.button(f"Test Connection", key=f"test_{bkey}"):
                        creds  = load_broker_creds(uid, bkey)
                        broker = get_broker_instance(bkey)
                        with st.spinner("Testing…"):
                            ok = broker.login(creds) if broker else False
                        if ok:
                            bal = broker.get_account_balances()
                            broker.logout()
                            st.success(f"Connected! Equity: ${bal['equity']:,.2f}")
                        else:
                            st.error("Connection failed. Update credentials below.")
                with col_b:
                    if st.button(f"Disconnect", key=f"disc_{bkey}", type="secondary"):
                        delete_broker_creds(uid, bkey)
                        st.success("Disconnected.")
                        st.rerun()
                st.markdown("**Update credentials:**")

            else:
                st.markdown("**Enter your credentials to connect:**")

            with st.form(f"broker_form_{bkey}"):
                vals = {}
                existing = load_broker_creds(uid, bkey) or {}
                for field in binfo["fields"]:
                    fkey  = field["key"]
                    ftype = field["type"]
                    if ftype == "password":
                        v = st.text_input(
                            field["label"], type="password",
                            help=field.get("help"),
                            placeholder="••••••••" if existing.get(fkey) else "",
                            key=f"{bkey}_{fkey}",
                        )
                    elif ftype == "checkbox":
                        v = st.checkbox(field["label"], value=existing.get(fkey, True),
                                        help=field.get("help"), key=f"{bkey}_{fkey}")
                    else:
                        v = st.text_input(
                            field["label"], value=existing.get(fkey, ""),
                            help=field.get("help"), key=f"{bkey}_{fkey}",
                        )
                    vals[fkey] = v

                save_btn = st.form_submit_button(
                    "Connect" if not is_conn else "Update", type="primary", use_container_width=True
                )

            if save_btn:
                # Merge with existing (don't overwrite password if left blank)
                merged = dict(existing)
                for field in binfo["fields"]:
                    fk = field["key"]
                    if vals[fk] != "" or field["type"] == "checkbox":
                        merged[fk] = vals[fk]

                broker = get_broker_instance(bkey)
                with st.spinner("Verifying credentials…"):
                    ok = broker.login(merged) if broker else False

                if ok:
                    bal = broker.get_account_balances()
                    broker.logout()
                    save_broker_creds(uid, bkey, merged)
                    st.success(f"✅ Connected to {binfo['label']}! Equity: ${bal['equity']:,.2f}")
                    st.rerun()
                else:
                    st.error("Could not connect. Please check your credentials.")


# ── Account / Settings page ────────────────────────────────────────────────────

def page_account():
    st.title("👤 Account Settings")
    uid = st.session_state["user_id"]
    settings = get_settings(uid)

    st.subheader("Trading Preferences")
    with st.form("settings_form"):
        col1, col2 = st.columns(2)
        with col1:
            profit_target = st.number_input(
                "Profit Target (%)", min_value=1.0, max_value=100.0,
                value=float(settings.get("profit_target", 0.12)) * 100, step=0.5,
            )
            stop_loss = st.number_input(
                "Stop-Loss (%)", min_value=1.0, max_value=50.0,
                value=float(settings.get("stop_loss", 0.07)) * 100, step=0.5,
            )
        with col2:
            check_interval = st.number_input(
                "Check Interval (minutes)", min_value=5, max_value=120,
                value=int(settings.get("check_interval", 30)), step=5,
            )
            paper_trading = st.checkbox(
                "Paper Trading (no real orders)",
                value=bool(settings.get("paper_trading", 1)),
            )

        st.markdown("---")
        st.subheader("Telegram Alerts")
        tg_token = st.text_input("Bot Token", value=settings.get("telegram_token",""),
                                 type="password", help="From @BotFather on Telegram")
        tg_chat  = st.text_input("Chat ID",   value=settings.get("telegram_chat",""),
                                 help="Your Telegram user/chat ID")

        saved = st.form_submit_button("Save Settings", type="primary", use_container_width=True)

    if saved:
        save_settings(
            uid,
            profit_target  = profit_target / 100,
            stop_loss      = stop_loss / 100,
            check_interval = check_interval,
            paper_trading  = int(paper_trading),
            telegram_token = tg_token,
            telegram_chat  = tg_chat,
        )
        st.success("Settings saved!")


# ── Runs History page ──────────────────────────────────────────────────────────

def page_runs_history():
    st.title("📋 Runs History")
    runs = load_all_runs()
    if not runs:
        st.info("No runs yet. Click **⚙️ Run Agent** to generate data.")
        return

    rows = []
    for r in runs:
        rows.append({
            "Run ID":        r.get("run_id"),
            "Created (UTC)": r.get("created_utc","")[:19],
            "Positions":     r.get("positions"),
            "Cash":          f"{r.get('cash_weight',0):.2%}",
            "Risk Gate":     "✅" if r.get("risk_pass") else "❌",
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    reports = sorted(glob.glob(os.path.join(REPORT_DIR, "report_*.md")), reverse=True)
    if reports:
        st.subheader("Latest Report")
        with open(reports[0]) as f:
            st.markdown(f.read())


# ── Run Agent page ─────────────────────────────────────────────────────────────

def page_run_agent():
    st.title("⚙️ Run Agent")
    st.info("Trigger a fresh AstraQuant portfolio analysis.")

    col1, col2 = st.columns(2)
    with col1:
        refresh = st.checkbox("Force cache refresh")
        no_llm  = st.checkbox("Disable LLM narratives (faster)", value=True)
    with col2:
        custom_tickers = st.text_input("Custom tickers (comma-separated, blank = full S&P 500)")

    if st.button("🚀 Run AstraQuant", type="primary"):
        cmd = [sys.executable, "main.py"]
        if refresh:
            cmd.append("--refresh")
        if no_llm:
            cmd.append("--no-llm")
        if custom_tickers.strip():
            raw_tickers = [t.strip().upper() for t in custom_tickers.split(",") if t.strip()]
            invalid = [t for t in raw_tickers if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", t)]
            if invalid:
                st.error(f"Invalid ticker symbol(s): {', '.join(invalid)}")
                return
            cmd += ["--tickers"] + raw_tickers
        with st.spinner("Running… (may take a few minutes for full S&P 500)"):
            result = subprocess.run(cmd, capture_output=True, text=True, cwd=os.getcwd())
        if result.returncode == 0:
            st.success("Run completed!")
            st.cache_data.clear()
        else:
            st.error("Run failed.")
        with st.expander("Output"):
            st.code(result.stdout + result.stderr)


# ── About page ─────────────────────────────────────────────────────────────────

def page_about():
    st.title("ℹ️ About AstraQuant")
    st.markdown("""
## AstraQuant – Institutional Portfolio Intelligence

Built with 100% free, open-source tools.

### Supported Brokers
| Broker | Status |
|--------|--------|
| Robinhood | ✅ Live |
| Alpaca | ✅ Live (paper + real) |
| Interactive Brokers | 🔜 Coming soon |
| Charles Schwab | 🔜 Coming soon |

### Architecture
| Layer | Tool |
|-------|------|
| LLM | Ollama (Llama 3 / Mistral) |
| Market Data | yfinance |
| Optimiser | scipy (SLSQP) |
| Auth | bcrypt + SQLite |
| Secrets | Fernet encryption |
| UI | Streamlit |

### Trading Logic
1. Every 30 min during market hours, daemon checks all positions
2. **Sell**: profit ≥ 12% → take profit | loss ≥ 7% → stop-loss
3. **Buy**: AstraQuant picks not yet held, sized by target weight
4. News sentiment gates all buys

### Disclaimer
Educational analysis only. You retain full responsibility for all investment decisions.
""")


# ── Main router ────────────────────────────────────────────────────────────────

if not is_logged_in():
    page_login()
else:
    page = render_sidebar()
    if page == "📊 Portfolio":
        page_portfolio()
    elif page == "📈 Live Positions":
        page_live_positions()
    elif page == "📋 Runs History":
        page_runs_history()
    elif page == "⚙️ Run Agent":
        page_run_agent()
    elif page == "🔗 Broker Settings":
        page_broker_settings()
    elif page == "👤 Account":
        page_account()
    elif page == "ℹ️ About":
        page_about()
