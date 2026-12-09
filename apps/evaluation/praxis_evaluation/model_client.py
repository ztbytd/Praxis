"""Auditable bounded retries for transport failures; model mistakes are retained."""

import asyncio
import json
import random
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any, Literal, cast

import httpx2


def append_event(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


class ModelServiceUnavailable(RuntimeError):
    """Account-level access failure: abort the batch instead of scoring more episodes."""


class ModelClient:
    retry_statuses = frozenset({408, 425, 429, 500, 502, 503, 504})

    def __init__(
        self,
        client: httpx2.AsyncClient,
        key: str,
        model: str,
        events: Path,
        attempts: int = 4,
        seed: int = 20261001,
        token_limit_field: Literal["max_completion_tokens", "max_tokens"] = "max_completion_tokens",
        thinking: Literal["enabled", "disabled"] | None = None,
    ) -> None:
        self.client = client
        self.key = key
        self.model = model
        self.events = events
        self.attempts = attempts
        self.rng = random.Random(seed)
        self.token_limit_field = token_limit_field
        self.thinking = thinking

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], identity: dict[str, Any]
    ) -> dict[str, Any]:
        request: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            self.token_limit_field: 800,
        }
        if self.thinking is not None:
            request["thinking"] = {"type": self.thinking}
        logical_started = perf_counter()
        for attempt in range(1, self.attempts + 1):
            started = perf_counter()
            retryable = False
            response = None
            event: dict[str, Any] = {
                "at_utc": datetime.now(UTC).isoformat(),
                "type": "model_attempt",
                **identity,
                "attempt": attempt,
                "request": request,
            }
            try:
                response = await self.client.post(
                    "/chat/completions",
                    headers={"Authorization": f"Bearer {self.key}"},
                    json=request,
                    timeout=90,
                )
                event["http_status"] = response.status_code
                retryable = response.status_code in self.retry_statuses
                if response.is_success:
                    body = response.json()
                    event["response"] = body
                    event["latency_ms"] = (perf_counter() - started) * 1000
                    event["logical_latency_ms"] = (perf_counter() - logical_started) * 1000
                    # Semantic errors never trigger transport retries or sample deletion.
                    if not isinstance(body.get("choices"), list) or not body["choices"]:
                        raise ValueError("successful model response has no choices")
                    append_event(self.events, event)
                    return cast(dict[str, Any], body)
                event["error_type"] = "HTTPStatusError"
                with suppress(ValueError, TypeError, AttributeError):
                    provider_error = response.json().get("error", {})
                    if isinstance(provider_error, dict):
                        code = str(provider_error.get("code") or "")[:100]
                        message = str(provider_error.get("message") or "")
                        event["provider_error_code"] = code.replace(self.key, "[REDACTED]")
                        event["provider_error_message"] = message.replace(self.key, "[REDACTED]")[
                            :1000
                        ]
            except httpx2.TransportError as exc:
                retryable = True
                event["error_type"] = type(exc).__name__
                event["billing_unknown"] = True
            except (ValueError, json.JSONDecodeError) as exc:
                event["error_type"] = type(exc).__name__
                event["retryable"] = False
                append_event(self.events, event)
                raise
            event["latency_ms"] = (perf_counter() - started) * 1000
            event["retryable"] = retryable
            delay = min(2**attempt, 12) + self.rng.random()
            if response is not None:
                with suppress(ValueError):
                    delay = min(max(delay, float(response.headers.get("retry-after", "0"))), 30)
            event["retry_delay_seconds"] = delay if retryable and attempt < self.attempts else 0
            append_event(self.events, event)
            if response is not None and response.status_code in {401, 402, 403}:
                raise ModelServiceUnavailable(
                    "model provider account unavailable: "
                    + str(event.get("provider_error_code") or response.status_code)
                )
            if not retryable or attempt == self.attempts:
                raise RuntimeError(
                    f"model request failed after attempt {attempt}: "
                    f"{event.get('http_status', event.get('error_type'))}"
                )
            await asyncio.sleep(delay)
        raise AssertionError("retry loop did not return")
