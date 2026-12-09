from typing import Any
from uuid import UUID

from sqlalchemy import JSON, Enum, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from praxis_core.db import Base
from praxis_core.domain import PolicyEffect, PolicyStatus
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class Policy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_policy_workspace_name"),)

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160))
    status: Mapped[PolicyStatus] = mapped_column(
        Enum(
            PolicyStatus,
            name="policy_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=PolicyStatus.DRAFT,
    )

    versions: Mapped[list["PolicyVersion"]] = relationship(
        back_populates="policy", cascade="all, delete-orphan", order_by="PolicyVersion.version"
    )


class PolicyVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("policy_id", "version", name="uq_policy_version"),)

    policy_id: Mapped[UUID] = mapped_column(
        ForeignKey("policies.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    effect: Mapped[PolicyEffect] = mapped_column(
        Enum(
            PolicyEffect,
            name="policy_effect",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    priority: Mapped[int] = mapped_column(Integer, default=0)
    subjects: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    resources: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    policy: Mapped[Policy] = relationship(back_populates="versions")
