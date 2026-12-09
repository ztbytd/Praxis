import pytest
from pydantic import ValidationError

from praxis_core.schemas.registry import CompensationConfig
from praxis_core.services.recovery import CompensationMappingError, RecoveryService


def test_compensation_config_accepts_static_and_result_arguments() -> None:
    config = CompensationConfig(
        tool_id="00000000-0000-0000-0000-000000000001",
        arguments={"reason": "downstream_failed"},
        result_mapping={
            "reservation_id": "/reservation/id",
            "first_item": "/items/0/value",
            "escaped": "/a~1b/~0key",
        },
    )

    assert config.result_mapping["reservation_id"] == "/reservation/id"


@pytest.mark.parametrize(
    ("arguments", "result_mapping"),
    [
        ({"reservation_id": "static"}, {"reservation_id": "/reservation/id"}),
        ({}, {"reservation_id": "reservation/id"}),
        ({}, {"reservation_id": "/bad~2escape"}),
        ({}, {"": "/reservation/id"}),
    ],
)
def test_compensation_config_rejects_ambiguous_or_invalid_mapping(
    arguments: dict[str, str], result_mapping: dict[str, str]
) -> None:
    with pytest.raises(ValidationError):
        CompensationConfig(
            tool_id="00000000-0000-0000-0000-000000000001",
            arguments=arguments,
            result_mapping=result_mapping,
        )


def test_compensation_arguments_resolve_nested_json_pointer_without_aliasing() -> None:
    result = {
        "reservation": {"id": "reservation-42"},
        "items": [{"value": {"token": "first"}}],
        "a/b": {"~key": "escaped"},
    }

    arguments = RecoveryService._compensation_arguments(
        {
            "arguments": {"reason": "downstream_failed"},
            "result_mapping": {
                "reservation_id": "/reservation/id",
                "payload": "/items/0/value",
                "escaped": "/a~1b/~0key",
            },
        },
        result,
    )

    assert arguments == {
        "reason": "downstream_failed",
        "reservation_id": "reservation-42",
        "payload": {"token": "first"},
        "escaped": "escaped",
    }
    arguments["payload"]["token"] = "changed"
    assert result["items"][0]["value"]["token"] == "first"


def test_missing_compensation_result_mapping_requires_manual_resolution() -> None:
    with pytest.raises(CompensationMappingError, match="did not resolve"):
        RecoveryService._compensation_arguments(
            {"result_mapping": {"reservation_id": "/missing"}},
            {"reservation": {"id": "reservation-42"}},
        )
