# AGENTS.md — Backend Coding Standards & Architecture Rules

Authoritative coding rules for AI agents and developers working in `f:\agentic-trading\backend` (Agentic Paper Trading Platform backend).

Read this file on every task. For step-by-step scaffolding of a new domain feature or API endpoint (with templates and LangGraph/LangChain patterns), activate the **`add-api-endpoint`** skill at `.agents/skills/add-api-endpoint/SKILL.md`.

---

## 1. Tech Stack & Domain-Based Repository Layout

- **Runtime:** Python `>=3.12`, FastAPI `0.115+`, Pydantic v2 (`pydantic-settings`), SQLAlchemy 2.0 (async) + `asyncpg`, PostgreSQL 16, Alembic, `httpx`, `pytest` + `pytest-asyncio`.
- **Planned AI / Data Stack:** LangGraph, `langchain-core` (structured output + LCEL only), Gemini AI Studio → Groq → optional Ollama failover, APScheduler (embedded in lifespan + PostgreSQL advisory lock), `yfinance`, `feedparser`, `rapidfuzz`. (`celery` and `redis` in `requirements.txt` are deferred/unused for V1.)
- **Quality Gates:** `ruff`, `black` (`line-length = 120`), `mypy` (`strict = true`, `pydantic.mypy`), `pytest` (`fail_under = 80`).

### Architecture: Domain-Based (Vertical Slice) Modules

Every new feature or business domain lives in **one self-contained folder** under `app/domains/<domain>/` containing its router, controller, service, repository/CRUD, models, and schemas together:

```text
app/
├── main.py                      # App factory, lifespan, middleware, exception handlers
├── core/                        # config.py, security.py, logging.py, exceptions.py, clock.py, scheduler.py, market_calendar.py
├── db/                          # base.py (Base, TimestampMixin), session.py (get_db, engine), init_db.py
├── dependencies/                # Shared FastAPI Depends() callables & Annotated aliases
├── middlewares/                 # HTTP middlewares
├── models/__init__.py           # Central ORM model registry imported by alembic/env.py (re-export ALL domain models!)
├── schemas/common.py            # Shared cross-domain schemas (MessageResponse, HealthResponse, PaginationParams)
├── utils/                       # Stateless pure helper functions shared across domains
├── api/v1/api.py                # Thin aggregator mounting each domain's router under /api/v1
└── domains/                     # ← All new features live here (one folder per domain)
    ├── <domain>/
    │   ├── __init__.py          # Exports `router` (and intentionally public symbols only)
    │   ├── router.py            # Thin FastAPI APIRouter (HTTP boundary only)
    │   ├── controller.py        # Business orchestration & single transaction boundary
    │   ├── service.py           # Pure domain logic / external adapters (NO fastapi imports)
    │   ├── crud.py              # Async SQLAlchemy 2.0 repository extending CRUDBase
    │   ├── models.py            # SQLAlchemy 2.0 ORM models for this domain
    │   ├── schemas.py           # Pydantic v2 request/response & LLM structured-output schemas
    │   ├── dependencies.py      # (optional) Domain-specific FastAPI Depends()
    │   └── exceptions.py        # (optional) Domain-specific AppException subclasses
    ├── market_data/             # stocks, candles, quotes, providers/ (yfinance), validation.py
    ├── news/                    # RSS fetcher, dedup, entity linker, snapshot news routes
    ├── analysis/                # indicators, scanner, snapshot builder
    ├── agents/                  # llm_router.py, cache.py, graph.py (LangGraph), nodes/, decisions routes
    ├── competitions/            # live vs replay competitions, deadlines, blind mode
    ├── trading/                 # portfolios, orders, fills, positions, risk, charges, append-only ledger
    ├── replay/                  # ReplayRunner reusing analysis & trading services
    └── analytics/               # equity curves, Sharpe/Sortino/drawdown, calibration metrics
alembic/                         # Database migrations (imports app.models.*)
tests/
├── conftest.py                  # Async SQLite fixture, AsyncClient, auth fixtures
├── unit/domains/<domain>/       # Pure logic, calculators, validators, mocked LLM/graph nodes
└── integration/domains/<domain>/ # End-to-end API route tests via httpx.AsyncClient
```

