# Domain-Based FastAPI Templates

Strict-`mypy` and `ruff`-compliant templates for a self-contained vertical-slice domain under `app/domains/widgets/`. Replace `Widget` / `widget` / `widgets` with your domain name.

```text
app/domains/widgets/
├── __init__.py
├── models.py
├── schemas.py
├── crud.py
├── service.py       # Optional: pure domain logic / external adapters (no fastapi imports)
├── controller.py
└── router.py
```

---

## 1. `app/domains/widgets/models.py`

```python
"""Widget SQLAlchemy model."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Widget(TimestampMixin, Base):
    """Example domain model inheriting UUID ``id``, ``created_at``, ``updated_at``."""

    __tablename__ = "widgets"
    __table_args__ = (
        UniqueConstraint("owner_id", "code", name="uq_widgets_owner_code"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def __repr__(self) -> str:
        return f"<Widget(id={self.id!r}, code={self.code!r})>"
```

Register in **`app/models/__init__.py`** (required for Alembic autogenerate via `alembic/env.py`):

```python
from app.domains.widgets.models import Widget  # noqa: F401
from app.models.user import User  # noqa: F401

__all__ = ["User", "Widget"]
```

*(Note: in `tests/conftest.py`, ensure `import app.models  # noqa: F401` is executed before `Base.metadata.create_all` so every domain table is created in the test database.)*

---

## 2. `app/domains/widgets/schemas.py`

```python
"""Widget Pydantic v2 schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class WidgetBase(BaseModel):
    """Shared widget attributes."""

    code: str = Field(..., min_length=1, max_length=32, description="Unique widget code per owner")
    name: str = Field(..., min_length=1, max_length=255)
    price: Decimal = Field(..., gt=Decimal("0"))


class WidgetCreate(WidgetBase):
    """Payload for creating a widget."""


class WidgetUpdate(BaseModel):
    """Payload for partially updating a widget."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    price: Decimal | None = Field(default=None, gt=Decimal("0"))
    is_active: bool | None = None


class WidgetResponse(WidgetBase):
    """Public widget representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WidgetListResponse(BaseModel):
    """Paginated list of widgets."""

    items: list[WidgetResponse]
    total: int
```

---

## 3. `app/domains/widgets/crud.py`

```python
"""Widget async CRUD repository."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.domains.widgets.models import Widget
from app.domains.widgets.schemas import WidgetCreate, WidgetUpdate


class CRUDWidget(CRUDBase[Widget, WidgetCreate, WidgetUpdate]):
    """CRUD operations for ``Widget``."""

    async def get_by_owner_and_code(
        self,
        db: AsyncSession,
        *,
        owner_id: UUID,
        code: str,
    ) -> Widget | None:
        """Fetch a widget by owner and unique code."""
        stmt = select(Widget).where(Widget.owner_id == owner_id, Widget.code == code)
        result = await db.execute(stmt)
        return result.scalars().first()

    async def list_by_owner(
        self,
        db: AsyncSession,
        *,
        owner_id: UUID,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[Widget], int]:
        """Return paginated widgets and total count scoped to one owner."""
        items_stmt = (
            select(Widget)
            .where(Widget.owner_id == owner_id)
            .order_by(Widget.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        count_stmt = select(func.count()).select_from(Widget).where(Widget.owner_id == owner_id)

        items = list((await db.execute(items_stmt)).scalars().all())
        total = (await db.execute(count_stmt)).scalar_one()
        return items, total

    async def create_for_owner(
        self,
        db: AsyncSession,
        *,
        owner_id: UUID,
        obj_in: WidgetCreate,
        commit: bool = True,
    ) -> Widget:
        """Insert a widget scoped to ``owner_id``.

        Pass ``commit=False`` inside a multi-step atomic controller transaction;
        it will call ``flush()`` instead of ``commit()``.
        """
        db_obj = Widget(owner_id=owner_id, **obj_in.model_dump())
        db.add(db_obj)
        if commit:
            await db.commit()
            await db.refresh(db_obj)
        else:
            await db.flush()
        return db_obj


widget_crud = CRUDWidget(Widget)
```

---

