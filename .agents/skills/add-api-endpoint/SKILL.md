---
name: add-api-endpoint
description: >-
  Use this skill when adding a new domain feature, FastAPI API endpoint, CRUD
  resource, or LangGraph/LangChain-backed endpoint in this backend repository.
  Enforces the domain-based (vertical-slice) folder structure under
  app/domains/<domain>/ with router, controller, service, crud, models, schemas,
  model registration, Alembic migration, tests, and CI verification.
---

# Add a New Domain Feature / API Endpoint

Follow this procedure whenever adding a new domain feature or API endpoint to `f:\agentic-trading\backend`. Every feature lives inside its own self-contained folder under `app/domains/<domain>/`. Keep all edits consistent with [`AGENTS.md`](../../../AGENTS.md).

## Reference Files (read only when needed)

- **Domain module templates:** [layer-templates.md](./references/layer-templates.md) — strict-`mypy`, `ruff`-compliant templates for every file inside `app/domains/<domain>/`, central registration, and integration tests.
- **LangGraph / LangChain patterns:** [langgraph-langchain-patterns.md](./references/langgraph-langchain-patterns.md) — read whenever the domain triggers, streams, or persists a LangGraph workflow or LangChain structured-output chain.

---

## Step-by-Step Procedure

### 1. Choose the Domain Folder & Define the Contract
- Check whether this endpoint belongs in an **existing** folder under `app/domains/` or requires a **new** domain folder (snake_case, e.g., `app/domains/market_data/`, `app/domains/trading/`, `app/domains/agents/`).
- Confirm before coding:
  - **HTTP contract:** method, path under `/api/v1/<plural-kebab-resource>`, query/path/body params, response schema, status code (`200`, `201`, `202`), and error codes.
  - **Auth & isolation:** public, `get_current_active_user`, or `get_current_superuser`; competition/owner scoping if applicable.
  - **Transaction boundary:** single-table CRUD (`commit` ok) vs multi-table atomic operation (`flush()` in `crud.py`/`service.py`, single `commit()` in `controller.py`). Remember `get_db()` in `app/db/session.py` does **not** auto-commit.
  - **Cross-domain dependencies:** list any other domain's public `service.py` / `crud.py` / `schemas.py` you will reuse (never import another domain's `router.py` or `controller.py`).

### 2. Check Shared Code for Reuse
Inspect before creating duplicates:
- `app/db/base.py`: `Base`, `TimestampMixin`
- `app/crud/base.py`: `CRUDBase`
- `app/schemas/common.py`: `ApiResponse`, `PaginatedApiResponse`, `PaginationMeta`, `MessageResponse`, `PaginationParams`, `HealthResponse`
- `app/core/exceptions.py`: `AppException` subclasses (`NotFoundException`, `BadRequestException`, `UnauthorizedException`, `ForbiddenException`, `ConflictException`, `ValidationException`)
- `app/dependencies/auth.py`: auth dependencies

### 3. Build the Domain Module (`app/domains/<domain>/`)
Create only the files this domain actually needs (start flat; split into subpackages like `nodes/` or `providers/` only when a file gets large):

