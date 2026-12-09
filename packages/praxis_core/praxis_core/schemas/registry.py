import re
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from praxis_core.domain import (
    AdapterType,
    PolicyEffect,
    RecoveryType,
    RiskLevel,
    ToolStatus,
    ToolVersionStatus,
)


class ToolCreate(BaseModel):
    workspace_id: UUID
    slug: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,99}$")
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)


class ToolRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    slug: str
    name: str
    description: str
    status: ToolStatus


class ToolVersionCreate(BaseModel):
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    adapter_type: AdapterType
    adapter_config: dict[str, Any]
    risk_level: RiskLevel
    recovery_type: RecoveryType
    compensation_config: "CompensationConfig | None" = None
    sensitive_fields: list[str] = Field(default_factory=list)


class CompensationConfig(BaseModel):
    tool_id: UUID
    tool_version: int | None = Field(default=None, ge=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_mapping: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_result_mapping(self) -> Self:
        overlap = sorted(self.arguments.keys() & self.result_mapping.keys())
        if overlap:
            raise ValueError(
                "static arguments and result_mapping cannot target the same fields: "
                + ", ".join(overlap)
            )
        for target, pointer in self.result_mapping.items():
            if not target.strip():
                raise ValueError("result_mapping target fields cannot be empty")
            if re.fullmatch(r"(?:/(?:[^~/]|~[01])*)*", pointer) is None:
                raise ValueError(
                    f"result_mapping pointer for {target!r} must be an RFC 6901 JSON Pointer"
                )
        return self


class ToolVersionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tool_id: UUID
    version: int
    status: ToolVersionStatus
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None
    adapter_type: AdapterType
    adapter_config: dict[str, Any]
    risk_level: RiskLevel
    recovery_type: RecoveryType
    compensation_config: dict[str, Any] | None
    sensitive_fields: list[str]


class DiscoveryTool(BaseModel):
    id: UUID
    slug: str
    name: str
    description: str
    version: int
    input_schema: dict[str, Any]
    risk_level: RiskLevel
    required_action: PolicyEffect


class ToolDiscoveryResponse(BaseModel):
    tools: list[DiscoveryTool]
