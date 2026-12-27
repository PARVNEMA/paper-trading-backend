# Alembic Commands Reference

Quick reference for managing database migrations in this project (PostgreSQL + async SQLAlchemy 2.0 + `uv`).

> **Note:** Prefix commands with `uv run` if your `.venv` is not activated (or run them directly if `.venv` is active).

---

## Common Commands

### Apply Migrations

```powershell
# Upgrade to the latest migration
uv run alembic upgrade head

# Upgrade by a specific number of revisions
uv run alembic upgrade +1

# Upgrade to a specific revision ID
uv run alembic upgrade <revision_id>
```

### Rollback / Downgrade

```powershell
# Downgrade by one revision
uv run alembic downgrade -1

# Downgrade to a specific revision ID
uv run alembic downgrade <revision_id>

# Downgrade all the way back (empty database)
uv run alembic downgrade base
```

### Create a New Migration

```powershell
# Autogenerate a migration from SQLAlchemy model changes
uv run alembic revision --autogenerate -m "add_example_table"

# Create an empty manual migration script
uv run alembic revision -m "seed_reference_data"
```

> **Checklist before committing a generated migration:**
> - Ensure any new ORM model is imported and re-exported in `app/models/__init__.py` (so `alembic/env.py` discovers it).
> - Inspect the generated file in `alembic/versions/` for accidental drops, missing indexes/FKs/unique constraints, and server defaults.
> - Verify both `upgrade()` and `downgrade()` work cleanly.

---

## Inspection & Status

```powershell
# Show the current revision applied in the database
uv run alembic current

# Show full migration history (verbose)
uv run alembic history --verbose

# Show current head revision(s)
uv run alembic heads

# Show branch points or multiple heads (if any)
uv run alembic branches

# Show details for a specific revision
uv run alembic show <revision_id>
```

---

## SQL Preview (Offline / Dry Run)

```powershell
# Print SQL for upgrading from current base to head without executing
uv run alembic upgrade head --sql

# Print SQL between two revisions
uv run alembic upgrade <from_rev>:<to_rev> --sql
```

---

## Fixing Multiple Heads / Stamping

```powershell
# Merge two divergent migration heads
uv run alembic merge heads -m "merge_heads"

# Mark the database as being at a specific revision WITHOUT running SQL
# (Use with caution — only when schema already matches)
uv run alembic stamp head
```

---

## Project Notes

- Config file: `alembic.ini`
- Migration environment: `alembic/env.py` (reads `DATABASE_URL` from `app.core.config.get_settings()`, enforcing `postgresql+asyncpg://`)
- Migration scripts: `alembic/versions/`
- Model registry: `app/models/__init__.py`
