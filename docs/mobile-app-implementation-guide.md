# Mobile App Implementation Guide

A complete, backend-verified blueprint for building a mobile app (React Native / Expo or Flutter) on top of the **Agentic Paper Trading Platform** backend (`/api/v1`).

---

## 1. Backend Contract & Core Rules

- **Base URL:** `https://<host>/api/v1`
  - Local dev (iOS Simulator / web): `http://localhost:8000/api/v1`
  - Android emulator: `http://10.0.2.2:8000/api/v1`
  - Physical device: `http://<your-lan-ip>:8000/api/v1`
- **Standard Response Envelope** (all non-list endpoints):
  ```json
  {
    "success": true,
    "data": { "...": "..." },
    "message": "OK",
    "error": null
  }
  ```
- **Paginated List Envelope** (all pure list endpoints):
  ```json
  {
    "success": true,
    "data": [ "..." ],
    "meta": {
      "total": 42,
      "page": 1,
      "limit": 20,
      "total_pages": 3,
      "skip": 0,
      "has_next": true,
      "has_prev": false
    },
    "message": "OK",
    "error": null
  }
  ```
- **Error Handling:** Always branch on `error.code` (machine-readable codes such as `SNAPSHOT_NOT_FOUND`, `DEADLINE_PASSED`, `STOCK_NOT_FOUND`), never by string-matching `message`.
- **Auth:** JWT Bearer token (`Authorization: Bearer <access_token>`). Store access and refresh tokens securely (Keychain / Keystore / `expo-secure-store`), never in plain AsyncStorage.
  - Note: `POST /api/v1/auth/login` uses `application/x-www-form-urlencoded` (OAuth2 password flow) where `username` is the user's **email**.
  - Note: There is currently **no self-registration endpoint** (`/auth/register`). Users are provisioned via admin/seed script.
- **Timezone:** All backend timestamps are UTC. Convert to **IST (`Asia/Kolkata`)** in the UI (`09:00 IST` human trade deadline, `09:15–15:30 IST` NSE session).
- **Money Precision:** Never calculate cash balances, fees, slippage, or P&L with floating-point math on the client. Treat backend values (returned as decimal strings/numbers) as the source of truth.
- **Lean Data Storage:** Only tracked stocks (traded by Human, AI, or benchmark) persist historical candles in PostgreSQL. Untracked stocks are previewed live without DB writes.
- **HTTP Timeouts:** Configure higher client timeouts (`60–120s`) for synchronous heavy calls:
  - `GET /api/v1/market/nifty50?refresh=true` (~40–50s on cold refresh)
  - `POST /api/v1/news/sync`
  - `POST /api/v1/agents/runs` (LangGraph Bull/Bear LLM debate)
  - `POST /api/v1/replay/run`

---

## 2. Full End-to-End Daily Flow

```mermaid
flowchart TD
    A["App Start / Splash"] --> B{"Valid Token?"}
    B -- No --> C["POST /auth/login"]
    B -- Yes --> D["GET /users/me + GET /market/status"]
    C --> D

    D --> E["Home Tab: Active Competition & 09:00 IST Countdown"]
    E --> F["One-Time Setup: POST /competitions + init-portfolios"]

    subgraph DAILY["Daily Trading & Manual AI Flow"]
        G1["1. POST /news/sync"] --> G2["2. POST /snapshots (save snapshot_id)"]
        G2 --> G3["3. POST /agents/runs (AI Bull/Bear debate)"]
        G3 --> H["GET /agents/competitions/{id}/sealed-status"]
        H --> I{"Sealed?"}
        I -- Yes --> J["User Submits: POST /trading/decisions (before 09:00 IST)"]
        J --> K["GET /agents/competitions/{id}/decisions (AI Revealed!)"]
        I -- No --> K
    end

    E --> G1
    K --> L["EOD / Next Session: POST /trading/competitions/{id}/process-session"]
    L --> M["Portfolio Summary, Ledger, Positions & Analytics"]
```

