from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from praxis_core.domain import (
    AdapterType,
    ExecutionStatus,
    PolicyEffect,
    ToolCallStatus,
    TraceRelation,
)


class ToolCallCreate(BaseModel):
    workspace_id: UUID
    principal_id: UUID
    tool_id: UUID
    tool_version: int | None = Field(default=None, ge=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    trace_id: UUID | None = None
    parent_call_id: UUID | None = None
    environment: str = Field(default="development", min_length=1, max_length=80)


class ToolCallCancelRequest(BaseModel):
    reason: str = Field(default="Cancelled by requester", min_length=1, max_length=500)


class ToolCallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    trace_id: UUID
    parent_call_id: UUID | None
    principal_id: UUID
    tool_id: UUID
    tool_version_id: UUID
    idempotency_key: str
    arguments: dict[str, Any]
    environment: str
    status: ToolCallStatus
    policy_outcome: PolicyEffect | None
    policy_reason_code: str | None
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class ExecutionAttemptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    call_id: UUID
    attempt: int
    adapter_type: AdapterType
    status: ExecutionStatus
    started_at: datetime
    completed_at: datetime | None
    duration_ms: int | None
    request_meta: dict[str, Any]
    response_meta: dict[str, Any] | None
    error: dict[str, Any] | None


class ToolCallDetail(ToolCallRead):
    attempts: list[ExecutionAttemptRead]


class TraceEdgeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    from_call_id: UUID
    to_call_id: UUID
    relation: TraceRelation


class TraceRead(BaseModel):
    trace_id: UUID
    calls: list[ToolCallRead]
    edges: list[TraceEdgeRead]


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    aggregate_id: UUID
    sequence: int
    event_type: str
    actor_principal_id: UUID | None
    payload: dict[str, Any]
    previous_hash: str | None
    event_hash: str
    occurred_at: datetime
    source: str


class AuditTrailRead(BaseModel):
    call_id: UUID
    chain_valid: bool
    events: list[AuditEventRead]


class AuditExportWindowRead(BaseModel):
    occurred_from: str | None
    occurred_to: str


class AuditExportEventRead(BaseModel):
    id: UUID
    workspace_id: UUID
    aggregate_id: UUID
    sequence: int
    event_type: str
    actor_principal_id: UUID | None
    payload: dict[str, Any]
    previous_hash: str | None
    event_hash: str
    occurred_at: str
    source: str


class AuditExportChainRead(BaseModel):
    aggregate_id: UUID
    first_sequence: int
    last_sequence: int
    event_count: int
    start_previous_hash: str | None
    head_hash: str
    complete_from_chain_start: bool
    segment_valid: bool


class AuditExportPayloadRead(BaseModel):
    format: str
    workspace_id: UUID
    signing_key_id: str
    signing_public_key_sha256: str
    generated_at: str
    window: AuditExportWindowRead
    event_count: int
    all_segments_valid: bool
    chains: list[AuditExportChainRead]
    events: list[AuditExportEventRead]


class AuditExportSignatureRead(BaseModel):
    algorithm: str
    key_id: str
    public_key: str
    public_key_sha256: str
    value: str


class SignedAuditExportRead(BaseModel):
    payload: AuditExportPayloadRead
    payload_sha256: str
    signature: AuditExportSignatureRead
