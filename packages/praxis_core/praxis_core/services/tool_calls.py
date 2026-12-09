import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit import AuditService
from praxis_core.config import get_settings
from praxis_core.domain import (
    ApprovalStatus,
    ExecutionStatus,
    PolicyEffect,
    RecoveryType,
    RiskLevel,
    ToolCallStatus,
    ToolStatus,
    ToolVersionStatus,
    TraceRelation,
)
from praxis_core.errors import (
    ConfigurationError,
    ConflictError,
    DomainValidationError,
    NotFoundError,
)
from praxis_core.execution import ToolExecutionError, ToolExecutorProtocol
from praxis_core.execution.state_machine import ensure_transition
from praxis_core.models import (
    Approval,
    AuditEvent,
    ExecutionAttempt,
    Tool,
    ToolCall,
    ToolVersion,
    TraceEdge,
)
from praxis_core.policy.engine import Decision
from praxis_core.registry.validation import validate_arguments
from praxis_core.schemas.execution import ToolCallCreate
from praxis_core.security import PayloadCipher
from praxis_core.services.identity import IdentityService
from praxis_core.services.policy import PolicyService
from praxis_core.services.recovery import RecoveryService
from praxis_core.services.resource_protection import LimitDecision, ResourceProtectionService

logger = logging.getLogger(__name__)


