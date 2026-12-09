from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from praxis_core.db import Base
from praxis_core.domain import RecoveryActionType, RecoveryStatus, ToolCallStatus
from praxis_core.errors import ConflictError
from praxis_core.models import AuditEvent, RecoveryAction, ToolCall
from praxis_core.services.recovery import RecoveryService


class MustNotExecute:
    async def invoke(self, *args, **kwargs):
        raise AssertionError("Reconciliation/blocked predecessors must never invoke tools")


async def seed():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        call = ToolCall(
            workspace_id=uuid4(),
            trace_id=uuid4(),
            principal_id=uuid4(),
            tool_id=uuid4(),
            tool_version_id=uuid4(),
            idempotency_key="source",
            arguments={},
            arguments_hash="a" * 64,
            request_hash="b" * 64,
            status=ToolCallStatus.FAILED,
            environment="test",
        )
        s.add(call)
        await s.flush()
        first = RecoveryAction(
            workspace_id=call.workspace_id,
            trigger_call_id=call.id,
            source_call_id=call.id,
            action_type=RecoveryActionType.COMPENSATION,
            status=RecoveryStatus.RUNNING,
            sequence=1,
            reason_code="test",
            started_at=datetime.now(UTC),
        )
        second = RecoveryAction(
            workspace_id=call.workspace_id,
            trigger_call_id=call.id,
            source_call_id=uuid4(),
            action_type=RecoveryActionType.COMPENSATION,
            status=RecoveryStatus.PENDING,
            sequence=2,
            reason_code="test",
        )
        s.add_all([first, second])
        await s.commit()
        return engine, factory, call, first, second


@pytest.mark.parametrize(
    "prior",
    [
        RecoveryStatus.PENDING,
        RecoveryStatus.RUNNING,
        RecoveryStatus.FAILED,
        RecoveryStatus.MANUAL_REVIEW,
    ],
)
async def test_dependency_cannot_be_skipped(prior):
    engine, factory, _, first, second = await seed()
    try:
        async with factory() as s:
            first = await s.get(RecoveryAction, first.id)
            first.status = prior
            await s.commit()
            await RecoveryService(s, MustNotExecute())._process_one(second.id)
        async with factory() as s:
            second = await s.get(RecoveryAction, second.id)
            assert second.status == (
                RecoveryStatus.PENDING
                if prior in {RecoveryStatus.PENDING, RecoveryStatus.RUNNING}
                else RecoveryStatus.MANUAL_REVIEW
            )
    finally:
        await engine.dispose()


@pytest.mark.parametrize("durable", [None, ToolCallStatus.EXECUTING, ToolCallStatus.SUCCEEDED])
async def test_interrupted_reconciliation_never_replays_external_effect(durable):
    engine, factory, source, first, _ = await seed()
    try:
        async with factory() as s:
            if durable is not None:
                s.add(
                    ToolCall(
                        workspace_id=source.workspace_id,
                        trace_id=source.trace_id,
                        principal_id=source.principal_id,
                        tool_id=source.tool_id,
                        tool_version_id=source.tool_version_id,
                        idempotency_key=f"recovery-{first.id}",
                        arguments={},
                        arguments_hash="c" * 64,
                        request_hash="d" * 64,
                        status=durable,
                        environment="recovery",
                    )
                )
                await s.commit()
            service = RecoveryService(s, MustNotExecute())
            with pytest.raises(ConflictError, match="Stop"):
                await service.reconcile_interrupted(source.workspace_id, first.id)
            result = await service.reconcile_interrupted(
                source.workspace_id, first.id, worker_stopped=True
            )
            assert result.status == (
                RecoveryStatus.SUCCEEDED
                if durable == ToolCallStatus.SUCCEEDED
                else RecoveryStatus.MANUAL_REVIEW
            )
            with pytest.raises(ConflictError, match="Only"):
                await service.reconcile_interrupted(
                    source.workspace_id, first.id, worker_stopped=True
                )
        async with factory() as s:
            assert len(list(await s.scalars(select(AuditEvent)))) == 1
    finally:
        await engine.dispose()
