# Agentic Paper Trading Platform --- Product & Technical Plan

**Version:** 2.1
**Status:** Development-ready MVP specification
**Market:** Indian listed equities (NSE)
**Universe:** NIFTY 50 (dated constituent snapshots) + `NIFTYBEES.NS` benchmark (`^NSEI` for market context only)
**Trading style:** Daily-cycle / swing paper trading (no intraday polling)
**Execution:** Paper trading only (no broker integration)
**Client:** React Native (Expo) mobile app
**Backend:** Existing FastAPI async scaffold (`f:\agentic-trading\backend`)
**Target data & AI budget:** ₹0 (free APIs & RSS only)

---

## 1. Product Vision & Fair-Play Principles

Build a personal paper-trading laboratory where **a human trader**, **an AI trader**, and **a passive NIFTY 50 benchmark** compete on identical NSE daily market data and news snapshots using separate virtual portfolios.

### Core non-negotiables

1. **Fairness over flair:** Both Human and AI receive the **exact same frozen point-in-time Information Snapshot** (identified by a deterministic SHA-256 `snapshot_hash`). Neither can see data published after the snapshot cutoff.
2. **Independent blind decisions:** AI decisions stay sealed until the human submits or the deadline passes. The human deadline is **09:00 IST on the execution day**; a late submission is recorded as `NO TRADE`.
3. **Deterministic money, probabilistic reasoning:** LLMs read evidence and *propose* structured decisions. Deterministic Python code handles scanning, risk limits, position sizing, order validation, fills, costs, and ledger accounting.
4. **Zero silent failures:** Missing candles, stale quotes, rate limits, RSS failures, or malformed LLM JSON never fabricate data or fills—they degrade gracefully to explicit warnings and `NO TRADE`.
5. **Auditability & replayability:** Every decision, fill, charge, and equity snapshot is immutable and reproducible. A reset creates a new `competition_id` rather than deleting history.

This is a research and learning simulator, not financial advice or a live execution engine.

---

## 2. Locked V2 Architecture Decisions

| Area | V2 Decision | Why |
| --- | --- | --- |
| **Market Data** | `yfinance` only (behind `MarketDataProvider` interface) | Fastest ₹0 start. Hardened with batching, backoff/jitter, caching, OHLC checks, and stale-data circuit breaker. |
| **News Ingestion** | Free RSS-first aggregator (Google News RSS per ticker + Economic Times / Livemint / Business Standard RSS) | Zero API keys, zero scraping violations, source-linked timestamps. |
| **LLM Strategy** | Multi-provider router: **Gemini AI Studio free tier** ↔ **Groq free tier** failover + optional local **Ollama** fallback | Stays ₹0 while avoiding mid-run failures from per-minute/day rate limits. |
| **AI Pipeline** | Two-stage funnel: deterministic scanner (50 → top 5–8) → **LangGraph Bull-vs-Bear debate + Judge/Decision** | Higher decision quality without burning free-tier tokens on all 50 stocks. |
| **Benchmark** | Buy-and-hold **`NIFTYBEES.NS`** portfolio alongside Human and AI | Buyable in whole units and reflects reinvested dividends. |
| **Scheduler** | **APScheduler** embedded in FastAPI + PostgreSQL advisory lock | Zero extra infra locally. Celery + Redis currently in `requirements.txt` are deferred/removed for V1. |
| **Cost Model** | Simple flat % cost model (default: `0.10%` adverse slippage + `₹20` flat fee per fill) behind a pluggable `ChargeCalculator` | Simple & transparent for V1; statutory NSE charges (STT/GST/stamp/SEBI/DP) can drop in later. |
| **Backtest / Replay** | **Replay Mode** using the same execution engine and frozen snapshots | Validates rules, accounting and risk logic. It does **not** measure AI skill. |

---

## 3. System Architecture & Daily Data Flow