---

## 3. Recommended App Navigation (5 Tabs)

| Tab | Primary Purpose | Key Screens |
| :--- | :--- | :--- |
| **Home** | Daily command center | `09:00 IST` countdown, Run AI Today button, blind-mode status card, active competition summary |
| **Market** | Watchlist, charts & news | NIFTY 50 list, search, stock detail (live vs. tracked), indicators, global & stock news |
| **Trade** | Competitions & paper trading | Competitions list/create, decision/order ticket, positions, orders, trades, cash ledger |
| **AI Lab** | AI transparency & backtesting | Agent runs list, Bull/Bear debate detail, call logs, reveal view, historical replay runner |
| **Analytics** | Performance & settings | Equity curve, Human vs. AI leaderboard, AI calibration, scheduler status, profile/logout |

---

## 4. Complete Request Payloads (Copy-Paste Reference)

### A. Login (`application/x-www-form-urlencoded`)
`POST /api/v1/auth/login`
```text
username=you@example.com&password=yourpassword
```

### B. Create Competition & Initialize Portfolios
1. `POST /api/v1/competitions`
```json
{
  "name": "December Live Arena",
  "description": "Human vs AI daily paper trading",
  "mode": "LIVE",
  "starting_capital": "100000.00",
  "blind_mode_enabled": true,
  "status": "ACTIVE"
}
```
2. `POST /api/v1/trading/competitions/{competition_id}/init-portfolios`
```json
{}
```
Creates the `HUMAN`, `AI`, and `BENCHMARK` portfolios once per competition.

### C. Manual "Run AI Today" Flow (Single Mobile Button → 3 Sequential Calls)
Wire one **“Run AI Today”** button in the mobile app with step-by-step progress UI (*"1/3 Syncing news… → 2/3 Freezing snapshot… → 3/3 Running AI debate…"*):

1. **Sync latest RSS news** — `POST /api/v1/news/sync`
   ```json
   {}
   ```
   *(Optional: `feed_urls`, `max_items_per_feed`, `similarity_threshold`.)*

2. **Freeze today's point-in-time snapshot** — `POST /api/v1/snapshots`
   ```json
   {
     "competition_id": "<competition_uuid>",
     "trade_date": "2026-12-26",
     "cutoff_utc": "2026-12-26T09:48:00Z",
     "lookback_hours": 72,
     "candle_limit": 300
   }
   ```
   *(Optional: pass `"symbols": ["TCS.NS", "RELIANCE.NS"]` to scope the snapshot; otherwise uses tracked/active stocks + benchmark + index.)*
   Save `data.id` as `snapshot_id`.

3. **Run AI scanner + LangGraph Bull/Bear debate** — `POST /api/v1/agents/runs`
   ```json
   {
     "competition_id": "<competition_uuid>",
     "snapshot_id": "<snapshot_id_from_step_2>",
     "execution_date": "2026-12-28",
     "max_candidates": 5,
     "use_cache": true,
     "dry_run": false
   }
   ```
   - `execution_date`: next NSE trading day the decision executes on.
   - `max_candidates` (`1–12`): caps how many stocks enter the Bull/Bear debate.
   - `dry_run: true`: preview AI output without saving a real decision.

### D. Submit Human Decision (Before `09:00 IST`)
`POST /api/v1/trading/decisions`
```json
{
  "competition_id": "<competition_uuid>",
  "symbol": "TCS.NS",
  "action": "BUY",
  "decision_date": "2026-12-26",
  "execution_date": "2026-12-28",
  "order_type": "MARKET_NEXT_OPEN",
  "reference_price": "4120.50",
  "stop_loss": "3980.00",
  "target_price": "4380.00",
  "quantity": 5,
  "confidence": "0.72",
  "thesis": "Strong support near EMA20 with positive deal-win news."
}
```
- `BUY` **requires** `stop_loss` (strictly below `limit_price` / `reference_price`).
- Automatically tracks the symbol and syncs its 30-day candles in PostgreSQL if not tracked yet.
- For `HOLD` / `NO_TRADE`, `symbol` and `stop_loss` are optional.

