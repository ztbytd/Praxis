from typing import Any
from uuid import UUID

from sqlalchemy import JSON, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from praxis_core.db import Base
from praxis_core.domain import (
    AdapterType,
    RecoveryType,
    RiskLevel,
    ToolStatus,
    ToolVersionStatus,
)
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class Tool(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tools"
    __table_args__ = (UniqueConstraint("workspace_id", "slug", name="uq_tool_workspace_slug"),)

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[ToolStatus] = mapped_column(
        Enum(
            ToolStatus,
            name="tool_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=ToolStatus.DRAFT,
    )

    versions: Mapped[list["ToolVersion"]] = relationship(
        back_populates="tool", cascade="all, delete-orphan", order_by="ToolVersion.version"
    )


class ToolVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tool_versions"
    __table_args__ = (UniqueConstraint("tool_id", "version", name="uq_tool_version"),)

    tool_id: Mapped[UUID] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[ToolVersionStatus] = mapped_column(
        Enum(
            ToolVersionStatus,
            name="tool_version_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=ToolVersionStatus.DRAFT,
    )
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSON)
    output_schema: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    adapter_type: Mapped[AdapterType] = mapped_column(
        Enum(
            AdapterType,
            name="adapter_type",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    adapter_config: Mapped[dict[str, Any]] = mapped_column(JSON)
    risk_level: Mapped[RiskLevel] = mapped_column(
        Enum(
            RiskLevel,
            name="risk_level",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    recovery_type: Mapped[RecoveryType] = mapped_column(
        Enum(
            RecoveryType,
            name="recovery_type",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    compensation_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    sensitive_fields: Mapped[list[str]] = mapped_column(JSON, default=list)

    tool: Mapped[Tool] = relationship(back_populates="versions")