## 4. `app/domains/widgets/service.py` *(optional — framework-agnostic)*

Put pure business calculations, external adapters, or reusable cross-domain logic here (never import `fastapi`).

```python
"""Pure domain logic for widgets (no FastAPI imports)."""

from __future__ import annotations

from decimal import Decimal


def normalize_widget_code(code: str) -> str:
    """Normalize a widget code to uppercase trimmed form."""
    return code.strip().upper()


def compute_total_value(price: Decimal, quantity: int) -> Decimal:
    """Compute exact total value using ``Decimal``."""
    return (price * Decimal(quantity)).quantize(Decimal("0.01"))
```

---

## 5. `app/domains/widgets/controller.py`

```python
"""Widget business-logic controller."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictException, ForbiddenException, NotFoundException
from app.domains.widgets.crud import widget_crud
from app.domains.widgets.models import Widget
from app.domains.widgets.schemas import WidgetCreate, WidgetListResponse, WidgetResponse, WidgetUpdate
from app.domains.widgets.service import normalize_widget_code


class WidgetController:
    """Orchestrates widget business rules and transaction boundaries."""

    @staticmethod
    async def list_widgets(
        db: AsyncSession,
        *,
        owner_id: UUID,
        skip: int = 0,
        limit: int = 20,
    ) -> WidgetListResponse:
        """Return paginated widgets owned by the caller."""
        items, total = await widget_crud.list_by_owner(db, owner_id=owner_id, skip=skip, limit=limit)
        return WidgetListResponse(
            items=[WidgetResponse.model_validate(item) for item in items],
            total=total,
        )

    @staticmethod
    async def get_widget(
        db: AsyncSession,
        *,
        widget_id: UUID,
        owner_id: UUID,
    ) -> Widget:
        """Fetch a widget verifying ownership."""
        widget = await widget_crud.get(db, id=widget_id)
        if widget is None:
            raise NotFoundException(detail=f"Widget {widget_id} not found", error_code="WIDGET_NOT_FOUND")
        if widget.owner_id != owner_id:
            raise ForbiddenException(detail="Not authorized to access this widget")
        return widget

    @staticmethod
    async def create_widget(
        db: AsyncSession,
        *,
        owner_id: UUID,
        widget_in: WidgetCreate,
    ) -> Widget:
        """Create a widget enforcing per-owner code uniqueness."""
        normalized_code = normalize_widget_code(widget_in.code)
        existing = await widget_crud.get_by_owner_and_code(db, owner_id=owner_id, code=normalized_code)
        if existing is not None:
            raise ConflictException(
                detail=f"Widget code '{normalized_code}' already exists",
                error_code="WIDGET_CODE_CONFLICT",
            )
        payload = widget_in.model_copy(update={"code": normalized_code})
        return await widget_crud.create_for_owner(db, owner_id=owner_id, obj_in=payload)

    @staticmethod
    async def update_widget(
        db: AsyncSession,
        *,
        widget_id: UUID,
        owner_id: UUID,
        widget_in: WidgetUpdate,
    ) -> Widget:
        """Update an existing widget owned by the caller."""
        widget = await WidgetController.get_widget(db, widget_id=widget_id, owner_id=owner_id)
        return await widget_crud.update(db, db_obj=widget, obj_in=widget_in)

    @staticmethod
    async def delete_widget(
        db: AsyncSession,
        *,
        widget_id: UUID,
        owner_id: UUID,
    ) -> None:
        """Delete a widget owned by the caller."""
        await WidgetController.get_widget(db, widget_id=widget_id, owner_id=owner_id)
        await widget_crud.delete(db, id=widget_id)


widget_controller = WidgetController()
```

---

## 6. `app/domains/widgets/router.py`