### E. Queue Direct Paper Order
`POST /api/v1/trading/orders`
```json
{
  "portfolio_id": "<human_portfolio_uuid>",
  "symbol": "TCS.NS",
  "side": "BUY",
  "order_type": "MARKET_NEXT_OPEN",
  "reference_price": "4120.50",
  "stop_loss": "3980.00",
  "target_price": "4380.00",
  "quantity": 5
}
```

### F. Process Trading Session (Fills, SL/Target Exits & Mark-to-Market)
`POST /api/v1/trading/competitions/{competition_id}/process-session`
```json
{
  "trade_date": "2026-12-28"
}
```

### G. Run Historical Replay (Isolated `REPLAY` Competition)
`POST /api/v1/replay/run`
```json
{
  "name": "Q4 Baseline Replay",
  "start_date": "2026-10-01",
  "end_date": "2026-10-31",
  "symbols": ["TCS.NS", "INFY.NS", "RELIANCE.NS"],
  "benchmark_symbol": "NIFTYBEES.NS",
  "starting_capital": "100000.00",
  "mode": "RULE_BASED_BASELINE"
}
```
`mode` options: `RULE_BASED_BASELINE` | `CACHED_LLM` | `LIVE_LLM`.

---

## 5. Complete API Reference

| Domain | Method & Path | Auth | Purpose |
| :--- | :--- | :---: | :--- |
| **Auth** | `POST /api/v1/auth/login` | No | OAuth2 login; returns access + refresh tokens |
| | `POST /api/v1/auth/refresh` | No | Refresh token pair |
| **Users** | `GET /api/v1/users/me` | Yes | Get current user profile |
| | `PUT /api/v1/users/me` | Yes | Update current user profile |
| **Market** | `GET /api/v1/market/nifty50` | No | DB-cached NIFTY 50 list + prices (`?search=`, `?sector=`, `?include_prices=`, `?refresh=`) |
| | `GET /api/v1/market/stocks` | No | Search tracked DB stocks + untracked catalog (`?search=`, `?sector=`, `?skip=`, `?limit=`) |
| | `GET /api/v1/market/stocks/{symbol}` | No | Tracked stock detail (`404` if untracked) |
| | `GET /api/v1/market/stocks/{symbol}/candles` | No | Stored daily OHLCV candles (`?interval=1d&start_date=&end_date=&limit=365`) |
| | `GET /api/v1/market/stocks/{symbol}/indicators` | No | Deterministic indicators from DB candles (`?limit=300`) |
| | `GET /api/v1/market/stocks/{symbol}/live` | No | **Read-only** live candles + indicators from `yfinance` (`?days=30`, range `5–365`, zero DB writes) |
| | `GET /api/v1/market/quotes` | No | Live quotes (`?symbols=TCS.NS,INFY.NS`) |
| | `GET /api/v1/market/benchmark` | No | `NIFTYBEES.NS` & `^NSEI` series + indicators (`?limit=120`) |
| | `GET /api/v1/market/status` | No | Freshness health, stale symbols, `is_trading_day_today` |
| | `GET /api/v1/market/calendar` | No | NSE trading days / holidays (`?start_date=&end_date=&holidays_only=true`) |
| | `POST /api/v1/market/seed-universe` | Yes | Idempotently seed universe & 2026 NSE holidays |
| | `POST /api/v1/market/sync` | Yes | Sync tracked stocks or explicit `symbols` |
| **News** | `GET /api/v1/news` | No | Paginated deduplicated RSS news (`?symbol=&cutoff_utc=&lookback_hours=&skip=&limit=`) |
| | `GET /api/v1/news/{news_id}` | No | Single article with linked symbols |
| | `POST /api/v1/news/sync` | Yes | Fetch, sanitize, dedup, skip unlinked & link RSS feeds |
| **Snapshots** | `POST /api/v1/snapshots` | Yes | Freeze immutable SHA-256 point-in-time snapshot |
| | `GET /api/v1/snapshots` | No | List snapshots (`?competition_id=&trade_date=&skip=&limit=`) |
| | `GET /api/v1/snapshots/{snapshot_id}` | No | Snapshot detail with asset states & news IDs |
| | `GET /api/v1/snapshots/{snapshot_id}/news` | No | Pinned news articles inside snapshot |
| **Competitions** | `POST /api/v1/competitions` | Yes | Create `LIVE` or `REPLAY` competition |
| | `GET /api/v1/competitions` | No | List competitions (`?mode=&status=&skip=&limit=`) |
| | `GET /api/v1/competitions/{competition_id}` | No | Competition detail |
| | `PATCH /api/v1/competitions/{competition_id}` | Yes | Update competition metadata/config |
| **Trading** | `POST /api/v1/trading/competitions/{competition_id}/init-portfolios` | Yes | Initialize `HUMAN`, `AI`, `BENCHMARK` portfolios |
| | `GET /api/v1/trading/competitions/{competition_id}/portfolios` | No | List the competition's portfolios |
| | `GET /api/v1/trading/portfolios/{portfolio_id}/summary` | No | Cash, equity, P&L, ledger reconciliation |
| | `GET /api/v1/trading/portfolios/{portfolio_id}/ledger` | No | Immutable cash ledger entries (`ledger_sum`, `reconciled`) |
| | `GET /api/v1/trading/portfolios/{portfolio_id}/positions` | No | Open or closed positions (`?status=`) |
| | `GET /api/v1/trading/portfolios/{portfolio_id}/trades` | No | Closed round-trip trades (`?skip=&limit=`) |
| | `GET /api/v1/trading/portfolios/{portfolio_id}/snapshots` | No | Daily equity curve snapshots |
| | `POST /api/v1/trading/decisions` | Yes | Submit human decision (enforces `09:00 IST` deadline + auto-tracks stock) |
| | `GET /api/v1/trading/decisions` | No | List decisions (`?competition_id=&portfolio_id=&skip=&limit=`) |
| | `POST /api/v1/trading/orders` | Yes | Queue validated paper order |
| | `GET /api/v1/trading/orders` | No | List orders (`?portfolio_id=&competition_id=&status=&skip=&limit=`) |
| | `POST /api/v1/trading/orders/{order_id}/cancel` | Yes | Cancel pending order |
| | `POST /api/v1/trading/competitions/{competition_id}/process-session` | Yes | Run fills, SL/target exits, MTM |
| **Agents** | `POST /api/v1/agents/runs` | Yes | Trigger AI scanner + LangGraph Bull/Bear debate |
| | `GET /api/v1/agents/runs` | No | List runs (`?competition_id=&status=&skip=&limit=`) |
| | `GET /api/v1/agents/runs/{run_id}` | No | Run detail, candidate debates & LLM call logs |
| | `GET /api/v1/agents/competitions/{competition_id}/sealed-status` | No | Safe blind-mode status (`?execution_date=YYYY-MM-DD`) |
| | `GET /api/v1/agents/competitions/{competition_id}/decisions` | No | Fetch AI decision respecting blind-mode seal (`?execution_date=YYYY-MM-DD`) |
| **Replay** | `POST /api/v1/replay/run` | Yes | Run deterministic historical replay |
| **Analytics** | `GET /api/v1/analytics/portfolios/{portfolio_id}` | No | Equity curve, Sharpe, Sortino, drawdown, trade stats |
| | `GET /api/v1/analytics/competitions/{competition_id}/leaderboard` | No | Human vs. AI vs. NIFTY 50 leaderboard with alpha |
| | `GET /api/v1/analytics/competitions/{competition_id}/calibration` | No | AI confidence calibration buckets & Brier score |
| | `GET /api/v1/analytics/scheduler/status` | No | APScheduler status & configured IST job times |

