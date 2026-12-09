from typing import Any

import httpx2
import pytest

from praxis_core.execution import ToolExecutionError
from praxis_core.execution.http_adapter import HttpToolAdapter


async def public_resolver(_: str, __: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exception,unknown,retryable",
    [
        (httpx2.ReadError, True, False),
        (httpx2.WriteError, True, False),
        (httpx2.RemoteProtocolError, True, False),
        (httpx2.ConnectError, False, True),
    ],
)
async def test_transport_failure_does_not_misclassify_possible_side_effect(
    exception: type[httpx2.HTTPError], unknown: bool, retryable: bool
) -> None:
    async def handler(request: httpx2.Request) -> httpx2.Response:
        raise exception("injected failure", request=request)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        with pytest.raises(ToolExecutionError) as error:
            await HttpToolAdapter(client=client, resolver=public_resolver).invoke(
                {"url": "https://example.com/write", "method": "POST"},
                {"value": 1},
                "idem-network-outcome",
            )
    assert error.value.outcome_unknown is unknown
    assert error.value.retryable is retryable


@pytest.mark.asyncio
async def test_http_adapter_returns_normalized_json() -> None:
    async def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["Idempotency-Key"] == "idem-123456"
        assert request.url.params["city"] == "shenzhen"
        return httpx2.Response(200, json={"temperature": 30})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        result = await HttpToolAdapter(client=client, resolver=public_resolver).invoke(
            {"url": "https://example.com/weather", "method": "GET"},
            {"city": "shenzhen"},
            "idem-123456",
        )

    assert result.result == {"status_code": 200, "body": {"temperature": 30}}
    assert result.response_meta["response_bytes"] > 0


@pytest.mark.asyncio
async def test_private_destination_is_blocked_before_sending() -> None:
    called = False

    async def private_resolver(_: str, __: int) -> list[str]:
        return ["127.0.0.1"]

    async def handler(_: httpx2.Request) -> httpx2.Response:
        nonlocal called
        called = True
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        with pytest.raises(ToolExecutionError) as exc_info:
            await HttpToolAdapter(client=client, resolver=private_resolver).invoke(
                {"url": "http://internal.example/action", "method": "POST"},
                {},
                "idem-private",
            )

    assert exc_info.value.code == "HTTP_PRIVATE_ADDRESS_BLOCKED"
    assert called is False


@pytest.mark.asyncio
async def test_response_size_limit_is_enforced() -> None:
    async def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=b"x" * 2048)

    config: dict[str, Any] = {
        "url": "https://example.com/large",
        "method": "GET",
        "max_response_bytes": 1024,
    }
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        with pytest.raises(ToolExecutionError) as exc_info:
            await HttpToolAdapter(client=client, resolver=public_resolver).invoke(
                config, {}, "idem-large"
            )

    assert exc_info.value.code == "HTTP_RESPONSE_TOO_LARGE"
