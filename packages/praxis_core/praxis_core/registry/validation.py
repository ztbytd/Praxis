from typing import Any
from urllib.parse import urlsplit

from jsonschema import SchemaError
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from jsonschema.validators import validator_for

from praxis_core.domain import AdapterType
from praxis_core.errors import DomainValidationError
from praxis_core.execution.database_adapter import ATOMIC_BATCH_OPERATION
from praxis_core.execution.function_adapter import BUILTIN_FUNCTIONS


def validate_json_schema(
    schema: dict[str, Any], *, field_name: str, require_object: bool = False
) -> None:
    try:
        validator_class = validator_for(schema)
        validator_class.check_schema(schema)
    except SchemaError as exc:
        raise DomainValidationError(
            f"{field_name} is not a valid JSON Schema",
            details={"path": list(exc.absolute_schema_path), "reason": exc.message},
        ) from exc

    if require_object and schema.get("type") != "object":
        raise DomainValidationError(
            f"{field_name} must describe an object",
            details={"path": ["type"], "reason": "expected object"},
        )


def validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> None:
    validator_class = validator_for(schema)
    validator = validator_class(schema)
    errors = sorted(validator.iter_errors(arguments), key=lambda error: list(error.absolute_path))
    if not errors:
        return

    error: JsonSchemaValidationError = errors[0]
    raise DomainValidationError(
        "Tool arguments do not match the published schema",
        details={"path": list(error.absolute_path), "reason": error.message},
    )


def validate_adapter_config(adapter_type: AdapterType, config: dict[str, Any]) -> None:
    required_fields = {
        AdapterType.HTTP: {"url", "method"},
        AdapterType.FUNCTION: {"function"},
        AdapterType.MCP: {"server", "tool"},
        AdapterType.DATABASE: {"operation"},
    }[adapter_type]
    missing = sorted(required_fields - config.keys())
    if missing:
        raise DomainValidationError(
            "Adapter configuration is incomplete",
            details={"missing_fields": missing, "adapter_type": adapter_type.value},
        )
    if adapter_type is AdapterType.FUNCTION and str(config["function"]) not in BUILTIN_FUNCTIONS:
        raise DomainValidationError(
            "Built-in function is not allowlisted",
            details={"function": str(config["function"])},
        )
    if adapter_type is AdapterType.DATABASE:
        supported_fields = {"operation"}
        unsupported = sorted(config.keys() - supported_fields)
        if unsupported or config["operation"] != ATOMIC_BATCH_OPERATION:
            raise DomainValidationError(
                "Database adapter only supports the allowlisted atomic batch operation",
                details={
                    "operation": str(config["operation"]),
                    "unsupported_fields": unsupported,
                },
            )
    if adapter_type is AdapterType.MCP:
        supported_fields = {"server", "tool", "timeout_seconds", "allow_private_network"}
        unsupported = sorted(config.keys() - supported_fields)
        if unsupported:
            raise DomainValidationError(
                "MCP adapter only supports credential-free Streamable HTTP configuration",
                details={"unsupported_fields": unsupported},
            )
        timeout = config.get("timeout_seconds", 30)
        if isinstance(timeout, bool) or not isinstance(timeout, int | float):
            raise DomainValidationError("MCP timeout_seconds must be a number")
        if not 0.1 <= float(timeout) <= 120:
            raise DomainValidationError("MCP timeout_seconds must be between 0.1 and 120")
        allow_private = config.get("allow_private_network", False)
        if not isinstance(allow_private, bool):
            raise DomainValidationError("MCP allow_private_network must be a boolean")
        parsed = urlsplit(str(config["server"]))
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise DomainValidationError("MCP server must be an HTTP(S) URL")
        if parsed.username or parsed.password or parsed.fragment:
            raise DomainValidationError("MCP server URL cannot contain credentials or fragments")


def validate_sensitive_fields(input_schema: dict[str, Any], fields: list[str]) -> None:
    properties = input_schema.get("properties", {})
    unknown = sorted(set(fields) - properties.keys())
    if unknown:
        raise DomainValidationError(
            "Sensitive fields must exist in the input schema",
            details={"unknown_fields": unknown},
        )