```mermaid
flowchart TD
    subgraph Ingestion ["1. Ingestion Layer (Idempotent & Cached)"]
        YF["yfinance Provider\n(Batch + Backoff + OHLC Check)"]
        RSS["RSS Aggregator\n(Google News + ET + Mint + BS)"]
    end

    subgraph CoreData ["2. Frozen Point-in-Time Snapshot"]
        SNAP["market_snapshots\n(SHA-256 snapshot_hash, UTC -> IST)"]
        IND["Deterministic Indicators\n(EMA20/50, RSI14, ATR14, Vol Ratio)"]
        SCAN["Deterministic Scanner\n(NIFTY 50 -> Top 5-8 Shortlist)"]
    end

    subgraph Competitors ["3. Independent Decision Layer"]
        HUMAN["Human Trader\n(Mobile App - Blind Mode)"]
        AI["AI Trader (LangGraph)\nMarket Context -> Bull vs Bear -> Judge"]
        BENCH["NIFTY 50 Benchmark\n(NIFTYBEES Buy & Hold)"]
    end

    subgraph Engine ["4. Deterministic Trading Engine"]
        RISK["Risk Validator\n(Sizing, Exposure, Loss Caps)"]
        EXEC["Paper Execution Engine\n(Next-Session Open, Gap-Through SL)"]
        CHARGE["ChargeCalculator\n(V1: Flat % Slippage + Flat Fee)"]
        LEDGER["Append-Only Cash Ledger\n(PostgreSQL ACID Transactions)"]
    end

    YF --> SNAP
    RSS --> SNAP
    SNAP --> IND --> SCAN
    SNAP --> HUMAN
    SCAN --> AI
    SNAP --> BENCH
    HUMAN --> RISK
    AI --> RISK
    BENCH --> EXEC
    RISK --> EXEC --> CHARGE --> LEDGER
```

---

## 4. Hardened Free-API Layer

### 4.1 Market Data (`yfinance` only, behind `MarketDataProvider`)

Because `yfinance` is unofficial and subject to throttling, schema changes, and missing candles, wrap it in a resilient adapter:

```python
class MarketDataProvider(Protocol):
    async def get_daily_history(self, symbols: list[str], start: date, end: date) -> dict[str, list[CandleData]]: ...
    async def get_latest_quotes(self, symbols: list[str]) -> dict[str, QuoteData]: ...
    async def get_benchmark_history(self, symbol: str, start: date, end: date) -> list[CandleData]: ...
```

**Reliability controls (mandatory in Phase 1):**
- **Batch downloading:** Fetch NIFTY 50 in chunks of 10–15 tickers via `yf.download(..., threads=False)` instead of 50 sequential requests.
- **Retry & jitter:** Exponential backoff (e.g., 2s → 5s → 12s) with jitter on HTTP 429 / timeouts / empty frames.
- **Circuit breaker:** After 3 consecutive failures for a symbol or batch, mark `data_status = STALE` and record a `system_events` entry—never retry infinitely.
- **OHLC sanity checks:** Reject candles where `high < max(open, close)`, `low > min(open, close)`, `open <= 0`, `close <= 0`, or `volume < 0`. Flag single-day jumps `> 20%` as potential split/unadjusted data anomalies.
- **Corporate actions:** Yahoo prices are split-adjusted even with `auto_adjust=False`. On a split or bonus, re-fetch that stock's full history and adjust open quantity, entry, stop and target in one transaction.
- **Split & dividend handling:** Fetch `auto_adjust=False` and store raw OHLC alongside `adj_close` and split/dividend metadata so open orders and entry prices stay interpretable and equity curves stay accurate.
- **Persistence-first caching:** Store every valid daily candle in PostgreSQL with unique key `(provider, symbol, interval, candle_date)`. Re-fetch validated candles only after a corporate action, keeping the old version for audit.
- **Market calendar awareness:** Maintain an NSE holiday table in PostgreSQL (`market_calendar`); skip trading decision cycles on weekends and holidays.

### 4.2 Free RSS-First News Aggregator

**Primary feeds (configurable in DB/YAML):**
1. **Google News RSS (per-stock & market-wide):** `https://news.google.com/rss/search?q=<COMPANY_NAME>+NSE+stock&hl=en-IN&gl=IN&ceid=IN:en`
2. **Financial RSS feeds:** Economic Times Markets, Livemint Markets, Business Standard Markets.

**Pipeline:**
1. Fetch with `httpx.AsyncClient` (conditional `ETag` / `If-Modified-Since`, strict 10s timeout, per-domain rate limit).
2. Parse via `feedparser`; normalize `published_at` to UTC (store original timezone string separately if available).
3. **Two-stage deduplication:**
   - Exact canonical URL hash (strip `utm_*` and tracking params).
   - Normalized headline similarity (`rapidfuzz` token-set ratio `>= 85` within a 48-hour window) to collapse syndicated duplicates.