```python
"""Widget API routes."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.dependencies.auth import get_current_active_user
from app.domains.widgets.controller import widget_controller
from app.domains.widgets.models import Widget
from app.domains.widgets.schemas import WidgetCreate, WidgetListResponse, WidgetResponse, WidgetUpdate
from app.models.user import User
from app.schemas.common import MessageResponse

router = APIRouter()

DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
CurrentUserDep = Annotated[User, Depends(get_current_active_user)]


@router.get("/", response_model=WidgetListResponse, summary="List caller's widgets")
async def list_widgets(
    db: DbSessionDep,
    current_user: CurrentUserDep,
    skip: Annotated[int, Query(ge=0, description="Records to skip")] = 0,
    limit: Annotated[int, Query(ge=1, le=100, description="Max records per page")] = 20,
) -> WidgetListResponse:
    """Return a paginated list of widgets owned by the authenticated user."""
    return await widget_controller.list_widgets(db, owner_id=current_user.id, skip=skip, limit=limit)


@router.get("/{widget_id}", response_model=WidgetResponse, summary="Get widget by ID")
async def get_widget(
    widget_id: UUID,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> Widget:
    """Fetch a single widget belonging to the authenticated user."""
    return await widget_controller.get_widget(db, widget_id=widget_id, owner_id=current_user.id)


@router.post(
    "/",
    response_model=WidgetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create widget",
)
async def create_widget(
    widget_in: WidgetCreate,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> Widget:
    """Create a new widget for the authenticated user."""
    return await widget_controller.create_widget(db, owner_id=current_user.id, widget_in=widget_in)


@router.patch("/{widget_id}", response_model=WidgetResponse, summary="Update widget")
async def update_widget(
    widget_id: UUID,
    widget_in: WidgetUpdate,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> Widget:
    """Partially update a widget owned by the authenticated user."""
    return await widget_controller.update_widget(
        db,
        widget_id=widget_id,
        owner_id=current_user.id,
        widget_in=widget_in,
    )


@router.delete("/{widget_id}", response_model=MessageResponse, summary="Delete widget")
async def delete_widget(
    widget_id: UUID,
    db: DbSessionDep,
    current_user: CurrentUserDep,
) -> MessageResponse:
    """Delete a widget owned by the authenticated user."""
    await widget_controller.delete_widget(db, widget_id=widget_id, owner_id=current_user.id)
    return MessageResponse(message=f"Widget {widget_id} deleted successfully")
```

---

## 7. `app/domains/widgets/__init__.py` & `app/api/v1/api.py`

`app/domains/widgets/__init__.py`:

```python
"""Widgets domain package."""

from app.domains.widgets.router import router

__all__ = ["router"]
```

Mount in `app/api/v1/api.py`:

```python
from app.api.v1.endpoints import auth, users
from app.domains.widgets import router as widgets_router

api_router.include_router(widgets_router, prefix="/widgets", tags=["widgets"])
```

---

## 8. Integration Test (`tests/integration/domains/widgets/test_widgets.py`)

```python
"""Integration tests for the widgets domain."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient

from app.core.config import get_settings

PREFIX = get_settings().API_V1_PREFIX


@pytest.mark.asyncio
async def test_create_and_get_widget(authenticated_client: AsyncClient) -> None:
    """Authenticated user can create and fetch a widget."""
    payload = {"code": "w-001", "name": "Alpha Widget", "price": "123.45"}
    create_resp = await authenticated_client.post(f"{PREFIX}/widgets/", json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["code"] == "W-001"

    get_resp = await authenticated_client.get(f"{PREFIX}/widgets/{created['id']}")
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == created["id"]


@pytest.mark.asyncio
async def test_create_duplicate_widget_returns_409(authenticated_client: AsyncClient) -> None:
    """Duplicate widget code for same owner returns 409 Conflict."""
    payload = {"code": "DUP-1", "name": "First", "price": "10.00"}
    assert (await authenticated_client.post(f"{PREFIX}/widgets/", json=payload)).status_code == 201
    conflict = await authenticated_client.post(f"{PREFIX}/widgets/", json=payload)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "WIDGET_CODE_CONFLICT"


@pytest.mark.asyncio
async def test_widget_not_found_returns_404(authenticated_client: AsyncClient) -> None:
    """Non-existent widget ID returns 404."""
    response = await authenticated_client.get(f"{PREFIX}/widgets/{uuid.uuid4()}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_widgets_require_auth(client: AsyncClient) -> None:
    """Unauthenticated request returns 401."""
    response = await client.get(f"{PREFIX}/widgets/")
    assert response.status_code == 401
```
