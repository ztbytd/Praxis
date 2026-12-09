import pytest

from praxis_core.domain import AdapterType
from praxis_core.errors import DomainValidationError
from praxis_core.registry.validation import (
    validate_adapter_config,
    validate_arguments,
    validate_json_schema,
    validate_sensitive_fields,
)

WEATHER_SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "required": ["city"],
    "additionalProperties": False,
}


def test_valid_schema_and_arguments() -> None:
    validate_json_schema(WEATHER_SCHEMA, field_name="input_schema", require_object=True)
    validate_arguments(WEATHER_SCHEMA, {"city": "深圳"})


def test_argument_error_contains_path_and_reason() -> None:
    with pytest.raises(DomainValidationError) as exc_info:
        validate_arguments(WEATHER_SCHEMA, {"city": 42})

    assert exc_info.value.details["path"] == ["city"]
    assert "string" in str(exc_info.value.details["reason"])


def test_input_schema_must_describe_an_object() -> None:
    with pytest.raises(DomainValidationError):
        validate_json_schema({"type": "string"}, field_name="input_schema", require_object=True)


def test_adapter_requires_type_specific_fields() -> None:
    with pytest.raises(DomainValidationError) as exc_info:
        validate_adapter_config(AdapterType.HTTP, {"url": "https://example.com"})

    assert exc_info.value.details["missing_fields"] == ["method"]


def test_function_adapter_config_requires_allowlisted_name() -> None:
    validate_adapter_config(AdapterType.FUNCTION, {"function": "praxis.echo"})

    with pytest.raises(DomainValidationError, match="allowlisted"):
        validate_adapter_config(AdapterType.FUNCTION, {"function": "os.system"})


@pytest.mark.parametrize(
    "server",
    ["file:///tmp/server", "https://user:secret@example.com/mcp", "not-a-url"],
)
def test_mcp_adapter_config_requires_safe_http_url(server: str) -> None:
    with pytest.raises(DomainValidationError):
        validate_adapter_config(AdapterType.MCP, {"server": server, "tool": "weather"})


def test_sensitive_field_must_exist_in_schema() -> None:
    with pytest.raises(DomainValidationError):
        validate_sensitive_fields(WEATHER_SCHEMA, ["token"])


def test_mcp_adapter_rejects_credentials_and_unknown_configuration() -> None:
    with pytest.raises(DomainValidationError) as exc_info:
        validate_adapter_config(
            AdapterType.MCP,
            {
                "server": "https://mcp.example.com/mcp",
                "tool": "weather",
                "headers": {"Authorization": "Bearer secret"},
            },
        )

    assert exc_info.value.details["unsupported_fields"] == ["headers"]


@pytest.mark.parametrize(
    "config",
    [
        {"server": "https://mcp.example.com/mcp", "tool": "weather", "timeout_seconds": "30"},
        {"server": "https://mcp.example.com/mcp", "tool": "weather", "timeout_seconds": 0},
        {
            "server": "https://mcp.example.com/mcp",
            "tool": "weather",
            "allow_private_network": "true",
        },
    ],
)
def test_mcp_adapter_validates_transport_options(config: dict[str, object]) -> None:
    with pytest.raises(DomainValidationError):
        validate_adapter_config(AdapterType.MCP, config)