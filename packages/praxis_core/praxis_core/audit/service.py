import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.models import AuditEvent


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def append(
        self,
        *,
        workspace_id: UUID,
        aggregate_id: UUID,
        event_type: str,
        payload: dict[str, Any],
        actor_principal_id: UUID | None,
        source: str = "praxis-api",
    ) -> AuditEvent:
        if self.session.get_bind().dialect.name == "postgresql":
            # Lock the aggregate even before its first event exists. The lock is
            # released by commit/rollback, and coordinates all API/Worker processes.
            lock_key = int.from_bytes(aggregate_id.bytes[:8], "big", signed=True)
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock_key}
            )
        previous = await self.session.scalar(
            select(AuditEvent)
            .where(AuditEvent.aggregate_id == aggregate_id)
            .order_by(AuditEvent.sequence.desc())
            .limit(1)
        )
        sequence = 1 if previous is None else previous.sequence + 1
        occurred_at = datetime.now(UTC)
        previous_hash = None if previous is None else previous.event_hash
        event_hash = self.calculate_hash(
            aggregate_id=aggregate_id,
            sequence=sequence,
            event_type=event_type,
            payload=payload,
            occurred_at=occurred_at,
            previous_hash=previous_hash,
        )
        event = AuditEvent(
            workspace_id=workspace_id,
            aggregate_id=aggregate_id,
            sequence=sequence,
            event_type=event_type,
            actor_principal_id=actor_principal_id,
            payload=payload,
            previous_hash=previous_hash,
            event_hash=event_hash,
            occurred_at=occurred_at,
            source=source,
        )
        self.session.add(event)
        await self.session.flush()
        return event

    @staticmethod
    def calculate_hash(
        *,
        aggregate_id: UUID,
        sequence: int,
        event_type: str,
        payload: dict[str, Any],
        occurred_at: datetime,
        previous_hash: str | None,
    ) -> str:
        normalized_time = (
            occurred_at.replace(tzinfo=UTC)
            if occurred_at.tzinfo is None
            else occurred_at.astimezone(UTC)
        )
        canonical = json.dumps(
            {
                "aggregate_id": str(aggregate_id),
                "sequence": sequence,
                "event_type": event_type,
                "payload": payload,
                "occurred_at": normalized_time.isoformat(timespec="microseconds"),
                "previous_hash": previous_hash,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
