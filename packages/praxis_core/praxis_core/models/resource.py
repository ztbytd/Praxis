from typing import Any
from uuid import UUID

from sqlalchemy import JSON, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from praxis_core.db import Base
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class ResourceCounter(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "resource_counters"
    __table_args__ = (
        UniqueConstraint(
            "scope_type",
            "scope_key",
            "window_key",
            name="uq_resource_counter_scope_window",
        ),
    )

    scope_type: Mapped[str] = mapped_column(String(40))
    scope_key: Mapped[str] = mapped_column(String(200))
    window_key: Mapped[str] = mapped_column(String(40))
    count: Mapped[int] = mapped_column(Integer, default=0)


class ResourceReservation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "resource_reservations"

    call_id: Mapped[UUID] = mapped_column(
        ForeignKey("tool_calls.id", ondelete="CASCADE"),
        unique=True,
        index=True,
    )
    counters: Mapped[list[dict[str, Any]]] = mapped_column(JSON)


class ResourceLimitProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "resource_limit_profiles"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", name="uq_resource_limit_profile_scope"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    principal_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), nullable=True, index=True
    )
    scope_type: Mapped[str] = mapped_column(String(40))
    scope_id: Mapped[UUID] = mapped_column(index=True)
    calls_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trace_call_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_trace_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_repeated_signature: Mapped[int | None] = mapped_column(Integer, nullable=True)
