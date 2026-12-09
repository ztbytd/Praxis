import asyncio
import ipaddress
import json
import socket
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx2

from praxis_core.execution.executor import ExecutionResult, ToolExecutionError

Resolver = Callable[[str, int], Awaitable[list[str]]]


class HttpToolAdapter:
    allowed_methods = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
    forbidden_headers = frozenset(
        {"authorization", "proxy-authorization", "connection", "host", "transfer-encoding"}
    )

    def __init__(
        self,
        *,
        client: httpx2.AsyncClient | None = None,
        resolver: Resolver | None = None,
    ) -> None:
        self.client = client
        self.resolver = resolver or self._resolve

    async def invoke(
        self,
        config: dict[str, Any],
        arguments: dict[str, Any],
        idempotency_key: str,
    ) -> ExecutionResult:
        url = await self.validate_target(
            str(config["url"]), bool(config.get("allow_private_network", False))
        )
        method = str(config["method"]).upper()
        if method not in self.allowed_methods:
            raise ToolExecutionError("HTTP_METHOD_BLOCKED", f"HTTP method {method} is blocked")
        timeout = min(max(float(config.get("timeout_seconds", 10)), 0.1), 30.0)
        max_bytes = min(max(int(config.get("max_response_bytes", 1_048_576)), 1_024), 10_485_760)
        headers = self._safe_headers(config.get("headers", {}))
        headers["Idempotency-Key"] = idempotency_key
        argument_location = str(
            config.get("argument_location", "query" if method == "GET" else "json")
        )
        request_kwargs: dict[str, Any] = {"headers": headers, "timeout": timeout}
        if argument_location == "query":
            request_kwargs["params"] = arguments
        elif argument_location == "json":
            request_kwargs["json"] = arguments
        else:
            raise ToolExecutionError(
                "HTTP_ARGUMENT_LOCATION_INVALID",
                "HTTP arguments must be placed in query or json",
            )

        if self.client is not None:
            return await self._send(self.client, method, url, request_kwargs, max_bytes)
        async with httpx2.AsyncClient(follow_redirects=False, trust_env=False) as client:
            return await self._send(client, method, url, request_kwargs, max_bytes)

    async def validate_target(self, url: str, allow_private: bool = False) -> str:
        validated = self._validate_url(url)
        await self._validate_destination(validated, allow_private)
        return validated

    async def _send(
        self,
        client: httpx2.AsyncClient,
        method: str,
        url: str,
        request_kwargs: dict[str, Any],
        max_bytes: int,
    ) -> ExecutionResult:
        try:
            async with client.stream(method, url, **request_kwargs) as response:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ToolExecutionError(
                            "HTTP_RESPONSE_TOO_LARGE",
                            "Tool response exceeded the configured byte limit",
                        )
                content_type = response.headers.get("content-type", "")
                response_meta: dict[str, Any] = {
                    "status_code": response.status_code,
                    "content_type": content_type,
                    "response_bytes": len(body),
                }
                if not 200 <= response.status_code < 300:
                    raise ToolExecutionError(
                        "HTTP_UPSTREAM_ERROR",
                        f"Tool returned HTTP {response.status_code}",
                        details=response_meta,
                        retryable=response.status_code >= 500,
                    )
                parsed_body = self._parse_body(bytes(body), content_type)
                return ExecutionResult(
                    result={"status_code": response.status_code, "body": parsed_body},
                    response_meta=response_meta,
                )
        except ToolExecutionError:
            raise
        except httpx2.TimeoutException as exc:
            raise ToolExecutionError(
                "HTTP_TIMEOUT",
                "Tool request timed out and the remote outcome is unknown",
                retryable=False,
                outcome_unknown=True,
            ) from exc
        except httpx2.ConnectError as exc:
            raise ToolExecutionError(
                "HTTP_TRANSPORT_ERROR", "Tool request failed", retryable=True
            ) from exc
        except httpx2.HTTPError as exc:
            raise ToolExecutionError(
                "HTTP_TRANSPORT_OUTCOME_UNKNOWN",
                "Tool connection failed after the request may have been sent",
                retryable=False,
                outcome_unknown=True,
            ) from exc

    async def _validate_destination(self, url: str, allow_private: bool) -> None:
        parsed = urlsplit(url)
        assert parsed.hostname is not None
        addresses = await self.resolver(
            parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
        )
        if not addresses:
            raise ToolExecutionError("HTTP_DNS_FAILED", "Tool hostname did not resolve")
        if allow_private:
            return
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if not ip.is_global:
                raise ToolExecutionError(
                    "HTTP_PRIVATE_ADDRESS_BLOCKED",
                    "Tool destination resolves to a non-public network address",
                )

    @staticmethod
    def _validate_url(url: str) -> str:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ToolExecutionError("HTTP_URL_INVALID", "Tool URL must use HTTP or HTTPS")
        if parsed.username or parsed.password or parsed.fragment:
            raise ToolExecutionError(
                "HTTP_URL_INVALID", "Tool URL cannot contain credentials or fragments"
            )
        return url

    def _safe_headers(self, configured: object) -> dict[str, str]:
        if not isinstance(configured, dict):
            raise ToolExecutionError("HTTP_HEADERS_INVALID", "HTTP headers must be an object")
        headers = {str(key): str(value) for key, value in configured.items()}
        blocked = sorted(key for key in headers if key.lower() in self.forbidden_headers)
        if blocked:
            raise ToolExecutionError(
                "HTTP_HEADER_BLOCKED",
                "Tool configuration contains blocked HTTP headers",
                details={"headers": blocked},
            )
        return headers

    @staticmethod
    def _parse_body(body: bytes, content_type: str) -> Any:
        if "json" in content_type.lower():
            try:
                return json.loads(body)
            except json.JSONDecodeError as exc:
                raise ToolExecutionError("HTTP_INVALID_JSON", "Tool returned invalid JSON") from exc
        return body.decode("utf-8", errors="replace")

    @staticmethod
    async def _resolve(hostname: str, port: int) -> list[str]:
        loop = asyncio.get_running_loop()
        results = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        return sorted({str(result[4][0]) for result in results})
