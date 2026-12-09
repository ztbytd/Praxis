from typing import Any
from uuid import UUID

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from praxis_core.db import Base
from praxis_core.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class TransactionalRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "transactional_records"
    __table_args__ = (
        UniqueConstraint("tool_id", "record_key", name="uq_transactional_record_key"),
    )

    tool_id: Mapped[UUID] = mapped_column(
        ForeignKey("tools.id", ondelete="CASCADE"), index=True
    )
    record_key: Mapped[str] = mapped_column(String(160))
    value: Mapped[Any] = mapped_column(JSON)


class TransactionalExecution(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "transactional_executions"
    __table_args__ = (
        UniqueConstraint(
            "tool_id",
            "idempotency_key",
            name="uq_transactional_execution_idempotency",
        ),
    )

    tool_id: Mapped[UUID] = mapped_column(
        ForeignKey("tools.id", ondelete="CASCADE"), index=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(160))
    arguments_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict[str, Any]] = mapped_column(JSON)
