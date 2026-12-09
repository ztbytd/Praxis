from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from praxis_core.db import Base
from praxis_core.domain import (
    AccountStatus,
    ApproverMode,
    PrincipalKind,
    PrincipalStatus,
    WorkspaceStatus,
)
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"

    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    status: Mapped[WorkspaceStatus] = mapped_column(
        Enum(
            WorkspaceStatus,
            name="workspace_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=WorkspaceStatus.ACTIVE,
    )


class UserAccount(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "user_accounts"

    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(512))
    status: Mapped[AccountStatus] = mapped_column(
        Enum(
            AccountStatus,
            name="account_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=AccountStatus.ACTIVE,
    )
    session_version: Mapped[int] = mapped_column(Integer, default=1)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False)


class PasswordResetToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "password_reset_tokens"

    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("user_accounts.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    account: Mapped[UserAccount] = relationship()


class RegistrationCode(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "registration_codes"

    email: Mapped[str] = mapped_column(String(320), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    attempts_remaining: Mapped[int] = mapped_column(Integer, default=5)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Principal(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "principals"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug", name="uq_principal_workspace_slug"),
        UniqueConstraint("workspace_id", "account_id", name="uq_principal_workspace_account"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True
    )
    slug: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[PrincipalKind] = mapped_column(
        Enum(
            PrincipalKind,
            name="principal_kind",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        )
    )
    status: Mapped[PrincipalStatus] = mapped_column(
        Enum(
            PrincipalStatus,
            name="principal_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=PrincipalStatus.ACTIVE,
    )
    approver_mode: Mapped[ApproverMode] = mapped_column(
        Enum(
            ApproverMode,
            name="approver_mode",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        default=ApproverMode.INHERIT,
    )

    workspace: Mapped[Workspace] = relationship()
    account: Mapped[UserAccount | None] = relationship()
    memberships: Mapped[list["WorkspaceMembership"]] = relationship(
        back_populates="principal", cascade="all, delete-orphan"
    )


class WorkspaceMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspace_memberships"
    __table_args__ = (
        UniqueConstraint("workspace_id", "principal_id", "role", name="uq_membership_role"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(80))

    workspace: Mapped[Workspace] = relationship()
    principal: Mapped[Principal] = relationship(back_populates="memberships")


class WorkspaceApprover(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspace_approvers"
    __table_args__ = (
        UniqueConstraint("workspace_id", "principal_id", name="uq_workspace_approver"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), index=True
    )


class AgentApprover(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "agent_approvers"
    __table_args__ = (UniqueConstraint("agent_id", "principal_id", name="uq_agent_approver"),)

    agent_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), index=True
    )
    principal_id: Mapped[UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"), index=True
    )