4. **Entity linking:** Match headlines/summaries against `stocks` table (`symbol`, `company_name`, curated `aliases` list) and assign a deterministic `relevance_score`.
5. **Point-in-time safety:** For every research run and replay, only expose articles with `published_at <= snapshot_cutoff_utc` **and** `fetched_at <= snapshot_cutoff_utc`.
6. **Prompt-injection hardening:** Wrap all news titles/summaries inside explicit untrusted-data delimiters when passed to LLMs; strip HTML tags and control characters.

### 4.3 Multi-Provider Free LLM Router

Define a thin `LLMRouter` service (using LiteLLM or native async SDK adapters) with ordered fallback:

| Priority | Provider | Suggested Free-Tier Role | Fallback Condition |
| --- | --- | --- | --- |
| 1 | **Gemini AI Studio** | Primary structured JSON & large-context research | HTTP 429, timeout, invalid schema, quota exhausted |
| 2 | **Groq** | Fast secondary failover for Bull/Bear/Judge nodes | HTTP 429, timeout, invalid schema |
| 3 | **Ollama (local)** | Optional offline last-resort fallback (e.g., `qwen2.5` / `llama3.1`) | If `OLLAMA_ENABLED=true` |

**Token & quota discipline:**
- Check current Gemini and Groq free-tier limits before fixing token budgets.
- Enforce a per-run token budget (`MAX_LLM_TOKENS_PER_RUN`, `MAX_LLM_CALLS_PER_RUN`).
- Cache prompt-hash → validated JSON responses in `llm_response_cache` so reruns, debugging, and replays cost 0 tokens.
- Log provider name, model ID, latency, token count, and prompt version in `agent_runs`.
- Strict Pydantic validation with **at most 1 automatic repair retry**; any remaining failure falls back to `NO TRADE` with reason logged.

---

## 5. Two-Stage AI Trader (LangGraph Bull-vs-Bear Debate)

Running deep multi-agent analysis on all 50 NIFTY stocks wastes free-tier quotas. Use a **deterministic funnel first**:

### Stage 1: Deterministic Scanner (0 LLM tokens)
Computes indicators for all 50 stocks from cached daily candles:
- `EMA 20`, `EMA 50`, `RSI (14)`, `ATR (14)`, `20-day avg volume`, `volume ratio`, `5-day & 20-day returns`, distance to 52-week high/low.
- Scores and selects **top 5–8 candidates** (configurable `SHORTLIST_SIZE`) plus any **currently open AI positions** (always reviewed so exits/holds are never missed).
- Scoring mixes trend/momentum signals, volatility regime, **news recency/count**, and open-position status.

### Stage 2: LangGraph Workflow (only on Market Context + Shortlist)

```mermaid
flowchart LR
    CTX["Market Context Node\n(NIFTY 50 regime + gaps)"] --> PAR["For each shortlisted stock"]
    PAR --> BULL["Bull Case Agent\n(Upside evidence + news IDs)"]
    PAR --> BEAR["Bear Case Agent\n(Downside risks + counter-evidence)"]
    BULL --> JUDGE["Decision Judge Agent\n(BUY / SELL / HOLD / NO TRADE)"]
    BEAR --> JUDGE
    JUDGE --> VAL["Pydantic Validator\n(Evidence IDs must exist in snapshot)"]
    VAL --> RISK["Deterministic Risk Engine\n(Not an LLM)"]
```

**Structured Decision Schema (`AgentDecisionOutput`):**
```json
{
  "symbol": "TCS.NS",
  "action": "BUY",
  "decision_timestamp": "2026-12-24T18:00:00+05:30",
  "thesis": "Concise thesis grounded in snapshot data.",
  "bull_arguments": ["..."],
  "bear_arguments": ["..."],
  "invalidating_conditions": ["Close below EMA50 or negative earnings revision"],
  "cited_news_item_ids": [101, 108],
  "market_snapshot_id": "snap-uuid",
  "entry_rule": "NEXT_SESSION_OPEN",
  "stop_loss": 3950.0,
  "target": 4250.0,
  "confidence": 0.68,
  "uncertainties": ["Pending sector macro data"]
}
```

**Citation integrity check:** Deterministic code verifies that every ID in `cited_news_item_ids` actually exists inside the run's frozen snapshot. Hallucinated citations force `NO TRADE` or flag the decision as `INVALID_EVIDENCE`.

