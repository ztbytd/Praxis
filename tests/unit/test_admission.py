import asyncio
from contextlib import suppress

import pytest

from praxis_api.admission import AdmissionMiddleware


async def invoke(gate, path="/v1/tool-calls"):
    messages = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    await gate({"type": "http", "path": path}, receive, send)
    return messages


@pytest.mark.asyncio
async def test_bounds_queue_and_keeps_health_available():
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def app(scope, receive, send):
        calls.append(scope["path"])
        if scope["path"].startswith("/v1/"):
            entered.set()
            await release.wait()

    gate = AdmissionMiddleware(app, limit=1, queue_limit=1, wait_seconds=1)
    first = asyncio.create_task(invoke(gate))
    await entered.wait()
    second = asyncio.create_task(invoke(gate))
    await asyncio.sleep(0)
    rejected = await invoke(gate)
    assert rejected[0]["status"] == 503
    await invoke(gate, "/health/live")
    assert calls == ["/v1/tool-calls", "/health/live"]
    release.set()
    await asyncio.gather(first, second)
    assert calls.count("/v1/tool-calls") == 2
    assert gate.outstanding == 0


@pytest.mark.asyncio
async def test_queued_cancellation_does_not_consume_capacity():
    entered = asyncio.Event()
    release = asyncio.Event()

    async def app(scope, receive, send):
        entered.set()
        await release.wait()

    gate = AdmissionMiddleware(app, limit=1, queue_limit=1, wait_seconds=1)
    first = asyncio.create_task(invoke(gate))
    await entered.wait()
    second = asyncio.create_task(invoke(gate))
    await asyncio.sleep(0)
    second.cancel()
    with suppress(asyncio.CancelledError):
        await second
    assert gate.outstanding == 1
    release.set()
    await first
    await invoke(gate)
    assert gate.outstanding == 0


@pytest.mark.asyncio
async def test_queue_timeout_never_enters_business_handler():
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def app(scope, receive, send):
        calls.append(1)
        entered.set()
        await release.wait()

    gate = AdmissionMiddleware(app, limit=1, queue_limit=1, wait_seconds=0.02)
    first = asyncio.create_task(invoke(gate))
    await entered.wait()
    response = await invoke(gate)
    assert response[0]["status"] == 503
    assert calls == [1]
    release.set()
    await first
    assert gate.outstanding == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_handler_error_or_cancellation_releases_slot(cancel):
    entered = asyncio.Event()
    calls = []

    async def app(scope, receive, send):
        calls.append(1)
        if len(calls) > 1:
            return
        entered.set()
        if cancel:
            await asyncio.Event().wait()
        raise RuntimeError("handler failure")

    gate = AdmissionMiddleware(app, limit=1, queue_limit=0, wait_seconds=1)
    first = asyncio.create_task(invoke(gate))
    await entered.wait()
    if cancel:
        first.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else RuntimeError):
        await first
    await invoke(gate)
    assert len(calls) == 2
    assert gate.outstanding == 0
