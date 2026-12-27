"""Authentication endpoints.

Provides login and token refresh routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from app.controllers.auth_controller import auth_controller
from app.db.session import get_db
from app.schemas.auth import Token
from app.schemas.common import ApiResponse

router = APIRouter()


@router.post("/login", response_model=ApiResponse[Token], summary="Login")
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[Token]:
    """Authenticate with email and password.

    Uses OAuth2 password flow. The ``username`` field should contain
    the user's email address.
    """
    token = await auth_controller.login(
        db,
        email=form_data.username,
        password=form_data.password,
    )
    return ApiResponse.ok(token, message="Login successful")


@router.post("/refresh", response_model=ApiResponse[Token], summary="Refresh token")
async def refresh_token(
    refresh_token: str,
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[Token]:
    """Exchange a valid refresh token for a new token pair."""
    token = await auth_controller.refresh_token(db, token=refresh_token)
    return ApiResponse.ok(token, message="Token refreshed")