class ToolCallService:
    def __init__(
        self,
        session: AsyncSession,
        executor: ToolExecutorProtocol,
        cipher: PayloadCipher | None = None,
    ) -> None:
        self.session = session
        self.executor = executor
        self.audit = AuditService(session)
        self.cipher = cipher

    async def submit(self, data: ToolCallCreate, idempotency_key: str) -> ToolCall:
        tool, version = await self._require_tool_version(
            data.workspace_id, data.tool_id, data.tool_version
        )
        await IdentityService(self.session).require_principal(data.workspace_id, data.principal_id)
        arguments_hash = self._hash_arguments(data.arguments)
        request_hash = self._hash_request(data, version.id)
        existing = await self._find_idempotent(
            data.workspace_id, data.principal_id, idempotency_key
        )
        if existing is not None:
            if existing.request_hash != request_hash:
                raise ConflictError(
                    "Idempotency key was already used for a different request",
                    details={"call_id": str(existing.id)},
                )
            return existing

        trace_id, parent = await self._resolve_trace(
            data.workspace_id, data.trace_id, data.parent_call_id
        )
        call = ToolCall(
            workspace_id=data.workspace_id,
            trace_id=trace_id,
            parent_call_id=None if parent is None else parent.id,
            principal_id=data.principal_id,
            tool_id=tool.id,
            tool_version_id=version.id,
            idempotency_key=idempotency_key,
            arguments=self._redact_arguments(data.arguments, version.sensitive_fields),
            arguments_hash=arguments_hash,
            request_hash=request_hash,
            status=ToolCallStatus.RECEIVED,
            environment=data.environment,
        )
        self.session.add(call)
        try:
            await self.session.flush()
            await self.audit.append(
                workspace_id=call.workspace_id,
                aggregate_id=call.id,
                event_type="CALL_RECEIVED",
                actor_principal_id=call.principal_id,
                payload={
                    "tool_id": str(tool.id),
                    "tool_version": version.version,
                    "arguments_hash": arguments_hash,
                    "trace_id": str(trace_id),
                },
            )
            if parent is not None:
                self.session.add(
                    TraceEdge(
                        workspace_id=call.workspace_id,
                        trace_id=trace_id,
                        from_call_id=parent.id,
                        to_call_id=call.id,
                        relation=TraceRelation.PARENT_CHILD,
                    )
                )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            concurrent = await self._find_idempotent(
                data.workspace_id, data.principal_id, idempotency_key
            )
            if concurrent is not None:
                if concurrent.request_hash != request_hash:
                    raise ConflictError(
                        "Idempotency key was already used for a different request",
                        details={"call_id": str(concurrent.id)},
                    ) from exc
                return concurrent
            raise ConflictError("Tool call could not be accepted") from exc

        await self.transition(call, ToolCallStatus.VALIDATING, "CALL_VALIDATING")
        try:
            validate_arguments(version.input_schema, data.arguments)
        except DomainValidationError as exc:
            call.policy_reason_code = "SCHEMA_VALIDATION_FAILED"
            # A schema error may quote the submitted value. Keep only its location in
            # durable records so sensitive arguments are not copied into the audit log.
            path = exc.details.get("path", [])
            call.error = {
                "code": exc.code,
                "message": exc.message,
                "details": {"path": path},
            }
            await self.transition(
                call,
                ToolCallStatus.DENIED,
                "CALL_SCHEMA_DENIED",
                {"reason_code": call.policy_reason_code, "path": path},
            )
            return call
        limit = await self.evaluate_resources(call)
        if not limit.allowed:
            call.policy_reason_code = limit.reason_code
            call.error = {
                "code": limit.reason_code,
                "message": "Tool call was blocked by resource protection",
                "details": limit.details,
            }
            await self.transition(
                call,
                ToolCallStatus.DENIED,
                "CALL_RESOURCE_DENIED",
                {"reason_code": limit.reason_code, **limit.details},
            )
            return call
        decision = await self.evaluate_policy(data, version)
        call.policy_outcome = decision.outcome
        call.policy_reason_code = decision.reason_code

        if decision.outcome is PolicyEffect.DENY:
            call.error = {"code": decision.reason_code, "message": "Tool call was denied"}
            await self.transition(
                call,
                ToolCallStatus.DENIED,
                "CALL_DENIED",
                {
                    "policy_version_ids": [
                        str(value) for value in decision.matched_policy_version_ids
                    ]
                },
            )
            return call
        if decision.outcome is PolicyEffect.REQUIRE_APPROVAL:
            settings = get_settings()
            try:
                cipher = self.cipher or PayloadCipher()
            except ConfigurationError as exc:
                call.error = {"code": exc.code, "message": exc.message}
                await self.transition(
                    call,
                    ToolCallStatus.DENIED,
                    "APPROVAL_CONFIGURATION_ERROR",
                )
                raise
            call.encrypted_arguments = cipher.encrypt(data.arguments)
            call.encryption_key_id = cipher.active_key_id
            approval = Approval(
                workspace_id=call.workspace_id,
                call_id=call.id,
                status=ApprovalStatus.PENDING,
                requested_by_principal_id=call.principal_id,
                request_reason=decision.reason_code,
                expires_at=datetime.now(UTC) + timedelta(seconds=settings.approval_ttl_seconds),
            )
            self.session.add(approval)
            await self.session.flush()
            await self.transition(
                call,
                ToolCallStatus.PENDING_APPROVAL,
                "CALL_PENDING_APPROVAL",
                {
                    "approval_id": str(approval.id),
                    "policy_version_ids": [
                        str(value) for value in decision.matched_policy_version_ids
                    ],
                },
            )
            return call

        return await self.execute_call(call, version, data.arguments)

    async def cancel(
        self,
        call: ToolCall,
        cancelled_by_principal_id: UUID | None,
        reason: str,
    ) -> ToolCall:
        cancellable = {ToolCallStatus.RECEIVED, ToolCallStatus.PENDING_APPROVAL}
        if call.status not in cancellable:
            raise ConflictError(
                f"Tool call in {call.status.value} status cannot be cancelled",
                details={"call_id": str(call.id), "status": call.status.value},
            )
        previous_status = call.status
        ensure_transition(previous_status, ToolCallStatus.CANCELLED)

        if previous_status is ToolCallStatus.PENDING_APPROVAL:
            approval_id = await self.session.scalar(
                update(Approval)
                .where(
                    Approval.call_id == call.id,
                    Approval.status == ApprovalStatus.PENDING,
                )
                .values(
                    status=ApprovalStatus.REJECTED,
                    decided_by_principal_id=cancelled_by_principal_id,
                    decision_comment=f"Call cancelled: {reason}",
                    decided_at=datetime.now(UTC),
                )
                .returning(Approval.id)
            )
            if approval_id is None:
                await self.session.rollback()
                raise ConflictError("The approval is no longer pending")

        claimed_call_id = await self.session.scalar(
            update(ToolCall)
            .where(ToolCall.id == call.id, ToolCall.status == previous_status)
            .values(
                status=ToolCallStatus.CANCELLED,
                error={"code": "CALL_CANCELLED", "message": reason},
                encrypted_arguments=None,
                encryption_key_id=None,
            )
            .returning(ToolCall.id)
        )
        if claimed_call_id is None:
            await self.session.rollback()
            raise ConflictError("Tool call is no longer cancellable")

        await self.audit.append(
            workspace_id=call.workspace_id,
            aggregate_id=call.id,
            event_type="CALL_CANCELLED",
            actor_principal_id=cancelled_by_principal_id,
            payload={
                "from_status": previous_status.value,
                "to_status": ToolCallStatus.CANCELLED.value,
                "reason": reason,
            },
        )
        await self.session.commit()
        await self.session.refresh(call)
        return call

    async def execute_call(
        self, call: ToolCall, version: ToolVersion, arguments: dict[str, Any]
    ) -> ToolCall:
        validate_arguments(version.input_schema, arguments)
        await self.transition(call, ToolCallStatus.EXECUTING, "CALL_EXECUTING")
        settings = get_settings()
        retry_safe = (
            version.risk_level is RiskLevel.R0 and version.recovery_type is RecoveryType.NONE
        )
        max_attempts = settings.retry_max_attempts if retry_safe else 1
        for attempt_number in range(1, max_attempts + 1):
            attempt = ExecutionAttempt(
                call_id=call.id,
                attempt=attempt_number,
                adapter_type=version.adapter_type,
                status=ExecutionStatus.STARTED,
                started_at=datetime.now(UTC),
                request_meta={"arguments_hash": call.arguments_hash},
            )
            self.session.add(attempt)
            await self.session.flush()
            await self.audit.append(
                workspace_id=call.workspace_id,
                aggregate_id=call.id,
                event_type="EXECUTION_STARTED",
                actor_principal_id=call.principal_id,
                payload={
                    "attempt": attempt_number,
                    "adapter_type": version.adapter_type.value,
                },
            )
            await self.session.commit()

            started = perf_counter()
            try:
                execution = await self.executor.invoke(version, arguments, call.idempotency_key)
            except ToolExecutionError as exc:
                can_retry = (
                    exc.retryable and not exc.outcome_unknown and attempt_number < max_attempts
                )
                if can_retry:
                    await self._record_retry(
                        call, attempt, exc, started, attempt_number, settings.retry_base_delay_ms
                    )
                    continue
                await self._record_execution_error(
                    call, version, attempt, exc, started, attempt_number
                )
                return call
            except Exception:  # pragma: no cover - defensive adapter boundary
                logger.exception("Unexpected tool adapter failure", extra={"call_id": str(call.id)})
                error = ToolExecutionError("EXECUTION_INTERNAL_ERROR", "Tool execution failed")
                await self._record_execution_error(
                    call, version, attempt, error, started, attempt_number
                )
                return call

            completed_at = datetime.now(UTC)
            attempt.status = ExecutionStatus.SUCCEEDED
            attempt.completed_at = completed_at
            attempt.duration_ms = round((perf_counter() - started) * 1000)
            attempt.response_meta = execution.response_meta
            attempt.result = execution.result
            call.result = execution.result
            call.encrypted_arguments = None
            call.encryption_key_id = None
            await self.transition(
                call,
                ToolCallStatus.SUCCEEDED,
                "EXECUTION_SUCCEEDED",
                {"attempt": attempt_number, "response_meta": execution.response_meta},
            )
            return call
        raise AssertionError("Execution attempt loop did not return")

    async def _record_retry(
        self,
        call: ToolCall,
        attempt: ExecutionAttempt,
        exc: ToolExecutionError,
        started: float,
        attempt_number: int,
        base_delay_ms: int,
    ) -> None:
        error = self._execution_error_payload(exc)
        attempt.status = ExecutionStatus.FAILED
        attempt.completed_at = datetime.now(UTC)
        attempt.duration_ms = round((perf_counter() - started) * 1000)
        attempt.error = error
        delay_ms = base_delay_ms * (2 ** (attempt_number - 1))
        await self.audit.append(
            workspace_id=call.workspace_id,
            aggregate_id=call.id,
            event_type="EXECUTION_RETRY_SCHEDULED",
            actor_principal_id=call.principal_id,
            payload={
                "attempt": attempt_number,
                "next_attempt": attempt_number + 1,
                "delay_ms": delay_ms,
                "error_code": exc.code,
            },
        )
        await self.session.commit()
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)

    async def get_call(self, workspace_id: UUID, call_id: UUID) -> ToolCall:
        call = await self.session.scalar(
            select(ToolCall).where(ToolCall.id == call_id, ToolCall.workspace_id == workspace_id)
        )
        if call is None:
            raise NotFoundError("Tool call was not found in this workspace")
        return call

    async def get_version_for_call(self, call: ToolCall) -> ToolVersion:
        version = await self.session.scalar(
            select(ToolVersion)
            .join(Tool, Tool.id == ToolVersion.tool_id)
            .where(
                ToolVersion.id == call.tool_version_id,
                ToolVersion.status == ToolVersionStatus.PUBLISHED,
                Tool.id == call.tool_id,
                Tool.workspace_id == call.workspace_id,
                Tool.status == ToolStatus.ACTIVE,
            )
        )
        if version is None:
            raise NotFoundError("Published tool version is no longer active")
        return version

    async def get_attempts(self, call_id: UUID) -> list[ExecutionAttempt]:
        attempts = await self.session.scalars(
            select(ExecutionAttempt)
            .where(ExecutionAttempt.call_id == call_id)
            .order_by(ExecutionAttempt.attempt)
        )
        return list(attempts)

    async def get_trace(
        self, workspace_id: UUID, trace_id: UUID
    ) -> tuple[list[ToolCall], list[TraceEdge]]:
        calls = list(
            await self.session.scalars(
                select(ToolCall)
                .where(
                    ToolCall.workspace_id == workspace_id,
                    ToolCall.trace_id == trace_id,
                )
                .order_by(ToolCall.created_at, ToolCall.id)
            )
        )
        if not calls:
            raise NotFoundError("Trace was not found in this workspace")
        edges = list(
            await self.session.scalars(
                select(TraceEdge).where(
                    TraceEdge.workspace_id == workspace_id,
                    TraceEdge.trace_id == trace_id,
                )
            )
        )
        return calls, edges

    async def get_audit_trail(
        self, workspace_id: UUID, call_id: UUID
    ) -> tuple[list[AuditEvent], bool]:
        await self.get_call(workspace_id, call_id)
        events = list(
            await self.session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.workspace_id == workspace_id,
                    AuditEvent.aggregate_id == call_id,
                )
                .order_by(AuditEvent.sequence)
            )
        )
        previous_hash: str | None = None
        chain_valid = True
        for event in events:
            expected = self.audit.calculate_hash(
                aggregate_id=event.aggregate_id,
                sequence=event.sequence,
                event_type=event.event_type,
                payload=event.payload,
                occurred_at=event.occurred_at,
                previous_hash=previous_hash,
            )
            if event.previous_hash != previous_hash or event.event_hash != expected:
                chain_valid = False
                break
            previous_hash = event.event_hash
        return events, chain_valid

    async def _record_execution_error(
        self,
        call: ToolCall,
        version: ToolVersion,
        attempt: ExecutionAttempt,
        exc: ToolExecutionError,
        started: float,
        attempt_number: int,
    ) -> None:
        completed_at = datetime.now(UTC)
        error = self._execution_error_payload(exc)
        target = ToolCallStatus.UNKNOWN if exc.outcome_unknown else ToolCallStatus.FAILED
        attempt.status = ExecutionStatus.UNKNOWN if exc.outcome_unknown else ExecutionStatus.FAILED
        attempt.completed_at = completed_at
        attempt.duration_ms = round((perf_counter() - started) * 1000)
        attempt.error = error
        call.error = error
        call.encrypted_arguments = None
        call.encryption_key_id = None
        await self.transition(
            call, target, "EXECUTION_FAILED", {"attempt": attempt_number, **error}
        )
        await self.plan_recovery(call, version, exc)

    async def evaluate_resources(self, call: ToolCall) -> LimitDecision:
        return await ResourceProtectionService(self.session).evaluate(call)

    async def evaluate_policy(self, data: ToolCallCreate, version: ToolVersion) -> Decision:
        return await PolicyService(self.session).evaluate(
            workspace_id=data.workspace_id,
            principal_id=data.principal_id,
            tool_id=data.tool_id,
            tool_version=version.version,
            environment=data.environment,
        )

    async def plan_recovery(
        self, call: ToolCall, version: ToolVersion, exc: ToolExecutionError
    ) -> None:
        await RecoveryService(self.session, self.executor, self.cipher).plan_for_failure(
            call, version, exc
        )

    @staticmethod
    def _execution_error_payload(exc: ToolExecutionError) -> dict[str, Any]:
        return {
            "code": exc.code,
            "message": exc.message,
            "details": exc.details,
            "retryable": exc.retryable,
            "outcome_unknown": exc.outcome_unknown,
        }

    async def transition(
        self,
        call: ToolCall,
        target: ToolCallStatus,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        previous = call.status
        ensure_transition(previous, target)
        call.status = target
        await self.audit.append(
            workspace_id=call.workspace_id,
            aggregate_id=call.id,
            event_type=event_type,
            actor_principal_id=call.principal_id,
            payload={
                "from_status": previous.value,
                "to_status": target.value,
                **(payload or {}),
            },
        )
        await self.session.commit()
        await self.session.refresh(call)

    async def _require_tool_version(
        self, workspace_id: UUID, tool_id: UUID, version_number: int | None
    ) -> tuple[Tool, ToolVersion]:
        tool = await self.session.scalar(
            select(Tool).where(
                Tool.id == tool_id,
                Tool.workspace_id == workspace_id,
                Tool.status == ToolStatus.ACTIVE,
            )
        )
        if tool is None:
            raise NotFoundError("Active tool was not found in this workspace")
        query = select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.status == ToolVersionStatus.PUBLISHED,
        )
        if version_number is not None:
            query = query.where(ToolVersion.version == version_number)
        else:
            query = query.order_by(ToolVersion.version.desc()).limit(1)
        version = await self.session.scalar(query)
        if version is None:
            raise NotFoundError("Published tool version was not found")
        return tool, version

    async def _resolve_trace(
        self, workspace_id: UUID, requested_trace_id: UUID | None, parent_call_id: UUID | None
    ) -> tuple[UUID, ToolCall | None]:
        if parent_call_id is None:
            return requested_trace_id or uuid4(), None
        parent = await self.get_call(workspace_id, parent_call_id)
        if requested_trace_id is not None and requested_trace_id != parent.trace_id:
            raise DomainValidationError("Child trace_id must match the parent call trace_id")
        return parent.trace_id, parent

    async def _find_idempotent(
        self, workspace_id: UUID, principal_id: UUID, key: str
    ) -> ToolCall | None:
        call: ToolCall | None = await self.session.scalar(
            select(ToolCall).where(
                ToolCall.workspace_id == workspace_id,
                ToolCall.principal_id == principal_id,
                ToolCall.idempotency_key == key,
            )
        )
        return call

    @staticmethod
    def _hash_arguments(arguments: dict[str, Any]) -> str:
        canonical = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _hash_request(data: ToolCallCreate, tool_version_id: UUID) -> str:
        canonical = json.dumps(
            {
                "workspace_id": str(data.workspace_id),
                "principal_id": str(data.principal_id),
                "tool_id": str(data.tool_id),
                "tool_version_id": str(tool_version_id),
                "parent_call_id": None if data.parent_call_id is None else str(data.parent_call_id),
                "environment": data.environment,
                "arguments": data.arguments,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _redact_arguments(arguments: dict[str, Any], sensitive_fields: list[str]) -> dict[str, Any]:
        return {
            key: "***REDACTED***" if key in sensitive_fields else value
            for key, value in arguments.items()
        }
