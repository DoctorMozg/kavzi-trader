<p align="center"><img src="assets/hero/kavzitrader.webp" alt="KavziTrader: LLM-powered crypto futures trading" width="100%"></p>

# KavziTrader

<p align="center">
  <a href="https://github.com/DoctorMozg/kavzi-trader/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/DoctorMozg/kavzi-trader/ci.yml?branch=master&amp;label=CI&amp;logo=github&amp;style=flat" alt="CI" /></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.14%2B-1D5EAA?style=flat&amp;logo=python" alt="Python: 3.14+" /></a>
  <a href="#overview"><img src="https://img.shields.io/badge/Binance%20Futures-A44716?style=flat&amp;logo=binance" alt="Binance Futures" /></a>
  <a href="#usage"><img src="https://img.shields.io/badge/Paper%20trading-126B67?style=flat" alt="mode: paper trading" /></a>
  <a href="#overview"><img src="https://img.shields.io/badge/Redis%20Streams-6445A3?style=flat&amp;logo=redis" alt="events: Redis Streams" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--3.0--only-1D5EAA?style=flat" alt="License: GPL-3.0-only" /></a>
</p>

LLM-based trading platform for Binance USDT-M perpetual futures.

## About

KavziTrader is a **personal research project** exploring the trading
capabilities of Large Language Models. It is not a product, not a service, and
not financial advice.

## Disclaimer

Trading cryptocurrencies carries significant risk, including possible total
loss of capital. This software is experimental and provided "as is" with no
warranty. Use at your own risk. See [DISCLAIMER.md](DISCLAIMER.md) for the
full statement.

## Overview

KavziTrader uses a **Brain-Spine** split. The Brain is a tiered pipeline that decides *whether* and *what* to trade. The Spine is deterministic async Python that decides *how* and *when* to execute safely.

- **The Brain**: a rule-based Scout, then an Analyst LLM, then a Trader LLM. Both LLMs use Anthropic directly via PydanticAI by default. OpenRouter is configurable per agent.
- **The Spine**: pre-trade filters (funding, liquidity, correlation, volatility, Fear & Greed, spike cooldown), ATR-based risk validation, an execution engine and position management.
- **Order flow and external data**: funding rate and open interest per symbol, plus market-wide sentiment (DVOL, put/call ratio, Fear & Greed).
- **Event sourcing**: decisions and orders go to Redis Streams as an audit trail.

<p align="center"><img src="assets/gifs/brain-spine.gif" alt="A candle moves through the Brain (Scout, Analyst, Trader) and the Spine (filters, risk, execution) and ends in Binance and Redis Streams; two earlier signals are dropped at Scout and Analyst" width="100%"></p>

## Features

- **Tiered pipeline**: Scout is a deterministic filter (no LLM, under 1 ms) that drops about 90% of candles before any token is spent.
- **Risk**: ATR-based sizing, a leverage liquidation-price calculator used by the risk validator, drawdown limits.
- **Position management**: partial exits, time exits and stall exits.
- **Paper trading**: local simulated orders against live market data.
- **External sources**: Deribit DVOL and put/call ratio, and the Fear & Greed index.
- **Realtime dashboard**: React UI fed by Redis streams over WebSocket.
- **Structured logging**: JSON logs and decision audit records.

## How it works

Trading runs on 15m candles of USDT-M perpetual futures (default leverage 5x, symbols in `trading.symbols`).

Scout (`kavzi_trader/spine/filters/scout.py`) returns INTERESTING or SKIP. Analyst validates the setup and scores its confluence. Trader produces the signal. Each LLM stage takes seconds, bounded by its `timeout_s`. The Spine reacts in under 100 ms.

<p align="center"><img src="assets/gifs/scout-funnel.gif" alt="Candles fall onto the Scout funnel; nine of ten are skipped by rules and only one reaches the Analyst LLM" width="100%"></p>

Model IDs are configurable. The current defaults in [`config/config.yaml`](config/config.yaml) call the Anthropic API directly: `claude-sonnet-5-5` for Analyst and `claude-opus-5-5` for Trader. Any agent can switch to OpenRouter with `provider: openrouter`.

Confluence starts from 9 rule-based signals per direction: EMA stack, RSI, volume, volume spike, Bollinger position, funding, open interest, OI/funding divergence and the daily trend. The Analyst adds 0-3 points for order flow and price structure, for a 0-12 score. Regime gates (6 NORMAL, 7 HIGH and LOW, 8 EXTREME) scale down when some inputs are missing.

