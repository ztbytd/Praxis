import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from praxis_core.execution.http_adapter import HttpToolAdapter
from praxis_core.execution.mcp_adapter import McpToolAdapter


@asynccontextmanager
async def local_server(app: Any) -> AsyncIterator[str]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="error", lifespan="on", access_log=False)
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.01)
        else:
            raise RuntimeError("Local ASGI server did not start")
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5)


async def echo_http(request: Request) -> JSONResponse:
    payload = await request.json()
    return JSONResponse(
        {
            "payload": payload,
            "idempotency_key": request.headers.get("Idempotency-Key"),
        }
    )


@pytest.mark.asyncio
async def test_http_adapter_calls_a_real_controlled_service() -> None:
    app = Starlette(routes=[Route("/echo", echo_http, methods=["POST"])])
    async with local_server(app) as base_url:
        result = await HttpToolAdapter().invoke(
            {
                "url": f"{base_url}/echo",
                "method": "POST",
                "allow_private_network": True,
            },
            {"message": "governed"},
            "live-http-idempotency",
        )

    assert result.result["body"] == {
        "payload": {"message": "governed"},
        "idempotency_key": "live-http-idempotency",
    }


@pytest.mark.asyncio
async def test_mcp_adapter_calls_a_real_streamable_http_service() -> None:
    mcp = FastMCP("praxis-test", stateless_http=True, json_response=True)

    @mcp.tool()
    def governed_sum(left: int, right: int) -> dict[str, int]:
        return {"total": left + right}

    async with local_server(mcp.streamable_http_app()) as base_url:
        result = await McpToolAdapter().invoke(
            {
                "server": f"{base_url}/mcp",
                "tool": "governed_sum",
                "timeout_seconds": 5,
                "allow_private_network": True,
            },
            {"left": 19, "right": 23},
            "unused-by-mcp",
        )

    assert result.result == {"total": 42}
    assert result.response_meta["structured"] is True