> **Legacy Starter Template Note:** Existing `auth` and `users` code currently uses the starter template's top-level layer folders (`app/api/v1/endpoints/`, `app/controllers/`, `app/crud/`, `app/models/user.py`, `app/schemas/`). Leave those untouched unless explicitly migrating them. **All new domains/features MUST go under `app/domains/<domain>/`.**

When a single file inside a domain grows large, decompose into a **subdirectory inside that domain** (e.g., `app/domains/agents/nodes/bull.py`, `app/domains/market_data/providers/yfinance.py`, `app/domains/trading/calculators/charges.py`) instead of adding new top-level `app/` folders.

---

## 2. Core Engineering Non-Negotiables

1. **Strict Layering Inside Every Domain:**
   - `router.py` → `controller.py` → (`service.py` and/or `crud.py`) → `models.py`.
   - `router.py` handlers must stay **thin**: parse/validate HTTP input, enforce auth dependencies, call a controller method, return a typed response schema.
   - Never execute SQLAlchemy queries or LLM calls directly inside `router.py`.
   - Keep `service.py`, `graph.py`, `nodes/`, and calculators framework-agnostic: **no `fastapi` imports**.
2. **Clean Cross-Domain Boundaries:**
   - Cross-domain calls go through the other domain's **public `service.py` / `crud.py` / `schemas.py`** (or symbols re-exported from its `__init__.py`).
   - **Never** import another domain's `router.py` or `controller.py`.
   - Prevent circular imports by keeping shared `typing.Protocol` interfaces, `Base`, `AppException`, `Clock`, and common schemas in `app/core/`, `app/db/`, `app/schemas/common.py`, or `app/utils/`.
3. **Deterministic Money, Probabilistic Reasoning:**
   - LLMs only read evidence and *propose* structured decisions.
   - Deterministic Python code (`Decimal`, never `float`) handles prices, sizing, risk limits, fills, fees, slippage, and ledger math.
4. **Zero Silent Failures:**
   - Never fabricate market candles, fill prices, news timestamps, citations, or LLM JSON on failure.
   - Degrade explicitly to warnings, `STALE`, `PENDING_DATA`, or `NO_TRADE` with reason logged.
5. **Point-in-Time & Audit Integrity:**
   - News/market queries for decisions or replays must enforce `published_at <= cutoff_utc` and `fetched_at <= cutoff_utc`.
   - Never mutate cash balances directly; record immutable rows in an append-only cash ledger inside transactions using `SELECT ... FOR UPDATE`.
6. **Minimal, Focused Changes:**
   - Follow existing repository conventions before introducing new abstractions or dependencies.
   - Do not modify unrelated files or refactor existing boilerplate (`auth`/`users`) unless required by the task.

---

## 3. Python 3.12, Typing & Tooling Standards

Enforced by `pyproject.toml` and CI (`.github/workflows/ci.yml`):

- **Type Annotations:** `mypy --strict` is mandatory. Every function, method, parameter, and return type must be fully typed (`disallow_untyped_defs`, `no_implicit_optional`, `warn_return_any`). Avoid `Any` unless required at dynamic boundaries (e.g., JSON blobs).
- **Modern Syntax:** Use `from __future__ import annotations` where helpful, union syntax `X | None` (not `Optional[X]`), built-in generics `list[T]`, `dict[K, V]`, `type[T]` (`UP` rules).
- **Ruff Rules Active:** `E`, `W`, `F`, `I`, `N`, `UP`, `B`, `S` (Bandit security), `A`, `C4`, `DTZ` (timezone-aware datetimes), `T20` (no `print()`), `SIM`, `TCH` (put type-only imports under `if TYPE_CHECKING:` when Ruff flags them), `RUF`.
- **Datetimes (`DTZ`):** Always use timezone-aware UTC datetimes (`datetime.now(UTC)`), never naive `datetime.now()` or `datetime.utcnow()`. Convert to IST (`ZoneInfo("Asia/Kolkata")`) only for market-calendar/business-deadline display and checks.
- **Formatting:** `line-length = 120`, formatted with `black` and `ruff`.
- **Logging (`T20`):** Never use `print()`. Use `logger = logging.getLogger(__name__)` with lazy `%` formatting (`logger.info("Run %s finished", run_id)`).
- **Imports:** Keep imports sorted (`isort` via Ruff; `known-first-party = ["app"]`).
- **Async Event Loop Safety:** Never call blocking I/O or CPU-heavy sync SDKs (`yfinance`, `feedparser`, sync file/DB drivers) directly on the asyncio event loop. Wrap unavoidable sync calls in `asyncio.to_thread(...)`.
- **Money & Precision:** Use `Decimal` (quantized cleanly) for currency, prices, charges, and ledger amounts; store as SQLAlchemy `Numeric(precision, scale)`.

