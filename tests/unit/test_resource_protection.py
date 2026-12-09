from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import praxis_core.models  # noqa: F401
from praxis_core.config import Settings
from praxis_core.db import Base
from praxis_core.domain import ToolCallStatus
from praxis_core.models import ResourceCounter, ResourceReservation, ToolCall
from praxis_core.services.resource_protection import ResourceProtectionService


def _call(*, workspace_id, principal_id, tool_id) -> ToolCall:
    return ToolCall(
        workspace_id=workspace_id,
        trace_id=uuid4(),
        principal_id=principal_id,
        tool_id=tool_id,
        tool_version_id=uuid4(),
        idempotency_key=f"resource-{uuid4()}",
        arguments={},
        arguments_hash=str(uuid4()).replace("-", "") * 2,
        request_hash=str(uuid4()).replace("-", "") * 2,
        status=ToolCallStatus.VALIDATING,
        environment="test",
    )


@pytest.mark.asyncio
async def test_resource_reservation_is_idempotent_and_all_or_nothing() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    workspace_id = uuid4()
    principal_id = uuid4()
    tool_id = uuid4()
    settings = Settings(
        _env_file=None,
        workspace_calls_per_minute=10,
        principal_calls_per_minute=1,
        tool_calls_per_minute=10,
        trace_call_budget=10,
        max_repeated_signature=10,
    )

    async with session_factory() as session:
        first = _call(
            workspace_id=workspace_id,
            principal_id=principal_id,
            tool_id=tool_id,
        )
        session.add(first)
        await session.commit()
        service = ResourceProtectionService(session, settings)
        assert (await service.evaluate(first)).allowed is True
        assert (await service.evaluate(first)).allowed is True

        second = _call(
            workspace_id=workspace_id,
            principal_id=principal_id,
            tool_id=tool_id,
        )
        session.add(second)
        await session.commit()
        denied = await service.evaluate(second)
        assert denied.allowed is False
        assert denied.reason_code == "PRINCIPAL_RATE_LIMITED"

        counters = list(await session.scalars(select(ResourceCounter)))
        reservations = list(await session.scalars(select(ResourceReservation)))
        assert len(reservations) == 1
        assert all(counter.count == 1 for counter in counters)
        assert {counter.scope_type for counter in counters} == {
            "PRINCIPAL",
            "SIGNATURE",
            "TOOL",
            "TRACE",
            "WORKSPACE",
        }
    await engine.dispose()


@pytest.mark.asyncio
async def test_resource_reservation_fails_closed_when_database_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    call = _call(workspace_id=uuid4(), principal_id=uuid4(), tool_id=uuid4())

    async with session_factory() as session:
        session.add(call)
        await session.commit()

        async def unavailable(*args, **kwargs):  # type: ignore[no-untyped-def]
            raise OperationalError("SELECT", {}, RuntimeError("database unavailable"))

        monkeypatch.setattr(session, "scalar", unavailable)
        decision = await ResourceProtectionService(session, Settings(_env_file=None)).evaluate(
            call
        )

        assert decision.allowed is False
        assert decision.reason_code == "RESOURCE_COORDINATION_UNAVAILABLE"
        assert decision.details == {"strategy": "database_fail_closed"}
    await engine.dispose()