1. **`models.py`** (if DB-backed) — SQLAlchemy 2.0 `Mapped[T]` / `mapped_column(...)`, inheriting `(TimestampMixin, Base)`. Use `Numeric(precision, scale)` for money, `DateTime(timezone=True)` for timestamps, and explicit `UniqueConstraint`s/indexes.
2. **`schemas.py`** — Pydantic v2 `<Resource>Base`, `<Resource>Create`, `<Resource>Update`, `<Resource>Response` (`ConfigDict(from_attributes=True)`). Pure list endpoints use `PaginatedApiResponse[<Resource>Response]` from `app/schemas/common.py` instead of custom `<Resource>ListResponse` wrappers. For LLM outputs, add `Field(description="...")` on every field.
3. **`crud.py`** (if DB-backed) — extends `CRUDBase[Model, CreateSchema, UpdateSchema]`. Use SQLAlchemy 2.0 `select()` / `db.get()`. Provide `commit: bool = True` (`flush()` when `False`) for atomic multi-table operations.
4. **`exceptions.py`** *(optional)* — domain-specific `AppException` subclasses with machine-readable `error_code`s.
5. **`service.py`** *(when non-trivial logic, external APIs, math, or AI is involved)* — framework-agnostic (no `fastapi` imports). Wrap sync SDKs in `asyncio.to_thread(...)`. For LangGraph/LangChain, read [langgraph-langchain-patterns.md](./references/langgraph-langchain-patterns.md).
6. **`dependencies.py`** *(optional)* — domain-specific `Annotated[..., Depends(...)]` aliases.
7. **`controller.py`** — orchestrates `service.py` and `crud.py`, enforces ownership/business rules, maps errors to `AppException`, and owns the single `commit()` boundary for multi-step writes.
8. **`router.py`** — thin `APIRouter()` with `Annotated` deps, `response_model` (`ApiResponse[...]` for single-object/action routes, `PaginatedApiResponse[...]` for list routes), `status_code`, and `summary`. Never put SQL queries or LLM SDK calls here.
9. **`__init__.py`** — export `router` (and only intentionally public domain symbols).

### 4. Register Model & Router Globally (Two Touchpoints)
1. **Model registry (for Alembic & tests):** If you added models, import and export every model in **`app/models/__init__.py`**. (`alembic/env.py` runs `from app.models import *`.) Also ensure `tests/conftest.py` imports `app.models` so `Base.metadata.create_all` creates the new tables.
2. **Router aggregator:** Mount the domain router in **`app/api/v1/api.py`** with explicit `prefix="/<plural-kebab-resource>"` and `tags=["<tag>"]`.

### 5. Create & Review Alembic Migration (if models changed)
1. Generate migration:
   ```powershell
   alembic revision --autogenerate -m "add <domain> tables"
   ```
2. **Inspect the generated file** in `alembic/versions/`: verify types, FKs, unique constraints, indexes, server defaults, and `downgrade()`.
3. Apply locally when PostgreSQL is available:
   ```powershell
   alembic upgrade head
   ```

### 6. Write Mirrored Unit & Integration Tests
1. **Integration tests:** `tests/integration/domains/<domain>/test_<domain>.py` via `httpx.AsyncClient` fixtures from `tests/conftest.py`:
   - Happy path for each HTTP method
   - Unauthenticated (`401`) and unauthorized (`403`)
   - Missing resource (`404`)
   - Conflict (`409`) and validation error (`422`)
   - No secret/sensitive fields leaked in responses
2. **Unit tests:** `tests/unit/domains/<domain>/test_<module>.py` for pure services, calculators, validators, and mocked LangGraph/LangChain nodes (zero live network or LLM calls).

### 7. Run Verification Gate
Run all CI-equivalent checks (PowerShell):
```powershell
ruff check app/ tests/
black --check app/ tests/
mypy app/
pytest --cov=app tests/
```
Fix every lint, format, type, or test error before finishing.

---

## Final Checklist
- [ ] All feature files live together under `app/domains/<domain>/`
- [ ] Layering respected inside domain (`router` → `controller` → `service`/`crud` → `models`)
- [ ] No `fastapi` imports in `service.py`, `graph.py`, or `nodes/`; no cross-domain imports of `router.py` / `controller.py`
- [ ] New models inherit `(TimestampMixin, Base)` and are re-exported in `app/models/__init__.py`
- [ ] Multi-step DB writes use `flush()` in CRUD/service and one atomic `commit()` in `controller.py`
- [ ] Errors use `AppException` subclasses with machine-readable `error_code`
- [ ] Router exported from `app/domains/<domain>/__init__.py` and mounted in `app/api/v1/api.py`
- [ ] Alembic migration generated and inspected (if schema changed)
- [ ] Tests live in `tests/unit/domains/<domain>/` and `tests/integration/domains/<domain>/`
- [ ] `ruff`, `black --check`, `mypy`, and `pytest` all pass with coverage `>= 80%`