---

## 4. FastAPI & API Design Standards

- **App Lifecycle:** Use `lifespan` async context manager in `app/main.py`. Never use deprecated `@app.on_event`.
- **Dependencies:** Prefer `Annotated[T, Depends(...)]` aliases for new code (e.g., `DbSessionDep = Annotated[AsyncSession, Depends(get_db)]`). Existing endpoints use `= Depends(...)` (allowed via Ruff ignore `B008`); keep edits minimal.
- **Routing & Versioning:**
  - Define each domain's `APIRouter()` in `app/domains/<domain>/router.py` and re-export it in `app/domains/<domain>/__init__.py`.
  - Mount all domain routers in `app/api/v1/api.py` under `/api/v1` using plural kebab-case prefixes (e.g., `/competitions`, `/paper-orders`, `/market-snapshots`).
  - Always declare `response_model=...`, `status_code=...` (e.g. `status.HTTP_201_CREATED` for POST creates), `summary=...`, and explicit `tags=[...]`.
- **Pagination & Filtering:**
  - Use `skip: Annotated[int, Query(ge=0)] = 0` and `limit: Annotated[int, Query(ge=1, le=100)] = 20` (matching `PaginationParams` in `app/schemas/common.py`).
  - Return paginated list responses using `PaginatedApiResponse[ItemResponse]` (see below) so `data` is the item list and `meta` carries pagination info (`total`, `page`, `limit`, `total_pages`, `skip`, `has_next`, `has_prev`).
- **Auth & Authorization:**
  - Protect mutating/admin/run-trigger routes with `get_current_active_user` or `get_current_superuser`.
  - Scope user/competition resources strictly so callers cannot read or mutate another competition's sealed decisions or portfolios.
- **Common Response Envelope (Mandatory on EVERY Endpoint):**
  - Every non-list API endpoint (success **and** error, including health, auth, users, and all domain routers) **MUST** return `ApiResponse[T]` from `app/schemas/common.py`:
    - Success: `{"success": true, "data": <payload>, "message": "OK", "error": null}` (use `ApiResponse.ok(data, message=...)` and `response_model=ApiResponse[YourSchema]`).
    - Error: `{"success": false, "data": null, "message": "<reason>", "error": {"code": "<MACHINE_CODE>", "message": "<reason>"}}` (handled centrally by `register_exception_handlers(app)`).
  - Every pure list API endpoint **MUST** return `PaginatedApiResponse[T]` from `app/schemas/common.py`:
    - Success: `{"success": true, "data": [<items>], "meta": {"total": 42, "page": 1, "limit": 20, "total_pages": 3, "skip": 0, "has_next": true, "has_prev": false}, "message": "OK", "error": null}` (use `PaginatedApiResponse.ok(items, total=total, skip=skip, limit=limit, message=...)` and `response_model=PaginatedApiResponse[ItemSchema]`).
    - List endpoints that also carry required non-pagination summary fields (e.g., ledger `ledger_sum`/`reconciled`, candles `symbol`/`interval`, quotes `warnings`) may keep `ApiResponse[<Domain>ListResponse]`.
  - Never return raw Pydantic models, bare dicts, or ad-hoc error payloads from routers.
- **Errors:**
  - Raise domain exceptions from `app/core/exceptions.py` (or a domain `exceptions.py` subclassing `AppException`) — **never** return ad-hoc error dicts or raw `HTTPException` from controllers/services.
  - Provide machine-readable `error_code` strings (e.g., `"SNAPSHOT_NOT_FOUND"`, `"DEADLINE_PASSED"`) when clients need to branch on an error.
  - Unhandled exceptions are caught by `register_exception_handlers(app)`; never expose stack traces or secrets in API responses.