---

## 6. Phase-Wise Implementation Plan

### Phase 1: Foundation, Auth & App Shell
- **Endpoints:** `/auth/login`, `/auth/refresh`, `/users/me`, `/market/status`, `/market/calendar`.
- **Build:**
  - Typed HTTP client (Axios/Fetch) that injects Bearer tokens, unwraps `ApiResponse` / `PaginatedApiResponse`, retries `401` once via `/auth/refresh`, handles `error.code`, and supports per-endpoint timeout overrides.
  - Secure token storage + AuthContext / store.
  - Screens: **Splash**, **Login**, **Profile / Logout**.
  - Daily IST helper (`formatIST`, `countdownTo0900IST`, trading-day check from `/market/status` + `/market/calendar`).
- **Done when:** User can log in, stay signed in across app restarts, view/edit profile, and log out.

### Phase 2: Market Watchlist, Live Stock Preview & News
- **Endpoints:** `/market/nifty50`, `/market/stocks`, `/market/quotes`, `/market/stocks/{symbol}/live`, `/market/stocks/{symbol}/candles`, `/market/stocks/{symbol}/indicators`, `/market/benchmark`, `/news`, `/news/{news_id}`, `/news/sync`.
- **Build:**
  - **Market Watchlist:** Reads fast DB-cached `GET /market/nifty50`; pull-to-refresh calls `?refresh=true`; sector filter chips pass `?sector=...`.
  - **Stock Search:** Calls `GET /market/stocks?search=<query>`. **Key list items by `symbol`**, never by `id` (untracked catalog entries return `id: null`).
  - **Stock Detail:**
    - `is_tracked: true` → load DB `/candles` and `/indicators`.
    - `is_tracked: false` → call `GET /market/stocks/{symbol}/live?days=30` (zero DB writes).
    - Handle `ema_50: null` gracefully on 30-day windows, and show explicit `STALE` / `warnings` badges.
    - Embedded **Stock News** tab (`GET /news?symbol=<symbol>`).
  - **News Feed:** Paginated RSS feed with IST timestamps and linked stock chips.