---

## 6. Paper Execution, Risk & Accounting Engine

### 6.1 Three Separate Portfolios per Competition
Every `competition_id` initializes three isolated portfolios with equal starting capital (default `₹1,00,000`):
- `HUMAN`
- `AI`
- `BENCHMARK_NIFTY50` (buys as many whole `NIFTYBEES.NS` units as cash allows on Day 1, same cost rules; exempt from position and risk caps)

### 6.2 Conservative Fill Rules
1. **No retroactive fills:** Decisions made on day `T` (or after market close on `T`) can only execute at day `T+1` open (`NEXT_SESSION_OPEN`).
2. **Limit orders (valid for day `T+1` only):** BUY at limit `L`: if `open <= L`, fill at `open`; else if `low <= L`, fill at `L`; else expire. SELL mirrors this. No slippage is added to limit fills.
3. **Stop-loss & target resolution:**
   - **Gap-through stop-loss:** If a day's `open <= stop_loss` (for a long), fill at **`open`**, not at `stop_loss` (models real overnight gap risk).
   - **Same-candle ambiguity:** If a daily candle touches *both* `stop_loss` and `target`, assume the **adverse outcome (stop-loss) hit first**.
4. **Missing data:** If the execution session's OHLC candle is missing, leave the order `PENDING_DATA`, never invent a fill price.
5. **Entry gaps:** Cancel a BUY if `open <= stop_loss` or `open >= target`.
6. **Entry day:** SL/target checks apply from the entry candle onward.

### 6.3 Simple Pluggable Cost Model (`ChargeCalculator`)
```python
class ChargeCalculator(Protocol):
    def estimate_trade_costs(self, side: OrderSide, quantity: int, fill_price: Decimal) -> CostBreakdown: ...
```
- **V1 implementation (`FlatCostCalculator`):**
  - Slippage: `0.10%` adverse adjustment on fill price (configurable via settings).
  - Brokerage/charges: flat `₹20` per filled order (configurable).
- **Future extension (`NSEDeliveryChargeCalculator`):** Drop-in replacement adding dated STT, exchange txn fees, SEBI turnover fee, stamp duty, GST, and DP charges without altering execution or ledger code.

### 6.4 Position Sizing & Risk Guardrails (Identical for Human & AI)

| Parameter | Default | Enforcement |
| --- | --- | --- |
| Starting capital | `₹1,00,000` | Per portfolio |
| Risk budget per trade | `0.5%` of equity | Includes fees and slippage (formula below) |
| Max single-position exposure | `35%` of equity | Hard cap |
| Max daily portfolio loss | `2%` of equity | Blocks new BUYs for the day |
| Max open positions | `3` | Hard cap |
| Max new orders per day | `5` | Hard cap |
| Stop-loss on BUY | Required | Reject BUY without valid `stop_loss < entry` |
| Affordability check | `qty * est_fill + est_charges <= available_cash` | Prevents negative cash |

**Sizing formula**

```text
per_share_risk = (entry - stop) + 0.001 * (entry + stop)
qty = floor((risk_amt - 40) / per_share_risk)
```

Then apply the exposure and affordability caps. `qty < 1` means `NO TRADE`. At fill time, recompute with the actual open and use the smaller quantity.

### 6.5 Append-Only Cash Ledger
Never mutate a `cash_balance` float directly. Every cash movement creates an immutable row in `portfolio_cash_ledger` (`INITIAL_DEPOSIT`, `BUY_DEBIT`, `SELL_CREDIT`, `CHARGE_DEBIT`, `DIVIDEND_CREDIT`). Available cash is reconciled against ledger sum inside PostgreSQL transactions (`SELECT ... FOR UPDATE` on portfolio row).

---

## 7. Lightweight Historical Replay / Backtest Mode

Use the **exact same execution, risk, indicator, and ledger services** with a pluggable clock (`SimulationClock`):

