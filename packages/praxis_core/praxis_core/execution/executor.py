from typing import Any, Protocol

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from praxis_core.domain import AdapterType
from praxis_core.models import ToolVersion


class ExecutionResult(BaseModel):
    result: dict[str, Any]
    response_meta: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
        outcome_unknown: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.retryable = retryable
        self.outcome_unknown = outcome_unknown


class ToolExecutorProtocol(Protocol):
    async def invoke(
        self,
        version: ToolVersion,
        arguments: dict[str, Any],
        idempotency_key: str,
    ) -> ExecutionResult: ...


class ToolExecutor:
    def __init__(
        self,
        transaction_session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self.transaction_session_factory = transaction_session_factory

    async def invoke(
        self,
        version: ToolVersion,
        arguments: dict[str, Any],
        idempotency_key: str,
    ) -> ExecutionResult:
        if version.adapter_type is AdapterType.HTTP:
            from praxis_core.execution.http_adapter import HttpToolAdapter

            return await HttpToolAdapter().invoke(
                version.adapter_config, arguments, idempotency_key
            )
        if version.adapter_type is AdapterType.FUNCTION:
            from praxis_core.execution.function_adapter import FunctionToolAdapter

            return await FunctionToolAdapter().invoke(
                version.adapter_config, arguments, idempotency_key
            )
        if version.adapter_type is AdapterType.MCP:
            from praxis_core.execution.mcp_adapter import McpToolAdapter

            return await McpToolAdapter().invoke(version.adapter_config, arguments, idempotency_key)
        if version.adapter_type is AdapterType.DATABASE:
            from praxis_core.execution.database_adapter import TransactionalDatabaseAdapter

            return await TransactionalDatabaseAdapter(self.transaction_session_factory).invoke(
                version,
                arguments,
                idempotency_key,
            )
        raise ToolExecutionError(
            "ADAPTER_NOT_IMPLEMENTED",
            f"Adapter {version.adapter_type.value} is not implemented",
        )
