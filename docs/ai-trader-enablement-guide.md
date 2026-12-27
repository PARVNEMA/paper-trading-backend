# AI Trader Enablement & Operations Guide

How to configure, enable, run, schedule, and monitor the **AI Trader** in `f:\agentic-trading\backend`.

---

## 1. How the AI Trader Works (Overview)

The AI Trader follows a **deterministic money, probabilistic reasoning** design:

1. **Frozen Snapshot (`/api/v1/snapshots`):** Collects stock prices, technical indicators, and RSS news up to a strict cutoff timestamp (no future peeking).
2. **Candidate Scanner:** Picks up to `SCANNER_MAX_CANDIDATES` (default `6`) stocks worth analyzing.
3. **LangGraph Bull/Bear Debate (`/api/v1/agents/runs`):** Runs structured LLM calls through the multi-provider router to argue Bull vs. Bear cases and propose a trade or `NO_TRADE`.
4. **Deterministic Validation:** Verifies every cited ID exists in the snapshot and checks risk limits. Hallucinated citations are rejected as `INVALID_EVIDENCE` / `NO_TRADE`.
5. **Blind-Mode Sealing:** Keeps the AI's decision hidden until the human submits for the day (or the `09:00 IST` deadline passes).
6. **Paper Execution:** Deterministic Python code (`Decimal` math) handles sizing, fills, slippage, fees, and the append-only cash ledger.

---

## 2. Step-by-Step: How to Enable the AI Trader

### Step 1: Configure `.env` Variables

Open your `.env` file in `f:\agentic-trading\backend\.env` and add/update the following:

#### A. Make Sure the Kill Switch Is Off
```env
AI_PAUSED=false
```
If `AI_PAUSED=true`, all AI runs are halted immediately.

#### B. Add at Least One LLM Provider
The router automatically fails over in order: **Gemini → Groq → optional Ollama**.

```env
# Primary (recommended): Google Gemini AI Studio
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-2.5-flash

# Secondary fallback: Groq
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=llama-3.3-70b-versatile

# Optional local fallback: Ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1:8b
```

#### C. Tune Safety & Cost Caps (Defaults Shown)
```env
LLM_TIMEOUT_SECONDS=30.0
MAX_LLM_CALLS_PER_RUN=24
MAX_LLM_TOKENS_PER_RUN=60000
SCANNER_MAX_CANDIDATES=6
LLM_CACHE_ENABLED=true
```
- Keep `LLM_CACHE_ENABLED=true` so re-running the same prompt/snapshot (especially during replays) costs **0 tokens**.

#### D. Enable Automatic Daily Scheduling (Optional)
By default, automatic scheduling is **disabled** (`SCHEDULER_ENABLED=false`). To turn on daily automatic runs:

```env
SCHEDULER_ENABLED=true
SCHEDULER_MORNING_HOUR_IST=8
SCHEDULER_MORNING_MINUTE_IST=30
SCHEDULER_EVENING_HOUR_IST=16
SCHEDULER_EVENING_MINUTE_IST=15
```

All schedule times are interpreted in **IST (`Asia/Kolkata`)**.

---

### Step 2: Run Database Migrations & Start the Backend

```powershell
alembic upgrade head
uvicorn app.main:app --reload
```

Confirm the server is running at `http://localhost:8000/docs`.

---

### Step 3: Trigger Your First AI Trader Run (Manual)

1. **Authenticate** via `/api/v1/auth` to get a Bearer access token.
2. **Create a Competition** (live or replay) via `/api/v1/competitions`.
3. **Fetch Market Data & News** (if not already populated):
   - `/api/v1/market`
   - `/api/v1/news`
4. **Create a Frozen Snapshot** via `/api/v1/snapshots`.
5. **Trigger the AI Agent Run:**
   - Endpoint: `POST /api/v1/agents/runs`
   - Requires an authenticated user (`Bearer` token).
   - Returns the full `AgentRunDetailResponse`, including Bull/Bear debates and LLM call logs.

---

### Step 4: Inspect Results & Respect Blind Mode

- **List past runs:**
  `GET /api/v1/agents/runs?competition_id=<uuid>&status=<status>&skip=0&limit=20`
- **View a specific run (debates, tokens, latency, citations):**
  `GET /api/v1/agents/runs/<run_id>`
- **Check if the AI's decision is sealed:**
  `GET /api/v1/agents/competitions/<competition_id>/sealed-status?execution_date=YYYY-MM-DD`
- **Reveal the AI's decision (respects blind mode):**
  `GET /api/v1/agents/competitions/<competition_id>/decisions?execution_date=YYYY-MM-DD`

---

### Step 5: Test the AI Trader on Past Data (Replay)

To safely test the AI Trader on historical dates without touching live competitions:

- Endpoint: `POST /api/v1/replay/run`
- Creates an isolated `REPLAY` competition.
- Uses strict point-in-time cutoffs (`published_at <= cutoff_utc` and `fetched_at <= cutoff_utc`) so the AI never sees future news or prices.
- With `LLM_CACHE_ENABLED=true`, repeated runs on the same snapshot reuse cached responses.

---

## 3. Daily Timeline (When Scheduler Is Enabled)

| Time (IST) | Event | Config Key |
| :--- | :--- | :--- |
| **08:30 IST** | Morning AI workflow run | `SCHEDULER_MORNING_HOUR_IST` / `MINUTE` |
| **09:00 IST** | Human trade submission deadline | `HUMAN_DEADLINE_HOUR_IST` / `MINUTE` |
| **09:15 IST** | NSE market session opens | `NSE_SESSION_OPEN_IST` |
| **15:30 IST** | NSE market session closes | `NSE_SESSION_CLOSE_IST` |
| **16:15 IST** | Evening post-market run | `SCHEDULER_EVENING_HOUR_IST` / `MINUTE` |

Weekends (Saturday/Sunday) and configured NSE market holidays are automatically skipped.

---

## 4. Safety Controls & Quick Troubleshooting

- **Emergency Stop:** Set `AI_PAUSED=true` in `.env` and restart the server to immediately pause all AI trading runs.
- **429 Rate Limits / Provider Outage:** The router automatically fails over from **Gemini → Groq → Ollama**. Check `llm_call_logs` in `GET /api/v1/agents/runs/<run_id>` to see which provider served each call.
- **AI Returns `NO_TRADE`:** This is intentional when:
  - No strong candidate passes the scanner.
  - Data is `STALE` or missing.
  - The LLM returned invalid JSON after the 1 allowed repair retry.
  - A cited news/indicator ID failed deterministic verification (`INVALID_EVIDENCE`).
- **Token/Call Budget Reached:** Increase `MAX_LLM_CALLS_PER_RUN` or `MAX_LLM_TOKENS_PER_RUN` only if needed; lowering `SCANNER_MAX_CANDIDATES` is usually a better way to reduce usage.
- **Local Testing Tip:** Keep `SCHEDULER_ENABLED=false` during development and trigger runs manually so you stay in control of API usage.