- **Live mode:** `clock.now()` returns current UTC time; scheduler triggers runs once/twice daily on NSE trading days.
- **Replay mode:** Iterates over historical trading dates `[start_date, end_date]` strictly in chronological order:
  - At date `T`, builds a point-in-time snapshot using only candles `<= T` and news `<= T` cutoff (if historical RSS exists).
  - Executes pending orders from `T-1` at date `T`'s open.
  - Evaluates stops/targets against date `T`'s OHLC.
  - Runs AI decision pipeline in one of three modes:
    1. `RULE_BASED_BASELINE` (0 LLM tokens — validates engine & risk rules fast).
    2. `CACHED_LLM` (reuses stored decisions from `llm_response_cache` — 0 tokens).
    3. `LIVE_LLM` (runs real LLM calls for a short date range, e.g., 5–10 days, respecting quota).
  - Writes results into an isolated `competition_id` tagged `mode = 'REPLAY'`.

**Evaluation limit:** An LLM may already know what happened on past dates, so `CACHED_LLM` and `LIVE_LLM` replays test the pipeline only. Judge AI performance on live forward runs.

This gives immediate confidence in accounting, gap-through stops, and cost math before waiting months for live observations.

---

## 8. Advanced Evaluation & Calibration Metrics

Beyond raw rupee P&L, track per portfolio (`HUMAN`, `AI`, `BENCHMARK_NIFTY50`):

- **Return & Alpha:** Net cumulative return, daily return series, excess return (alpha) vs NIFTY 50 benchmark.
- **Risk-adjusted metrics:** Annualized volatility, Sharpe ratio (vs configurable Indian risk-free rate, e.g. 6.5%), Sortino ratio, Maximum drawdown & drawdown duration, Calmar ratio.
- **Trade quality:** Win rate, profit factor, expectancy per trade, avg win / avg loss, avg holding period, total costs paid as % of gross profit.
- **AI Confidence Calibration (Brier-style tracking):** Bucket AI decisions by confidence (e.g., 0.5–0.6, 0.6–0.75, 0.75+) and measure actual win rate per bucket to detect overconfidence.
- **Sample-size guard:** Prominently display `n` (closed trades & trading days) and mark results "Statistically Insufficient" until minimum thresholds are met (e.g., `>= 20` trading days or `>= 15` closed trades).

---

## 9. Scheduling, Idempotency & Alignment With Existing Repo

### 9.1 Existing Backend Scaffold Alignment (`f:\agentic-trading\backend`)
Your repository already provides a clean async FastAPI template (`SQLAlchemy 2.0` + `asyncpg` + `Alembic` + `JWT auth` + `strict mypy` + `ruff`). Map V2 modules directly into this structure:

```text
backend/app/
  api/v1/endpoints/
    auth.py              # existing
    users.py             # existing
    market.py            # stocks, candles, quotes, status, benchmark
    news.py              # shared snapshot news feed & detail
    competitions.py      # create/switch competitions, live vs replay
    runs.py              # trigger daily/replay runs, run logs & snapshot hash
    decisions.py         # human blind submit, AI decisions (sealed until submit)
    orders.py            # paper orders & cancels
    portfolios.py        # summaries, ledger, positions, compare vs NIFTY 50
    analytics.py         # daily table, equity curves, Sharpe/drawdown, calibration
  core/
    config.py            # existing + trading/LLM/RSS settings
    market_calendar.py   # NSE holidays & trading-day math
    clock.py             # SystemClock (live) & SimulationClock (replay)
    scheduler.py         # APScheduler + Postgres advisory lock
  services/
    market_data/         # base.py (Protocol), yfinance_provider.py, validation.py
    news/                # rss_provider.py, dedup.py, entity_linker.py
    analysis/            # indicators.py, scanner.py, snapshot_builder.py
    llm/                 # router.py (Gemini -> Groq -> Ollama), cache.py
    agents/              # graph.py (LangGraph), nodes/ (context, bull, bear, judge)
    trading/             # risk.py, charges.py (FlatCostCalculator), execution.py, ledger.py
    replay/              # runner.py (reuses trading + snapshot services)
  models/                # SQLAlchemy 2.0 async models
  schemas/               # Pydantic v2 request/response & LLM output schemas
  crud/                  # Async repositories (extending existing base.py)
  controllers/           # Orchestration layer matching existing template style
```

> **Note on `requirements.txt`:** `celery` and `redis` exist in the template's `requirements.txt` but are **not required for V1**. Keep them unused or remove them and add `apscheduler`, `yfinance`, `pandas`, `feedparser`, `rapidfuzz`, `langgraph`, `google-genai` (or `litellm`), and `groq`.

