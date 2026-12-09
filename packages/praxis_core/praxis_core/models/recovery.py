from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from praxis_core.db import Base
from praxis_core.domain import RecoveryActionType, RecoveryStatus
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class RecoveryAction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "recovery_actions"
    __table_args__ = (
        UniqueConstraint("trigger_call_id", "source_call_id", name="uq_recovery_trigger_source"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    trigger_call_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="CASCADE"), index=True
    )
    source_call_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="CASCADE"), index=True
    )
    action_type: Mapped[RecoveryActionType] = mapped_column(
        Enum(
            RecoveryActionType,
            name="recovery_action_type",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    status: Mapped[RecoveryStatus] = mapped_column(
        Enum(
            RecoveryStatus,
            name="recovery_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        index=True,
    )
    sequence: Mapped[int] = mapped_column(Integer)
    reason_code: Mapped[str] = mapped_column(String(120))
    compensation_tool_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tools.id", ondelete="RESTRICT"), nullable=True
    )
    compensation_tool_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compensation_call_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="SET NULL"), nullable=True
    )
    encrypted_arguments: Mapped[str | None] = mapped_column(Text, nullable=True)
    encryption_key_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