The daily trend is the 20-day Donchian channel of the trend rule, read on both sides and checked at every 6h close. A close above the 20-day high is LONG, a close below the 20-day low is SHORT, and crossing back over the midpoint is FLAT. It adds a point to the side it points to, and both prompts show the state, each level's distance from price and what would flip it (`orchestrator/providers/daily_trend_tracker.py`).

Every 5 minutes a cheap LLM synthesizer (`claude-sonnet-5-5` at low effort by default) condenses the external sources into a summary. It goes into the Analyst and Trader prompts. Scout doesn't use it.

```mermaid
flowchart LR
    C[Candle close] --> S{Scout<br/>rules, under 1ms}
    S -- SKIP --> X[Drop]
    S -- INTERESTING --> A{Analyst<br/>Claude Sonnet 5.5}
    A -- invalid --> X
    A -- valid setup --> T{Trader<br/>Claude Opus 5.5}
    T -- signal --> F[Pre-trade filters<br/>funding liquidity correlation<br/>volatility F&G spike cooldown]
    F --> R[Risk validation<br/>ATR sizing drawdown liquidation]
    R --> E[Execution engine]
    E --> B[(Binance API)]
    E --> ES[(Redis Streams<br/>event store)]
    ES --> PM[Position management<br/>partial time stall exits]
    PM --> E
    EXT[External sources<br/>DVOL F&G] -.-> A
    EXT -.-> T
```

<p align="center"><img src="assets/gifs/spine-guards.gif" alt="A LONG signal is blocked by the funding filter, a second one passes six pre-trade filters and the risk limits, then reaches execution" width="100%"></p>

The orchestrator (`kavzi_trader/orchestrator/loops/`) runs concurrent async loops: ingest, order flow, reasoning, execution, position management and a UI snapshot loop.

## Project structure

```text
kavzitrader/
├── kavzi_trader/
│   ├── api/            # Binance REST and WebSocket clients
│   ├── brain/          # Agents, prompts, output schemas
│   ├── cli/            # Click CLI
│   ├── commons/        # Logging, time and async helpers
│   ├── config/         # AppConfig (YAML + env)
│   ├── domain/         # Shared Pydantic schemas and enums
│   ├── events/         # Redis Streams event store
│   ├── external/       # Sentiment and options data sources, synthesizer
│   ├── indicators/     # EMA, RSI, MACD, ATR and others
│   ├── infra/          # Redis client and config
│   ├── orchestrator/   # Async loops
│   ├── order_flow/     # Funding rate and open interest
│   ├── paper/          # Local paper-trading exchange
│   ├── spine/          # Filters, risk, execution, positions, state
│   └── ui/             # Dashboard backend (WebSocket server, publisher)
├── config/             # config.yaml
├── docker/             # Redis via docker-compose
├── reports/            # Post-session run analyses
├── results/            # Logs and run output
├── tests/              # Test suite
└── ui/web/             # Dashboard frontend (Vite, React, TypeScript)
```

## Installation

### Prerequisites

- Python 3.14+
- Docker (for Redis)
- Node.js (only to build the dashboard)

### Setup

1. Clone the repository:

   ```bash
   git clone https://github.com/doctormozg/kavzi-trader.git
   cd kavzi-trader
   ```

2. Install dependencies using uv:

   ```bash
   uv sync
   ```

3. Set up environment variables:

   ```bash
   cp .env.example .env
   # Add your OpenRouter key, plus Binance keys for live trading
   ```

4. Start Redis 7.4, which holds state, the event store and the dashboard streams:

   ```bash
   cd docker && docker-compose up -d
   ```

## Configuration

Main configuration lives in `config/config.yaml`, loaded through `kavzi_trader.config.AppConfig`.

Top-level sections: `system`, `api`, `brain`, `scout`, `trading`, `futures`, `risk`, `position_management`, `filters`, `redis`, `execution`, `events`, `orchestrator`, `monitoring`, `ui`, `external_sources`, `paper`.

`strategy.active` picks what feeds the execution queue: `llm_pipeline` (the default, Scout, Analyst and Trader) or `trend_following` (a Donchian trend rule on daily levels checked at every 6h close, paper only, started with `--paper`). The LLM pipeline lost to buy-and-hold in its July 2026 replay, before it scored the daily trend; see `evals/README.md`.