- **Done when:** Users can browse NIFTY 50 prices, pull-to-refresh, search any stock, preview untracked charts live, and read stock-linked news.

### Phase 3: Competitions & Daily Paper Trading
- **Endpoints:** `/competitions`, `/trading/competitions/{id}/init-portfolios`, `/trading/competitions/{id}/portfolios`, `/trading/decisions`, `/trading/orders`, `/trading/orders/{id}/cancel`, `/trading/portfolios/{id}/*`, `/trading/competitions/{id}/process-session`.
- **Build:**
  - **Competitions List & Create:** Separate **Live** and **Replay** tabs; show capital, fees (`₹20` flat, `0.1%` slippage), and blind-mode badge. Automatically call `init-portfolios` right after creating a competition.
  - **Decision / Order Ticket:** Buy/Sell/Hold/No-Trade selector, symbol picker, qty, entry/reference price, mandatory `stop_loss` for `BUY`, optional `target_price`, thesis, and confidence slider (`0–1`).
  - **Portfolio Screen:** Summary card (cash, equity, unrealized/realized P&L, `ledger_reconciled` badge), Open Positions, Orders (with Cancel action on pending orders), Closed Trades, and read-only **Cash Ledger**.
  - **Session Processor Control:** Button (dev/manual mode) to trigger `process-session` for a `trade_date`.
- **Done when:** User can create a competition, submit a trade before `09:00 IST`, cancel pending orders, process a session, and audit the reconciled ledger.

