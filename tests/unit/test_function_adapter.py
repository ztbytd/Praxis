import pytest

from praxis_core.execution import ToolExecutionError
from praxis_core.execution.function_adapter import FunctionToolAdapter


@pytest.mark.asyncio
async def test_builtin_function_adapter_executes_allowlisted_functions() -> None:
    adapter = FunctionToolAdapter()

    summed = await adapter.invoke(
        {"function": "praxis.sum"}, {"values": [1, 2.5, 3]}, "function-call-1"
    )
    formatted = await adapter.invoke(
        {"function": "praxis.format_message"},
        {
            "template": "Weather in {city}: {condition}",
            "values": {"city": "Shenzhen", "condition": "sunny"},
        },
        "function-call-2",
    )

    assert summed.result == {"total": 6.5}
    assert formatted.result == {"message": "Weather in Shenzhen: sunny"}
    assert summed.response_meta["execution_mode"] == "allowlisted_builtin"


@pytest.mark.asyncio
async def test_builtin_function_adapter_rejects_unknown_function() -> None:
    with pytest.raises(ToolExecutionError) as raised:
        await FunctionToolAdapter().invoke(
            {"function": "os.system"}, {"command": "whoami"}, "function-call-3"
        )

    assert raised.value.code == "FUNCTION_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_builtin_function_adapter_validates_function_arguments() -> None:
    with pytest.raises(ToolExecutionError) as raised:
        await FunctionToolAdapter().invoke(
            {"function": "praxis.sum"}, {"values": [1, "two"]}, "function-call-4"
        )

    assert raised.value.code == "FUNCTION_ARGUMENT_ERROR"
