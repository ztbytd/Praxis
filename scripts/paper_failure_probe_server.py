"""Diagnostic-only server: instrument unchanged application and dependency stack."""

from __future__ import annotations

import atexit
import contextvars
import json
import os
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from sqlalchemy import event
from uvicorn.protocols.http import httptools_impl as protocol

from praxis_core.db import get_engine
from praxis_evaluation.lab_service import app

events = []
active_request = contextvars.ContextVar("diagnostic_request", default="none")
out = Path(os.environ["PROBE_OUTPUT"])
out.mkdir(parents=True, exist_ok=True)
service = os.environ["PROBE_SERVICE"]
if (out / f"server-{service}.jsonl").exists():
    raise RuntimeError("Refusing to overwrite an existing server diagnostic run")


def record(kind, **fields):
    events.append(
        {
            "kind": kind,
            "utc": datetime.now(UTC).isoformat(),
            "monotonic": time.perf_counter(),
            "request": active_request.get(),
            **fields,
        }
    )


def flush():
    path = out / f"server-{service}.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for row in events:
            f.write(json.dumps(row, default=str) + "\n")


atexit.register(flush)
pool = get_engine().sync_engine.pool
original_get = pool._do_get


def pool_get():
    started = time.perf_counter()
    record("pool_wait_start", checked_out=pool.checkedout())
    try:
        connection = original_get()
    except BaseException as exc:
        record(
            "pool_wait_error",
            checked_out=pool.checkedout(),
            elapsed_ms=(time.perf_counter() - started) * 1000,
            exception=repr(exc),
        )
        raise
    record(
        "pool_acquired",
        connection=id(connection),
        checked_out=pool.checkedout(),
        elapsed_ms=(time.perf_counter() - started) * 1000,
    )
    return connection


pool._do_get = pool_get


@event.listens_for(pool, "checkin")
def checkin(dbapi_connection, connection_record):
    record("pool_checkin", connection=id(connection_record), checked_out=pool.checkedout())


original_run = protocol.RequestResponseCycle.run_asgi


async def run_asgi(cycle, application):
    headers = dict(cycle.scope.get("headers", []))
    rid = headers.get(b"idempotency-key", b"non-call").decode()
    token = active_request.set(rid)
    record(
        "request_start",
        peer=cycle.scope.get("client"),
        transport=id(cycle.transport),
        path=cycle.scope["path"],
    )

    async def traced_app(scope, receive, send):
        async def traced_send(message):
            if message["type"] == "http.response.start":
                record(
                    "response_start",
                    status=message["status"],
                    connection_header=[
                        v.decode()
                        for k, v in message.get("headers", [])
                        if k.lower() == b"connection"
                    ],
                )
            return await send(message)

        try:
            return await application(scope, receive, traced_send)
        except BaseException as exc:
            record("application_exception", exception=repr(exc), traceback=traceback.format_exc())
            raise

    try:
        return await original_run(cycle, traced_app)
    finally:
        record("request_end", transport=id(cycle.transport), closing=cycle.transport.is_closing())
        active_request.reset(token)


protocol.RequestResponseCycle.run_asgi = run_asgi
original_lost = protocol.HttpToolsProtocol.connection_lost


def connection_lost(instance, exc):
    record(
        "connection_lost",
        peer=instance.client,
        transport=id(instance.transport),
        exception=repr(exc),
    )
    return original_lost(instance, exc)


protocol.HttpToolsProtocol.connection_lost = connection_lost
original_shutdown = uvicorn.Server.shutdown


async def shutdown(server, sockets=None):
    try:
        return await original_shutdown(server, sockets=sockets)
    finally:
        flush()


uvicorn.Server.shutdown = shutdown

if __name__ == "__main__":
    try:
        uvicorn.run(app, host="0.0.0.0", port=8000, http="httptools", access_log=False)
    finally:
        flush()