### 9.2 Scheduler & Locking
- Run **APScheduler** (`AsyncIOScheduler`) inside FastAPI lifespan (`app/main.py`).
- Before executing any scheduled or manual run, acquire a **PostgreSQL advisory lock** (`pg_try_advisory_lock`) and insert a `research_runs` row with unique key `(competition_id, trade_date, run_slot)`.
- Suggested IST schedule (configurable):
  - **Morning Run (08:30 IST):** Check holiday calendar → ingest overnight RSS → publish watchlist and a reminder of the 09:00 deadline. No fills.
  - **Evening Run (18:00 IST):** Fetch finalized candles + new RSS → fill pending orders at that day's open → check SL/target → mark-to-market all 3 portfolios → freeze snapshot → run Scanner + AI Trader → save sealed decisions → update metrics.
- **Hosting & catch-up:** Jobs are missed if the backend machine is off. Host it, or run missed jobs in date order on startup. A catch-up run never accepts late decisions.

---

## 10. Database Schema Highlights (PostgreSQL)

Key additions/refinements beyond V1:

- **Competition & Isolation:** `competitions` (`id`, `name`, `mode` [`LIVE` | `REPLAY`], `starting_capital`, `cost_config_json`, `risk_config_json`, `blind_mode_enabled`, `status`). Every portfolio, run, order, and snapshot is scoped to a `competition_id`.
- **Universe:** `universe_constituents` (`universe_version`, `symbol`, `effective_from`, `effective_to`).
- **Frozen Snapshots:** `market_snapshots` (`id`, `competition_id`, `trade_date`, `cutoff_utc`, `snapshot_hash`, `universe_version`, `data_warnings_json`). Join table `snapshot_news_items` binds the exact news IDs visible at decision time.
- **LLM Traceability & Cache:** `llm_response_cache` (`prompt_hash`, `provider`, `model`, `response_json`, `created_at`) and `agent_runs` (`id`, `run_id`, `symbol`, `node_name`, `provider`, `model`, `prompt_version`, `tokens_in`, `tokens_out`, `latency_ms`, `status`).
- **Ledger & Execution:** `portfolios` (with `owner_type`: `HUMAN` | `AI` | `BENCHMARK`), `portfolio_cash_ledger` (immutable), `orders`, `order_fills`, `positions`, `trades`, `risk_checks`.
- **Evaluation:** `portfolio_snapshots` (daily equity, cash, unrealized/realized P&L, benchmark equity, drawdown), `daily_performance`, `system_events`.
- **Calibration:** `decision_outcomes` linking each sealed `agent_decisions` / `human_decisions` row to realized 5d/10d/closed return for confidence calibration.

---

## 11. React Native (Expo) App Scope

Keep the mobile app a clean thin client consuming the FastAPI REST API (no API keys, no business logic, no direct scraping):

1. **Home:** Market freshness badge, Human vs AI vs NIFTY 50 snapshot cards, data warnings banner, last sync time, manual "Run Analysis" button (auth-protected).
2. **Markets:** NIFTY 50 search/filter, daily candlestick + Volume + EMA 20/50 + RSI 14 chart, related news, watchlist toggle.
3. **Compete:** Side-by-side Human vs AI vs NIFTY 50 cards, sealed-state indicator ("AI decided — submit yours to reveal"), daily leaderboard, comparison equity curve, calibration chart.
4. **News:** Shared snapshot news feed, ticker filter, publisher & original timestamp, source URL link, clearly labeled summary.
5. **Portfolio:** Portfolio switcher, cash/ledger audit, open positions with SL/target distance, closed trades with flat cost breakdown, daily P&L chart, replay-mode badge when viewing historical backtests.

---

## 12. Security, Testing & Hardening Checklist

### Security
- Store all LLM keys & JWT secrets in `.env` (never committed, never in React Native).
- Protect `POST /runs`, `POST /competitions`, and reset endpoints with existing JWT auth.
- Treat RSS text as untrusted input (sanitize HTML, isolate in prompts, never allow tool execution from text).
- Global `AI_PAUSED` kill switch in settings.

