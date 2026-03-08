# AstraQuant – Autonomous Portfolio Intelligence Agent

> An institutional-grade, fully autonomous stock portfolio manager that analyses the S&P 500 + NASDAQ universe, selects optimal positions, and executes real trades on Robinhood — all while you sleep.

---

## What It Does

AstraQuant runs a continuous loop during market hours:

1. **Analyses** 500–4,400 tickers using momentum, value, and quality signals
2. **Optimises** a risk-adjusted portfolio using scipy SLSQP
3. **Screens** news sentiment before every buy (won't buy into bad headlines)
4. **Executes** fractional-share trades on your Robinhood account automatically
5. **Exits** positions at 12% profit or -7% stop-loss, no emotion involved
6. **Protects** your account from PDT (Pattern Day Trader) rule violations
7. **Notifies** you via Telegram for every trade, every cycle, every risk alert
8. **Exposes** a live dashboard accessible from any browser/phone via Cloudflare

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    AstraQuant Pipeline                  │
│                                                         │
│  Universe       Data          Signals       Optimizer   │
│  S&P 500   →  yfinance   →  Momentum   →  scipy SLSQP  │
│  NASDAQ       Prices         Value          Weights     │
│  4,400+       Fundamentals   Quality                    │
│                    │                          │         │
│               Risk Gate ──────────────────────┘         │
│               (pass/fail)                               │
│                    │                                    │
│              LLM Narratives (Ollama / llama3)           │
│                    │                                    │
│           ┌────────┴────────┐                           │
│           │  Streamlit UI   │  Outputs (JSON/Markdown)  │
│           └────────┬────────┘                           │
│                    │                                    │
│           ┌────────┴────────┐                           │
│           │ Robinhood Broker│  robin-stocks API         │
│           │  Buy / Sell     │  Fractional shares        │
│           │  PDT Protection │  Cash balance             │
│           └────────┬────────┘                           │
│                    │                                    │
│           Telegram Notifications                        │
│           Cloudflare / ngrok tunnel                     │
└─────────────────────────────────────────────────────────┘
```

### Agent Design
| Agent | Role |
|---|---|
| **Research Agent** | Company thesis, moat analysis, competitive positioning |
| **Valuation Agent** | Intrinsic value estimate, margin of safety |
| **Risk Agent** | Stop-loss levels, take-profit targets, risk triggers |
| **PM Agent** | Final portfolio decision memo, position sizing rationale |

---

## Features

| Feature | Detail |
|---|---|
| Universe | 503 S&P 500 or up to 4,400 S&P 500 + NASDAQ tickers |
| Signals | Momentum (12-1 month), Volatility, P/E, ROE, Debt/Equity |
| Optimiser | scipy SLSQP — max Sharpe, sector caps, position caps |
| Risk Gate | Hard pass/fail before any trade execution |
| Broker | Robinhood via robin-stocks (fractional shares) |
| Sell logic | +12% profit target OR -7% stop-loss (configurable) |
| PDT protection | Never sells a stock bought the same day |
| News filter | Skips buys when sentiment score is too negative |
| LLM narratives | Ollama (llama3/mistral) for investment thesis per position |
| Notifications | Telegram bot — buy/sell alerts, daily summary, errors |
| External access | Cloudflare Tunnel or ngrok — live dashboard from anywhere |
| Dashboard | Streamlit — portfolio, live positions, P&L chart, trade log |
| Caching | Parquet (prices) + JSON (fundamentals) — avoids re-downloading |

---

## Project Structure

```
astraquant/
├── main.py                  # Portfolio analysis pipeline (run manually or on schedule)
├── trader.py                # Autonomous trading daemon (runs during market hours)
├── ui.py                    # Streamlit dashboard
├── monitor.sh               # External access via Cloudflare / ngrok
├── config.yaml              # All settings — signals, risk, trading rules
├── requirements.txt
├── setup.sh                 # One-time environment setup
├── .env.example             # Credential template → copy to .env
│
├── app/
│   ├── universe.py          # Ticker universe builder (Wikipedia S&P500, NASDAQ API)
│   ├── features.py          # Signal engineering (momentum, vol, value, quality)
│   ├── optimizer.py         # Portfolio optimiser (SLSQP)
│   ├── risk.py              # Risk gate (hard checks before execution)
│   ├── report.py            # Markdown report writer
│   ├── utils.py
│   │
│   ├── data/
│   │   ├── ingest.py        # yfinance batch downloader + fundamentals
│   │   └── cache.py         # Parquet/JSON disk cache
│   │
│   ├── agents/
│   │   ├── llm.py           # Ollama LLM wrapper
│   │   ├── research_agent.py
│   │   ├── valuation_agent.py
│   │   ├── risk_agent.py
│   │   └── pm_agent.py
│   │
│   ├── broker/
│   │   ├── robinhood.py     # Robinhood client (login, positions, orders)
│   │   ├── trader.py        # Core buy/sell logic + PDT protection
│   │   └── news.py          # News sentiment scoring (yfinance + keyword NLP)
│   │
│   └── notify/
│       └── telegram.py      # Telegram bot notifications
│
└── data/
    └── watchlist.csv        # 4,400+ tickers (S&P 500 + NASDAQ)
```

---

## Quick Start

### 1. Clone and set up environment

```bash
git clone https://github.com/balajigk97/astraquant.git
cd astraquant
bash setup.sh
source .venv/bin/activate
```

### 2. Add your credentials

```bash
cp .env.example .env
```

Edit `.env`:
```env
ROBINHOOD_USERNAME=your_email@robinhood.com
ROBINHOOD_PASSWORD=your_password

# Optional — Telegram alerts
TELEGRAM_BOT_TOKEN=123456789:ABC-your-bot-token
TELEGRAM_CHAT_ID=987654321
```

### 3. Run portfolio analysis

```bash
python main.py --no-llm          # Fast run (no LLM narratives)
python main.py                   # Full run with LLM investment thesis
python main.py --tickers AAPL MSFT NVDA   # Analyse specific stocks only
```

### 4. Launch the dashboard

```bash
streamlit run ui.py
# Open http://localhost:8501
```

### 5. Start the autonomous trader

```bash
python trader.py                 # Paper trading (safe — no real orders)
python trader.py --live          # LIVE trading (real Robinhood orders)
python trader.py --status        # Print account balance and positions
python trader.py --once --live   # Run one cycle immediately and exit
```

---

## How the Trader Works

The daemon wakes up **every 30 minutes during market hours (9:35 AM – 3:30 PM ET)** and runs this cycle:

### Sell logic
Every open position is checked against three exit rules in priority order:

| Rule | Trigger | Action |
|---|---|---|
| Profit target | P&L ≥ +12% | Sell entire position |
| Stop-loss | P&L ≤ -7% | Sell entire position |
| Model exit | Dropped from AstraQuant + news not positive | Sell entire position |

**PDT protection** (critical for accounts < $25,000):
- Before selling, the agent checks both its own trade log AND Robinhood's order history
- If the stock was bought **today** by any method, it is **hard-blocked from selling**
- This prevents triggering the Pattern Day Trader rule that would freeze your account

### Buy logic
After exits are processed, the agent scans AstraQuant's recommended positions:

1. Skip tickers already held
2. Fetch latest news — skip if sentiment score < -0.10 (active bad news)
3. Size position: `min(total_equity × target_weight, max_position_dollars)`
4. Place fractional market buy order if cash is available

### Position sizing
| Setting | Default | Location |
|---|---|---|
| Max per position | $500 | `config.yaml → trading.max_position_dollars` |
| Min per position | $25 | `config.yaml → trading.min_position_dollars` |
| Profit target | 12% | `config.yaml → trading.profit_target_pct` |
| Stop-loss | 7% | `config.yaml → trading.stop_loss_pct` |
| Check interval | 30 min | `config.yaml → trading.check_interval_minutes` |

---

## Configuration Reference

Edit `config.yaml` to customise every aspect of the system:

```yaml
universe:
  max_tickers: 503        # 503 = S&P 500 only; 4500 = full S&P+NASDAQ

portfolio:
  max_position_weight: 0.05   # 5% cap per stock
  sector_cap: 0.25            # 25% cap per sector
  min_positions: 15
  max_positions: 40

signals:
  momentum_weight: 0.50       # 50% weight on price momentum
  value_weight: 0.30          # 30% weight on valuation (P/E, etc.)
  quality_weight: 0.20        # 20% weight on quality (ROE, debt)

risk:
  max_single_name_drawdown: 0.65   # Exclude stocks with >65% historical drawdown
  max_single_name_vol_annual: 0.80  # Exclude stocks with >80% annualised volatility

trading:
  paper_trading: true         # ⚠️ Set to false for real orders
  profit_target_pct: 0.12     # Sell at +12% profit
  stop_loss_pct: 0.07         # Sell at -7% loss
  max_position_dollars: 500   # Max $ per new buy
  check_interval_minutes: 30  # How often to check during market hours

llm:
  enabled: true               # Set false to skip LLM narratives (much faster)
  model: "llama3"             # Any model pulled via Ollama
```

---

## External Dashboard Access

### Option A — Cloudflare Tunnel (recommended, no account needed)
```bash
brew install cloudflared
cloudflared tunnel --url http://localhost:8501
# Prints a public https://xxx.trycloudflare.com URL — open on any device
```

### Option B — ngrok
```bash
brew install ngrok
ngrok config add-authtoken YOUR_TOKEN   # Free at ngrok.com
./monitor.sh
```

---

## Telegram Notifications Setup

Get trade alerts, daily summaries, and risk warnings on your phone:

1. Open Telegram → search **@BotFather** → `/newbot` → copy the token
2. Send any message to your new bot
3. Visit `https://api.telegram.org/bot<TOKEN>/getUpdates` → copy the `chat.id`
4. Add to `.env`:
   ```
   TELEGRAM_BOT_TOKEN=123456789:ABC-...
   TELEGRAM_CHAT_ID=987654321
   ```
5. Restart the trader daemon

**Alerts you'll receive:**
- `✅ LIVE BUY NVDA — $355.00 | news: positive (+0.40)`
- `✅ LIVE SELL F — +47.1% profit target reached`
- `🛡 PDT BLOCK – MU: bought today, will re-evaluate tomorrow`
- `🚨 Risk Gate FAILED — no buys today`
- `🔔 Market Open — Equity: $13,800 | 12 positions`
- `📊 Cycle Complete | 2 sells, 3 buys | Cash: $2,341`

---

## LLM Narratives (Optional)

AstraQuant can generate human-readable investment memos using a local LLM:

```bash
# Install Ollama (free, runs locally)
# https://ollama.com

ollama pull llama3   # or mistral, deepseek-r1, etc.

# Enable in config.yaml
llm:
  enabled: true
  model: "llama3"

# Run with narratives
python main.py
```

Per-position output includes:
- Research thesis (moat, competitive positioning)
- Valuation analysis (intrinsic value, margin of safety)
- Risk triggers (stop-loss rationale, downside scenarios)
- PM decision memo (why this position, size rationale)

---

## Safety & Disclaimers

- **Paper trading is the default** — `paper_trading: true` in `config.yaml`. Set to `false` only when you are ready for real orders.
- **PDT rule**: Accounts under $25,000 face trading restrictions after 4 day-trades in 5 business days. AstraQuant hard-blocks same-day sells.
- **Not financial advice**: AstraQuant is an educational tool. You are solely responsible for all investment decisions and outcomes.
- **Robinhood ToS**: Automated trading via third-party tools may be subject to Robinhood's Terms of Service. Use at your own discretion.
- **Never commit `.env`**: Your credentials are in `.env` which is gitignored. Never share or commit this file.

---

## Typical Weekly Workflow

```
Sunday night:
  python main.py --no-llm --refresh   # Refresh data, re-run analysis

Monday morning (automated):
  trader.py daemon wakes at 9:35 AM ET
  → Sells positions that hit targets over the weekend gap
  → Deploys cash into new AstraQuant recommendations
  → Sends Telegram summary

During the week (automated):
  Every 30 min → checks exits → executes if triggered → notifies you

Weekend:
  python main.py --refresh   # Full re-analysis with fresh data
  streamlit run ui.py        # Review the new allocation
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.9+ |
| Market data | yfinance (Yahoo Finance) — free |
| Portfolio optimiser | scipy SLSQP |
| Signal engineering | pandas, numpy |
| LLM | Ollama (llama3, mistral, deepseek) — local, free |
| Broker | robin-stocks (Robinhood unofficial API) |
| Dashboard | Streamlit + Plotly |
| Notifications | Telegram Bot API |
| External access | Cloudflare Tunnel / ngrok |
| Caching | Apache Parquet (prices), JSON (fundamentals) |

**Total cost to run: $0/month** (all free, open-source tools, runs on your own hardware)
