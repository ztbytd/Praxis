from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import praxis_core.models  # noqa: F401
from praxis_core.db import Base
from praxis_core.domain import (
    AdapterType,
    RecoveryType,
    RiskLevel,
    ToolVersionStatus,
)
from praxis_core.execution import ToolExecutionError
from praxis_core.execution.database_adapter import TransactionalDatabaseAdapter
from praxis_core.models import ToolVersion, TransactionalExecution, TransactionalRecord


def _version() -> ToolVersion:
    return ToolVersion(
        tool_id=uuid4(),
        version=1,
        status=ToolVersionStatus.PUBLISHED,
        input_schema={"type": "object"},
        adapter_type=AdapterType.DATABASE,
        adapter_config={"operation": "praxis.atomic_batch"},
        risk_level=RiskLevel.R1,
        recovery_type=RecoveryType.TRANSACTIONAL,
        sensitive_fields=[],
    )


@pytest.mark.asyncio
async def test_database_adapter_commits_and_replays_atomic_batch() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    version = _version()
    adapter = TransactionalDatabaseAdapter(session_factory)
    arguments = {
        "operations": [
            {"op": "set", "key": "first", "value": {"count": 1}},
            {"op": "set", "key": "second", "value": "ready"},
            {"op": "assert", "key": "first", "expected": {"count": 1}},
        ]
    }

    first = await adapter.invoke(version, arguments, "atomic-batch-0001")
    replayed = await adapter.invoke(version, arguments, "atomic-batch-0001")

    assert first.result == {
        "committed": True,
        "values": {"first": {"count": 1}, "second": "ready"},
    }
    assert first.response_meta == {"transaction": "committed"}
    assert replayed.result == first.result
    assert replayed.response_meta == {"transaction": "replayed"}
    async with session_factory() as session:
        assert len(list(await session.scalars(select(TransactionalRecord)))) == 2
        assert len(list(await session.scalars(select(TransactionalExecution)))) == 1
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation",
    [
        {"op": "assert", "key": "temporary", "equals": -1},
        {"op": "assert", "key": "temporary"},
        {"op": "set", "key": "temporary"},
        {"op": "delete", "key": "temporary", "unexpected": "ignored"},
    ],
)
async def test_malformed_late_step_is_rejected_before_any_database_effect(operation: dict) -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    adapter = TransactionalDatabaseAdapter(factory)
    with pytest.raises(ToolExecutionError) as captured:
        await adapter.invoke(
            _version(),
            {
                "operations": [
                    {"op": "set", "key": "temporary", "value": 105},
                    operation,
                ]
            },
            "malformed-late-operation",
        )
    assert captured.value.code == "TRANSACTION_ARGUMENTS_INVALID"
    async with factory() as session:
        assert list(await session.scalars(select(TransactionalRecord))) == []
        assert list(await session.scalars(select(TransactionalExecution))) == []
    await engine.dispose()


@pytest.mark.asyncio
async def test_explicit_null_assertion_is_valid_and_distinct_from_missing_expected() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    result = await TransactionalDatabaseAdapter(factory).invoke(
        _version(),
        {
            "operations": [
                {"op": "set", "key": "nullable", "value": None},
                {"op": "assert", "key": "nullable", "expected": None},
            ]
        },
        "explicit-null-assertion",
    )
    assert result.result == {"committed": True, "values": {"nullable": None}}
    await engine.dispose()


@pytest.mark.asyncio
async def test_database_adapter_rolls_back_all_writes_after_late_failure() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    version = _version()
    adapter = TransactionalDatabaseAdapter(session_factory)
    await adapter.invoke(
        version,
        {"operations": [{"op": "set", "key": "stable", "value": "before"}]},
        "atomic-batch-baseline",
    )

    with pytest.raises(ToolExecutionError) as captured:
        await adapter.invoke(
            version,
            {
                "operations": [
                    {"op": "set", "key": "stable", "value": "changed"},
                    {"op": "set", "key": "temporary", "value": "must-rollback"},
                    {"op": "assert", "key": "missing", "expected": "present"},
                ]
            },
            "atomic-batch-rollback",
        )

    assert captured.value.code == "TRANSACTION_ASSERTION_FAILED"
    assert captured.value.details["transaction_rolled_back"] is True
    async with session_factory() as session:
        records = {
            row.record_key: row.value for row in await session.scalars(select(TransactionalRecord))
        }
        executions = list(
            await session.scalars(
                select(TransactionalExecution).where(
                    TransactionalExecution.idempotency_key == "atomic-batch-rollback"
                )
            )
        )
    assert records == {"stable": "before"}
    assert executions == []
    await engine.dispose()