### Mandatory Test Cases (Pytest + Async SQLAlchemy)
1. `yfinance` returns HTTP 429 / empty DataFrame → retry backoff → circuit breaker → `STALE` flag, no crash.
2. Invalid OHLC candle (`high < low`) rejected by validation.
3. Duplicate syndicated RSS headlines collapsed; `published_at > cutoff_utc` excluded.
4. Gemini 429 triggers automatic failover to Groq and logs provider switch.
5. Malformed LLM JSON or hallucinated `news_item_id` degrades cleanly to `NO TRADE`.
6. AI attempts to violate max positions, daily loss cap, or missing stop-loss → rejected by deterministic `RiskValidator`.
7. Gap-down open below stop-loss fills at `open`, not at `stop_loss`.
8. Same-candle touch of both SL and target resolves conservatively to SL first.
9. Missing `T+1` open candle keeps order `PENDING_DATA` without inventing a fill.
10. Cash ledger sum matches `current_cash` after sequences of buys, sells, fees, and cancellations.
11. Concurrent scheduler trigger blocked by PostgreSQL advisory lock.
12. Historical replay produces deterministic, identical equity curves when re-run with cached decisions.
13. A submission after 09:00 IST becomes `NO TRADE`.
14. A split adjusts open positions without changing their value.
15. A BUY that gaps past the SL or target is cancelled.

---

## 13. Phased Development Roadmap (Ready to Start)

### Phase 1 — Foundation & Hardened Market Data
- Clean up `requirements.txt` (defer Celery/Redis; add APScheduler, yfinance, pandas, feedparser, rapidfuzz, langgraph, google-genai, groq).
- Implement `competitions`, `stocks`, `market_calendar`, `universe_constituents`, `market_candles`, `market_snapshots`, `system_events` models + Alembic migration.
- Build `YFinanceProvider` with batching, backoff, OHLC checks, and `^NSEI` + `NIFTYBEES.NS` fetch.
- Build indicator calculator (EMA20/50, RSI14, ATR14, volume ratio) and market endpoints.
- **Exit check:** Fetch, validate, persist, and serve NIFTY 50 daily candles + indicators with freshness status.

### Phase 2 — Paper Trading Engine & Replay Harness
- Implement `portfolios`, `portfolio_cash_ledger`, `orders`, `order_fills`, `positions`, `trades`, `risk_checks`.
- Build `FlatCostCalculator`, `RiskValidator`, `ExecutionEngine` (next-session open, gap-through SL, adverse tie-break), and `SimulationClock`.
- Build lightweight `ReplayRunner` (rule-based baseline mode first).
- Build one minimal Expo screen to view candles and submit a decision, with the 09:00 deadline enforced by the API.
- **Exit check:** Pass ledger reconciliation tests and replay 60 trading days cleanly with Human + NIFTY 50 benchmark.

### Phase 3 — Free RSS News & Frozen Snapshots
- Build RSS aggregator (Google News RSS + financial RSS feeds), URL/fuzzy deduplicator, and entity linker.
- Build `SnapshotBuilder` that freezes candles + news IDs + SHA-256 `snapshot_hash`.
- **Exit check:** Human and AI can query the exact same immutable point-in-time snapshot.

### Phase 4 — LLM Router & LangGraph Bull/Bear AI Trader
- Build `LLMRouter` (Gemini free tier → Groq free tier → optional Ollama) with `llm_response_cache` and token budget.
- Build deterministic Scanner (50 → top 5–8) + LangGraph workflow (Market Context → Bull → Bear → Judge → Pydantic & citation validator).
- Wire sealed blind decisions until human submits.
- **Exit check:** Complete end-to-end daily run + replay test with cached LLM outputs.

### Phase 5 — Analytics, Scheduler & React Native App
- Implement APScheduler + Postgres advisory lock + morning/evening IST jobs.
- Add Sharpe, Sortino, drawdown, alpha vs NIFTY 50, sample-size guards, and AI confidence calibration endpoints.
- Build the 5-tab React Native (Expo) client against the documented REST API.
- **Exit check:** Complete daily loop from mobile app with zero manual DB edits.

---

## 14. V2 Definition of Done

- All 3 portfolios (`HUMAN`, `AI`, `BENCHMARK_NIFTY50`) run independently with identical starting capital, frozen snapshot hash, execution rules, and flat cost model.
- `yfinance` and RSS outages degrade gracefully with visible warnings and never corrupt the ledger.
- Gemini → Groq failover works automatically and token usage is cached and bounded.
- Replay mode reproduces historical simulations deterministically with point-in-time data (engine validation, not proof of AI skill).
- Every decision, citation, risk check, fill, and charge is auditable end to end.
- Total recurring data & AI API cost remains **₹0**.