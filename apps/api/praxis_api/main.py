from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from praxis_api.admission import AdmissionMiddleware
from praxis_api.dependencies import require_management_access
from praxis_api.routes import (
    admin_audit,
    admin_identity,
    admin_observability,
    admin_policies,
    admin_recovery,
    admin_tools,
    approvals,
    auth,
    discovery,
    health,
    tool_calls,
)
from praxis_core.config import get_settings
from praxis_core.db import dispose_engine
from praxis_core.errors import PraxisError
from praxis_core.logging import configure_logging
from praxis_core.redis import close_redis


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    yield
    await close_redis()
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="Praxis API",
        summary="Governed and traceable tool execution for LLM agents",
        version="0.1.0",
        lifespan=lifespan,
    )
    if settings.api_admission_limit:
        application.add_middleware(
            AdmissionMiddleware,
            limit=settings.api_admission_limit,
            queue_limit=settings.api_admission_queue_limit,
            wait_seconds=settings.api_admission_wait_seconds,
        )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin) for origin in settings.cors_origins],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(health.router)
    application.include_router(auth.router)
    admin_dependencies = [Depends(require_management_access)]
    application.include_router(admin_audit.router, dependencies=admin_dependencies)
    application.include_router(admin_identity.router, dependencies=admin_dependencies)
    application.include_router(admin_observability.router, dependencies=admin_dependencies)
    application.include_router(admin_tools.router, dependencies=admin_dependencies)
    application.include_router(admin_policies.router, dependencies=admin_dependencies)
    application.include_router(admin_recovery.router, dependencies=admin_dependencies)
    application.include_router(discovery.router)
    application.include_router(tool_calls.router)
    application.include_router(approvals.router)

    @application.exception_handler(PraxisError)
    async def praxis_error_handler(_: Request, exc: PraxisError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=jsonable_encoder(
                {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            ),
        )

    return application


app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "praxis_api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "development",
    )


if __name__ == "__main__":
    run()