- **Config:** Access settings via `get_settings()` in `app/core/config.py`. Never read `os.environ` ad hoc. Note: `Settings.DATABASE_URL` enforces `postgresql+asyncpg://`.

---

## 5. SQLAlchemy 2.0 Async, PostgreSQL & Alembic Rules

- **Declarative Style:** Inherit from `(TimestampMixin, Base)` (from `app/db/base.py`) so tables get UUID `id` and timezone-aware `created_at` / `updated_at`. Use `Mapped[T]` and `mapped_column(...)` exclusively (no legacy `Column(...)`).
- **Central Model Registration (Critical for Domain Layout):**
  - `alembic/env.py` runs `from app.models import *` to collect `Base.metadata`.
  - Every new model in `app/domains/<domain>/models.py` **must** be imported and exported in `app/models/__init__.py` so Alembic autogenerate and test `Base.metadata.create_all` discover it.
- **Queries:** Use SQLAlchemy 2.0 `select()` / `update()` / `delete()` with `await db.execute(stmt)`. Use `await db.get(Model, id)` for PK lookups. Never use legacy `session.query()`.
- **Important Repo Quirk — Transaction Boundaries:**
  - Despite its docstring, `app/db/session.py:get_db()` **does NOT auto-commit**; it only rolls back on exception.
  - `app/crud/base.py` currently calls `await db.commit()` inside single-table `create`/`update`/`delete`.
  - **Rule for multi-step / atomic operations** (e.g., order fill + cash ledger debit + position update): use `await db.flush()` inside CRUD/service methods and perform **one** `await db.commit()` at the `controller.py` unit-of-work boundary (or `async with db.begin():`) so partial writes can never occur.
- **Concurrency & Idempotency:**
  - Use `select(Portfolio).where(...).with_for_update()` before balance/position mutations.
  - Use `UniqueConstraint`s for natural idempotency keys (e.g., `(provider, symbol, interval, candle_date)`, `(competition_id, trade_date, run_slot)`).
  - Guard scheduled/manual job triggers with PostgreSQL `pg_try_advisory_lock`.
- **SQLite Test Compatibility:** `tests/conftest.py` runs unit/integration tests on `sqlite+aiosqlite:///:memory:`. Avoid PostgreSQL-only column types without a cross-dialect fallback; isolate and test Postgres-only features (advisory locks, `FOR UPDATE`) appropriately.
- **Alembic Migrations:** Always inspect autogenerated migrations in `alembic/versions/` for accidental drops, missing indexes/FKs/unique constraints, and server defaults. Every schema change requires a migration with working `upgrade()` and `downgrade()`.

---

## 6. Pydantic v2 Standards

- Separate schemas cleanly in `app/domains/<domain>/schemas.py`: `<Resource>Base`, `<Resource>Create`, `<Resource>Update` (optional fields), `<Resource>Response` (`model_config = ConfigDict(from_attributes=True)`), `<Resource>ListResponse`.
- Never return ORM fields containing secrets (`hashed_password`, tokens, API keys) in response schemas.
- Use `obj_in.model_dump(exclude_unset=True)` for partial updates and `ModelResponse.model_validate(obj)` for conversion.
- Validate invariants with `Field(...)` constraints and `@model_validator(mode="after")` where cross-field checks apply (e.g., `stop_loss < entry`).
- For LLM output schemas, add clear `Field(description="...")` on every field and enforce strict enums/literals/bounds.

---

## 7. LangGraph & LangChain Standards

Detailed templates live in `.agents/skills/add-api-endpoint/references/langgraph-langchain-patterns.md`.