### Phase 4: Manual AI Run, Snapshots & Blind Mode
- **Endpoints:** `/news/sync`, `/snapshots`, `/snapshots/{id}`, `/snapshots/{id}/news`, `/agents/runs`, `/agents/runs/{run_id}`, `/agents/competitions/{id}/sealed-status`, `/agents/competitions/{id}/decisions`.
- **Build:**
  - **“Run AI Today” Button (Home & AI Lab):** Runs the 3-step chain (`POST /news/sync` → `POST /snapshots` → `POST /agents/runs`) with live step progress and 120s timeout.
  - **Blind Mode Card:** Calls `sealed-status`.
    - When `sealed: true`: shows locked card (*"Submit your trade before 09:00 IST to reveal the AI's decision."*).
    - When `sealed: false`: calls `decisions` and displays Human vs. AI side-by-side (including `NO_TRADE` reasons).
  - **AI Runs List & Detail:** Status filters, expandable **Bull Case** vs. **Bear Case** debate cards, cited news ID chips, and **Run Diagnostics** (provider, tokens in/out, cache hits, latency).
- **Done when:** User can run the AI manually in one tap, inspect full Bull/Bear debates, and experience the blind-mode reveal flow.

### Phase 5: Historical Replay
- **Endpoints:** `/replay/run`.
- **Build:**
  - **Replay Setup Form:** Name, date range (`start_date`..`end_date`), symbols multi-select, capital, and mode (`RULE_BASED_BASELINE`, `CACHED_LLM`, `LIVE_LLM`).
  - **Replay Results View:** Reuses Phase 3 Portfolio, Phase 4 AI Runs, and Phase 6 Analytics screens scoped to the returned `competition_id`.
- **Done when:** User can run a replay on historical dates and inspect isolated results.

### Phase 6: Analytics, Notifications & Polish
- **Endpoints:** `/analytics/portfolios/{id}`, `/analytics/competitions/{id}/leaderboard`, `/analytics/competitions/{id}/calibration`, `/analytics/scheduler/status`.
- **Build:**
  - **Equity Curve Chart:** Portfolio vs. `NIFTYBEES.NS` benchmark.
  - **Metrics Grid:** Sharpe, Sortino, Max Drawdown, Win Rate (show *"Need 20+ samples"* when sample size < 20).
  - **Leaderboard & Calibration:** Side-by-side Human vs. AI vs. NIFTY 50 alpha, plus AI Brier score & confidence buckets.
  - **Local IST Notifications:** `08:30 IST` (prep/run AI), `08:45 IST` (15-min warning before deadline), `16:15 IST` (evening summary ready).
  - **Polish:** Skeleton loaders, empty states, offline retry banner, pull-to-refresh, dark/light theme.
- **Done when:** All 5 tabs are live with charts, comparison stats, and daily IST reminders.

---

## 7. Known Backend Notes for Mobile Devs

1. **No `/auth/register`:** Seed/create users on the backend first.
2. **Manual vs. Auto Schedule:** `SCHEDULER_ENABLED` defaults to `False` in dev. When enabled, the backend automatically syncs news at `08:30 IST` (Mon–Fri) and syncs tracked stock candles + prunes unpinned news (>30 days) at `16:15 IST` (Mon–Fri).
3. **Untracked Stock Keys:** Always use `symbol` as the React/Flutter list key on `/market/stocks` and `/market/nifty50` — untracked rows have `id: null`.
4. **Slow First Refresh:** `GET /market/nifty50?refresh=true` takes ~40–50s because it fetches all 50 tickers sequentially. Show a progress indicator and rely on the DB-cached default call (`refresh=false`) for normal opens.
5. **Client State Cache Suggestion:** Cache `calendar`, `nifty50` (last fetched timestamp), and `snapshots` locally so switching tabs feels instant.

---

## 8. Release Milestones

| Milestone | Phases | User Value |
| :--- | :--- | :--- |
| **MVP** | Phases 1, 2, 3 | Log in, browse NIFTY 50 + live charts/news, place paper trades, audit portfolio & ledger |
| **Beta** | + Phase 4 | Full Human vs. AI daily competition with 1-tap AI run, Bull/Bear debates & blind mode |
| **v1.0** | + Phases 5, 6 | Historical replay backtesting, analytics charts, leaderboard, calibration & IST reminders |
