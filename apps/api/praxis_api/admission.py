"""Optional per-process admission before database-backed API dependencies."""

import asyncio

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class AdmissionMiddleware:
    def __init__(
        self, app: ASGIApp, *, limit: int, queue_limit: int, wait_seconds: float
    ) -> None:
        self.app = app
        self.limit = limit
        self.queue_limit = queue_limit
        self.wait_seconds = wait_seconds
        self.slots = asyncio.Semaphore(limit)
        self.outstanding = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/v1/"):
            await self.app(scope, receive, send)
            return
        # No await separates the capacity check and reservation on this event loop.
        if self.outstanding >= self.limit + self.queue_limit:
            await self.reject(scope, receive, send)
            return
        self.outstanding += 1
        acquired = False
        try:
            try:
                await asyncio.wait_for(self.slots.acquire(), timeout=self.wait_seconds)
            except TimeoutError:
                await self.reject(scope, receive, send)
                return
            acquired = True
            # Hold admission through dependency cleanup and response completion.
            await self.app(scope, receive, send)
        finally:
            if acquired:
                self.slots.release()
            self.outstanding -= 1

    @staticmethod
    async def reject(scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(
            status_code=503,
            content={"code": "SERVICE_BUSY", "message": "API admission capacity exceeded"},
            headers={"Retry-After": "1"},
        )
        await response(scope, receive, send)
