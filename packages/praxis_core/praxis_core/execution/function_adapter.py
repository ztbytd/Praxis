import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from praxis_core.execution.executor import ExecutionResult, ToolExecutionError

FunctionHandler = Callable[[dict[str, Any], str], dict[str, Any] | Awaitable[dict[str, Any]]]


def echo(arguments: dict[str, Any], _: str) -> dict[str, Any]:
    return dict(arguments)


def sum_values(arguments: dict[str, Any], _: str) -> dict[str, Any]:
    values = arguments.get("values")
    if not isinstance(values, list) or not all(
        isinstance(value, (int, float)) and not isinstance(value, bool) for value in values
    ):
        raise ToolExecutionError(
            "FUNCTION_ARGUMENT_ERROR", "praxis.sum requires a numeric values array"
        )
    return {"total": sum(values)}


def format_message(arguments: dict[str, Any], _: str) -> dict[str, Any]:
    template = arguments.get("template")
    values = arguments.get("values", {})
    if not isinstance(template, str) or not isinstance(values, dict):
        raise ToolExecutionError(
            "FUNCTION_ARGUMENT_ERROR",
            "praxis.format_message requires template and values",
        )
    try:
        return {"message": template.format_map(values)}
    except (KeyError, ValueError) as exc:
        raise ToolExecutionError(
            "FUNCTION_FORMAT_ERROR", "Message template could not be rendered"
        ) from exc


BUILTIN_FUNCTIONS: dict[str, FunctionHandler] = {
    "praxis.echo": echo,
    "praxis.sum": sum_values,
    "praxis.format_message": format_message,
}


class FunctionToolAdapter:
    def __init__(self, functions: dict[str, FunctionHandler] | None = None) -> None:
        self.functions = dict(BUILTIN_FUNCTIONS if functions is None else functions)

    async def invoke(
        self,
        config: dict[str, Any],
        arguments: dict[str, Any],
        idempotency_key: str,
    ) -> ExecutionResult:
        name = str(config["function"])
        handler = self.functions.get(name)
        if handler is None:
            raise ToolExecutionError(
                "FUNCTION_NOT_ALLOWED", f"Built-in function {name} is not allowed"
            )
        timeout = min(max(float(config.get("timeout_seconds", 5)), 0.1), 30.0)
        try:
            value = handler(arguments, idempotency_key)
            if inspect.isawaitable(value):
                result = await asyncio.wait_for(value, timeout=timeout)
            else:
                result = value
        except TimeoutError as exc:
            raise ToolExecutionError(
                "FUNCTION_TIMEOUT", "Built-in function timed out", retryable=False
            ) from exc
        except ToolExecutionError:
            raise
        except Exception as exc:
            raise ToolExecutionError(
                "FUNCTION_FAILED", "Built-in function failed", retryable=False
            ) from exc
        if not isinstance(result, dict):
            raise ToolExecutionError(
                "FUNCTION_RESULT_INVALID", "Built-in function must return an object"
            )
        return ExecutionResult(
            result=result,
            response_meta={"function": name, "execution_mode": "allowlisted_builtin"},
        )