### LangGraph (`app/domains/agents/graph.py` & `nodes/`)
- **Graph State:** Define workflow state as a `TypedDict` (`total=False` for partial updates). Keep state *boring and serializable* (IDs, strings, numbers, Pydantic-dumped dicts, messages). Never put DB sessions, HTTP clients, or LLM instances in graph state.
- **Reducers:** Annotate cumulative/parallel fields with explicit reducers (`Annotated[list[BaseMessage], add_messages]` or `Annotated[list[str], operator.add]`) so concurrent branches (e.g., Bull vs Bear) merge instead of overwriting.
- **Pure Async Nodes:** Single-responsibility `async def node(state: GraphState, config: RunnableConfig) -> dict[str, Any]` functions returning **only modified keys**. Never mutate `state` in place.
- **Async Execution:** Always invoke compiled graphs with `await graph.ainvoke(...)` or `graph.astream(...)` / `astream_events(...)`.
- **No Sync Checkpointers in Async Lifespan:** If durable checkpointing/HITL is needed, use `AsyncPostgresSaver` (`langgraph-checkpoint-postgres` async pool), never `MemorySaver` in production or a synchronous driver inside FastAPI.
- **Explicit Bounds & Fallbacks:** Cap retries and loops with state counters and conditional edges; route errors to explicit fallback/degraded states (never infinite loops).
- **Observability:** Pass `config={"configurable": {"thread_id": ...}}` and log `run_id`, `node_name`, `provider`, `model`, `prompt_version`, `tokens_in`, `tokens_out`, `latency_ms`, and `status`.

### LangChain (`langchain-core`)
- **LCEL Only for Linear Steps:** Compose `prompt | model` for stateless single-step calls. Put loops, branching, parallelism, and retries in **LangGraph**.
- **Native Structured Output:** Use `model.with_structured_output(Schema, include_raw=True)` — never legacy regex extraction or `PydanticOutputParser`. Always inspect `parsing_error` / `parsed`.
- **No Schema Confusion:** Do **not** combine `bind_tools()` and `with_structured_output()` on the same LLM call/node. Keep tool-calling nodes separate from structured-extraction nodes.
- **Prompt Versioning & Caching:** Store prompts as versioned constants (`PROMPT_VERSION`). Hash rendered prompts + model config for `llm_response_cache` so reruns/replays cost 0 tokens.
- **Repair Retry Limit:** On schema/validation failure, allow **at most 1 repair retry**, then fail over to the next provider or degrade to `NO_TRADE`.
- **Prompt-Injection Defense:** Treat all external text (RSS titles, summaries, scraped fields) as untrusted data. Strip HTML/control characters and wrap inside explicit delimiters (`<untrusted_news>...</untrusted_news>`) with system instructions forbidding following instructions inside delimiters.
- **Citation / Evidence Verification:** Deterministically verify every LLM-cited ID exists in the frozen snapshot. Reject hallucinated citations as `INVALID_EVIDENCE` / `NO_TRADE`.
- **Multi-Provider Failover & Kill Switch:** Route LLM calls through `app/domains/agents/llm_router.py` (Gemini → Groq → optional Ollama), honoring `MAX_LLM_TOKENS_PER_RUN`, `MAX_LLM_CALLS_PER_RUN`, and `AI_PAUSED`. Never instantiate provider SDKs directly inside routers or nodes.

---

## 8. External Providers, Scheduling & Security

- **Adapter Protocols:** Hide external APIs behind `typing.Protocol` interfaces (`MarketDataProvider`, `ChargeCalculator`, `Clock`). Inject via dependencies/parameters for easy unit testing and replay substitution.
- **Resilience:** Batch external requests where supported, apply exponential backoff with jitter on 429/timeouts, enforce strict HTTP timeouts (e.g., `10s` with `httpx.AsyncClient`), and trip a circuit breaker after consecutive failures.
- **Secrets:** Never commit API keys, JWT secrets, or `.env`. Never return or log secrets. Never place LLM/API keys in client apps.
- **Tests Must Make Zero Network/LLM Calls:** Mock `httpx`, `yfinance`, RSS feeds, and LLM runnables in unit/integration tests.

---

## 9. Testing & Verification Commands

Every change must pass all CI checks before finishing (PowerShell-safe commands):

```powershell
ruff check app/ tests/
black --check app/ tests/
mypy app/
pytest --cov=app tests/
```

- Maintain coverage `>= 80%` (`pyproject.toml` `fail_under = 80`).
- Mirror domain structure in tests: `tests/unit/domains/<domain>/test_<module>.py` and `tests/integration/domains/<domain>/test_<domain>.py`.
- Cover happy path, auth (`401`/`403`), not found (`404`), conflict/validation (`409`/`422`), and failure/degradation paths (429 failover, malformed LLM output, hallucinated citations, gap-through SL, ledger reconciliation).
- Quick local iteration: `pytest -x -q tests/integration/domains/<domain>/`.
