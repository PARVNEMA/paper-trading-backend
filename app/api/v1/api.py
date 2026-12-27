"""V1 API router aggregator.

Combines all resource routers into a single ``api_router`` that is
mounted on the FastAPI app under ``/api/v1``.
"""

from fastapi import APIRouter

from app.api.v1.endpoints import auth, users
from app.domains import agents, analysis, analytics, competitions, market_data, news, replay, trading

api_router = APIRouter()

api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(users.router, prefix="/users", tags=["users"])
api_router.include_router(competitions.router, prefix="/competitions", tags=["competitions"])
api_router.include_router(market_data.router, prefix="/market", tags=["market"])
api_router.include_router(news.router, prefix="/news", tags=["news"])
api_router.include_router(analysis.router, prefix="/snapshots", tags=["snapshots"])
api_router.include_router(trading.router, prefix="/trading", tags=["trading"])
api_router.include_router(replay.router, prefix="/replay", tags=["replay"])
api_router.include_router(agents.router, prefix="/agents", tags=["agents"])
api_router.include_router(analytics.router, prefix="/analytics", tags=["analytics"])