`paper.mode` is `PAPER`, `LIVE` or `DISABLED`. It also sets the initial balance, commission rate and `reset_on_start` (`false`, the default, keeps paper positions across restarts; trend following requires it).

Environment variables:

- `KT_BINANCE_API_KEY`
- `KT_BINANCE_API_SECRET`
- `KT_ANTHROPIC_API_KEY` (the default provider of Analyst, Trader, the synthesizer and the trend gate)
- `KT_OPENROUTER_API_KEY` (only when an agent sets `provider: openrouter` in `config.yaml`)

Paper validation (`config --validate --paper`) needs only the LLM keys for the providers in use.

## Usage

```bash
# List commands
uv run kavzitrader --help

# Paper trading: simulated orders, live market data
uv run kavzitrader trade start --paper --paper-balance 1000

# Live trading
uv run kavzitrader trade start

# Check the config (add --paper for paper mode)
uv run kavzitrader config --validate

# Status, open positions, recent events
uv run kavzitrader trade status
uv run kavzitrader trade positions
uv run kavzitrader trade history

# Check the OpenRouter connection
uv run kavzitrader model status
```

`trade start --dry-run` only prints a message and exits without starting the orchestrator.

<p align="center"><img src="assets/gifs/paper-quickstart.gif" alt="Terminal typing the config validate, paper trading and dashboard commands, with a research-project note" width="100%"></p>

### Headlines

```bash
# Archive headlines from CoinDesk, Cointelegraph, The Block, Decrypt and Bitcoin Magazine RSS
uv run kavzitrader news collect

# Fill past months from Cointelegraph and The Block sitemaps (slow: one request every 2 s)
uv run kavzitrader news backfill --from 2026-07 --to 2026-10
```

Headlines land in `data/news/<YYYY-MM>.jsonl`, keyed by URL with the title as first seen. The feeds hold only 1–4 days, so run `scripts/collect_news.sh` hourly (cron or a systemd timer). Backfilled titles are the pages as they read today, and The Block entries have day precision only. `NewsStore.query` hides items newer than the lag it is given, and date-only items for a further 30 h.

With `strategy.trend_following.gate.enabled`, each new trend entry also gets a shadow news check: Sonnet reads the last 72 h of headlines three times and votes KEEP or VETO, and the majority goes to `results/trend_gate/shadow.jsonl`. It never changes a trade and needs `KT_ANTHROPIC_API_KEY`. `uv run kavzitrader eval gate-replay --from 2026-07-01 --to 2026-10-31` runs the same check on past entries (paid). Scoring rules are in `evals/preregistrations/2026_11_17_trend_news_gate.md`.

### Dashboard

```bash
# Build the frontend once (writes ui/web/dist)
cd ui/web && npm install && npm run build && cd ../..

# Serve it on 127.0.0.1:8780, streaming trader events from Redis
uv run kavzitrader ui serve

# Or try it with synthetic events, no trading needed
uv run kavzitrader ui demo
```

The "Trend model" table lists every coin's daily trend: LONG/FLAT/SHORT under the LLM pipeline, with the channel, the move to the next flip, the TREND vote and the next check (the long/flat rule's state and weights when `trend_following` runs). The Chart opens on the 15m timeframe by default with the daily trend channel, EMA 20/50/200, Bollinger Bands (20, 2σ), and synchronized Volume (with 20-bar SMA), RSI 14, MACD (12, 26, 9) and ATR% sub-panes, plus a crosshair readout of every value; a toggle switches to the `1D trend` view. The "How … is decided" panel has a tab per stage for the selected coin. Trend shows the daily trend state the pipeline scores, with its levels, its vote and the close that would flip it (the trend rule's own path when `trend_following` runs). Scout shows every reading, gate and pattern of the latest bar. Analyst and Trader show the latest call with its facts and reasoning. Each stage keeps its last 50 results per coin across restarts.

<p align="center"><img src="assets/gifs/event-stream.gif" alt="Events from the orchestrator land in five Redis streams and are pushed to the dashboard over WebSocket" width="100%"></p>

`ui export-schema` regenerates the JSON Schema that the frontend builds its TypeScript types from.

## Development

```bash
uv run pre-commit run --all-files
uv run pytest

# Frontend, from ui/web
npm run typecheck
npm test
```

## License

GPL-3.0-only. Copyright (c) 2026 Stanislav Gonorovskii. See [LICENSE](LICENSE).
