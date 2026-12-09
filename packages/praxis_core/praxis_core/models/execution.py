from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from praxis_core.db import Base
from praxis_core.domain import (
    AdapterType,
    ExecutionStatus,
    PolicyEffect,
    ToolCallStatus,
    TraceRelation,
)
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class ToolCall(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "principal_id",
            "idempotency_key",
            name="uq_tool_call_idempotency",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    trace_id: Mapped[UUID] = mapped_column(index=True)
    parent_call_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"), index=True
    )
    tool_id: Mapped[UUID] = mapped_column(ForeignKey("tools.id", ondelete="RESTRICT"), index=True)
    tool_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_versions.id", ondelete="RESTRICT"), index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(160))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSON)
    arguments_hash: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[ToolCallStatus] = mapped_column(
        Enum(
            ToolCallStatus,
            name="tool_call_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    policy_outcome: Mapped[PolicyEffect | None] = mapped_column(
        Enum(
            PolicyEffect,
            name="tool_call_policy_effect",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        nullable=True,
    )
    policy_reason_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    environment: Mapped[str] = mapped_column(
        String(80), default="development", server_default="development"
    )
    encrypted_arguments: Mapped[str | None] = mapped_column(Text, nullable=True)
    encryption_key_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class ExecutionAttempt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "execution_attempts"
    __table_args__ = (UniqueConstraint("call_id", "attempt", name="uq_execution_attempt"),)

    call_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="CASCADE"), index=True
    )
    attempt: Mapped[int] = mapped_column(Integer)
    adapter_type: Mapped[AdapterType] = mapped_column(
        Enum(
            AdapterType,
            name="execution_adapter_type",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    status: Mapped[ExecutionStatus] = mapped_column(
        Enum(
            ExecutionStatus,
            name="execution_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    response_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class TraceEdge(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "trace_edges"
    __table_args__ = (
        UniqueConstraint("from_call_id", "to_call_id", "relation", name="uq_trace_edge"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    trace_id: Mapped[UUID] = mapped_column(index=True)
    from_call_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="CASCADE"), index=True
    )
    to_call_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="CASCADE"), index=True
    )
    relation: Mapped[TraceRelation] = mapped_column(
        Enum(
            TraceRelation,
            name="trace_relation",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )


class AuditEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "audit_events"
    __table_args__ = (UniqueConstraint("aggregate_id", "sequence", name="uq_audit_event_sequence"),)

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    aggregate_id: Mapped[UUID] = mapped_column(index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(100), index=True)
    actor_principal_id: Mapped[UUID | None] = mapped_column(nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    previous_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_hash: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text, default="praxis-api")
