import hashlib
import json
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction, async_sessionmaker

from praxis_core.db import get_session_factory
from praxis_core.execution.executor import ExecutionResult, ToolExecutionError
from praxis_core.models import ToolVersion, TransactionalExecution, TransactionalRecord

ATOMIC_BATCH_OPERATION = "praxis.atomic_batch"
ATOMIC_BATCH_ARGUMENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "operations": {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "items": {
                "oneOf": [
                    {
                        "type": "object",
                        "properties": {
                            "op": {"const": operation},
                            "key": {"type": "string", "minLength": 1, "maxLength": 160},
                            **({field: {}} if field else {}),
                        },
                        "required": ["op", "key"] + ([field] if field else []),
                        "additionalProperties": False,
                    }
                    for operation, field in [
                        ("set", "value"),
                        ("delete", ""),
                        ("assert", "expected"),
                    ]
                ]
            },
        }
    },
    "required": ["operations"],
    "additionalProperties": False,
}


class TransactionalDatabaseAdapter:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self.session_factory = session_factory or get_session_factory()

    async def invoke(
        self,
        version: ToolVersion,
        arguments: dict[str, Any],
        idempotency_key: str,
    ) -> ExecutionResult:
        if version.adapter_config != {"operation": ATOMIC_BATCH_OPERATION}:
            raise ToolExecutionError(
                "DATABASE_OPERATION_UNSUPPORTED",
                "The transactional database operation is not supported",
            )
        invalid = next(
            Draft202012Validator(ATOMIC_BATCH_ARGUMENTS_SCHEMA).iter_errors(arguments), None
        )
        if invalid is not None:
            raise ToolExecutionError(
                "TRANSACTION_ARGUMENTS_INVALID",
                "Atomic operations must use the declared op, key, value and expected fields",
                details={"path": list(invalid.path), "validator": invalid.validator},
            )
        operations = arguments.get("operations")
        if not isinstance(operations, list) or not 1 <= len(operations) <= 100:
            raise ToolExecutionError(
                "TRANSACTION_ARGUMENTS_INVALID",
                "operations must contain between 1 and 100 items",
            )

        arguments_hash = self._hash_arguments(arguments)
        async with self.session_factory() as session:
            transaction = await session.begin()
            try:
                existing = await self._find_execution(session, version.tool_id, idempotency_key)
                if existing is not None:
                    if existing.arguments_hash != arguments_hash:
                        raise ToolExecutionError(
                            "TRANSACTION_IDEMPOTENCY_CONFLICT",
                            "The idempotency key was used with different arguments",
                        )
                    await transaction.commit()
                    return ExecutionResult(
                        result=existing.result,
                        response_meta={"transaction": "replayed"},
                    )
                result = await self._apply_operations(
                    session,
                    version.tool_id,
                    operations,
                )
                session.add(
                    TransactionalExecution(
                        tool_id=version.tool_id,
                        idempotency_key=idempotency_key,
                        arguments_hash=arguments_hash,
                        result=result,
                    )
                )
                await session.flush()
            except ToolExecutionError as exc:
                if await self._rollback(transaction):
                    exc.details["transaction_rolled_back"] = True
                    raise
                raise ToolExecutionError(
                    "TRANSACTION_ROLLBACK_UNKNOWN",
                    "The database transaction rollback could not be confirmed",
                    outcome_unknown=True,
                ) from exc
            except SQLAlchemyError as exc:
                if await self._rollback(transaction):
                    raise ToolExecutionError(
                        "TRANSACTION_EXECUTION_FAILED",
                        "The database transaction failed and was rolled back",
                        details={"transaction_rolled_back": True},
                    ) from exc
                raise ToolExecutionError(
                    "TRANSACTION_ROLLBACK_UNKNOWN",
                    "The database transaction rollback could not be confirmed",
                    outcome_unknown=True,
                ) from exc

            try:
                await transaction.commit()
            except SQLAlchemyError as exc:
                raise ToolExecutionError(
                    "TRANSACTION_COMMIT_UNKNOWN",
                    "The database transaction commit outcome is unknown",
                    outcome_unknown=True,
                ) from exc
            return ExecutionResult(
                result=result,
                response_meta={"transaction": "committed"},
            )

    async def _apply_operations(
        self,
        session: AsyncSession,
        tool_id: UUID,
        operations: list[Any],
    ) -> dict[str, Any]:
        touched: set[str] = set()
        for index, raw_operation in enumerate(operations):
            if not isinstance(raw_operation, dict):
                raise self._invalid_operation(index, "operation must be an object")
            operation = raw_operation.get("op")
            key = raw_operation.get("key")
            if not isinstance(key, str) or not 1 <= len(key) <= 160:
                raise self._invalid_operation(index, "key must be a non-empty string")
            touched.add(key)
            record = await session.scalar(
                select(TransactionalRecord)
                .where(
                    TransactionalRecord.tool_id == tool_id,
                    TransactionalRecord.record_key == key,
                )
                .with_for_update()
            )
            if operation == "set":
                if "value" not in raw_operation:
                    raise self._invalid_operation(index, "set requires value")
                if record is None:
                    session.add(
                        TransactionalRecord(
                            tool_id=tool_id,
                            record_key=key,
                            value=raw_operation["value"],
                        )
                    )
                else:
                    record.value = raw_operation["value"]
                await session.flush()
            elif operation == "delete":
                if record is not None:
                    await session.delete(record)
                    await session.flush()
            elif operation == "assert":
                actual = None if record is None else record.value
                if actual != raw_operation.get("expected"):
                    raise ToolExecutionError(
                        "TRANSACTION_ASSERTION_FAILED",
                        "A transactional assertion failed",
                        details={
                            "operation_index": index,
                            "key": key,
                            "expected": raw_operation.get("expected"),
                            "actual": actual,
                        },
                    )
            else:
                raise self._invalid_operation(index, "op must be set, delete, or assert")

        values: dict[str, Any] = {}
        for key in sorted(touched):
            record = await session.scalar(
                select(TransactionalRecord).where(
                    TransactionalRecord.tool_id == tool_id,
                    TransactionalRecord.record_key == key,
                )
            )
            values[key] = None if record is None else record.value
        return {"committed": True, "values": values}

    @staticmethod
    async def _find_execution(
        session: AsyncSession,
        tool_id: UUID,
        idempotency_key: str,
    ) -> TransactionalExecution | None:
        execution: TransactionalExecution | None = await session.scalar(
            select(TransactionalExecution).where(
                TransactionalExecution.tool_id == tool_id,
                TransactionalExecution.idempotency_key == idempotency_key,
            )
        )
        return execution

    @staticmethod
    async def _rollback(transaction: AsyncSessionTransaction) -> bool:
        try:
            await transaction.rollback()
        except SQLAlchemyError:
            return False
        return True

    @staticmethod
    def _invalid_operation(index: int, message: str) -> ToolExecutionError:
        return ToolExecutionError(
            "TRANSACTION_ARGUMENTS_INVALID",
            message,
            details={"operation_index": index},
        )

    @staticmethod
    def _hash_arguments(arguments: dict[str, Any]) -> str:
        canonical = json.dumps(
            arguments,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
