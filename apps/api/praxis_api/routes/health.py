from typing import Literal

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from praxis_core.db import check_database
from praxis_core.redis import check_redis

router = APIRouter(prefix="/health", tags=["health"])


class LivenessResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["praxis-api"]


class DependencyStatus(BaseModel):
    database: Literal["up", "down"]
    redis: Literal["up", "down"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    dependencies: DependencyStatus


@router.get("/live", response_model=LivenessResponse)
async def liveness() -> LivenessResponse:
    return LivenessResponse(status="ok", service="praxis-api")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readiness() -> ReadinessResponse | JSONResponse:
    database_up = await check_database()
    redis_up = await check_redis()
    payload = ReadinessResponse(
        status="ready" if database_up and redis_up else "not_ready",
        dependencies=DependencyStatus(
            database="up" if database_up else "down",
            redis="up" if redis_up else "down",
        ),
    )
    if not database_up or not redis_up:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )
    return payload
