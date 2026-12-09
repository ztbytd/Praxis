from copy import deepcopy
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit import AuditService
from praxis_core.domain import (
    RecoveryActionType,
    RecoveryStatus,
    RecoveryType,
    ToolCallStatus,
)
from praxis_core.errors import ConfigurationError, ConflictError, NotFoundError, PraxisError
from praxis_core.execution import ToolExecutionError, ToolExecutorProtocol
from praxis_core.json_pointer import JsonPointerError, resolve_json_pointer
from praxis_core.models import RecoveryAction, ToolCall, ToolVersion
from praxis_core.schemas.execution import ToolCallCreate
from praxis_core.security import PayloadCipher


class CompensationMappingError(ValueError):
    """Raised when a declared compensation result mapping cannot be resolved."""


class RecoveryService:
    def __init__(
        self,
        session: AsyncSession,
        executor: ToolExecutorProtocol,
        cipher: PayloadCipher | None = None,
    ) -> None:
        self.session = session
        self.executor = executor
        self.cipher = cipher
        self.audit = AuditService(session)

    async def plan_for_failure(
        self,
        failed_call: ToolCall,
        failed_version: ToolVersion,
        error: ToolExecutionError,
    ) -> list[RecoveryAction]:
        existing = list(
            await self.session.scalars(
                select(RecoveryAction).where(RecoveryAction.trigger_call_id == failed_call.id)
            )
        )
        if existing:
            return existing

        actions: list[RecoveryAction] = []
        if failed_call.environment == "recovery":
            actions.append(self._manual_action(failed_call, "RECOVERY_CALL_FAILED", error.message))
        elif error.outcome_unknown or failed_version.recovery_type is RecoveryType.IRREVERSIBLE:
            reason = "OUTCOME_UNKNOWN" if error.outcome_unknown else "IRREVERSIBLE_EXECUTION_FAILED"
            actions.append(self._manual_action(failed_call, reason, error.message))
        elif failed_version.recovery_type is RecoveryType.TRANSACTIONAL:
            if error.details.get("transaction_rolled_back") is True:
                actions.append(self._rollback_action(failed_call))
            else:
                actions.append(
                    self._manual_action(
                        failed_call,
                        "TRANSACTION_ROLLBACK_UNCONFIRMED",
                        "The database transaction rollback could not be confirmed",
                    )
                )

        if failed_call.environment != "recovery" and not error.outcome_unknown:
            trace_steps = list(
                (
                    await self.session.execute(
                        select(ToolCall, ToolVersion)
                        .join(ToolVersion, ToolVersion.id == ToolCall.tool_version_id)
                        .where(
                            ToolCall.workspace_id == failed_call.workspace_id,
                            ToolCall.trace_id == failed_call.trace_id,
                        )
                    )
                ).all()
            )
            by_call_id = {call.id: (call, version) for call, version in trace_steps}
            ancestor_id = failed_call.parent_call_id
            sequence = 1
            visited: set[UUID] = set()
            while ancestor_id is not None and ancestor_id not in visited:
                visited.add(ancestor_id)
                step = by_call_id.get(ancestor_id)
                if step is None:
                    break
                source_call, source_version = step
                if (
                    source_call.status is ToolCallStatus.SUCCEEDED
                    and source_version.recovery_type is RecoveryType.COMPENSATABLE
                ):
                    actions.append(
                        self._compensation_action(
                            failed_call, source_call, source_version, sequence
                        )
                    )
                    sequence += 1
                ancestor_id = source_call.parent_call_id

        if not actions:
            return []
        self.session.add_all(actions)
        await self.session.flush()
        await self.audit.append(
            workspace_id=failed_call.workspace_id,
            aggregate_id=failed_call.id,
            event_type="RECOVERY_PLANNED",
            actor_principal_id=failed_call.principal_id,
            payload={
                "action_ids": [str(action.id) for action in actions],
                "action_types": [action.action_type.value for action in actions],
            },
        )
        await self.session.commit()
        return actions

    async def list_actions(
        self,
        workspace_id: UUID,
        status: RecoveryStatus | None = None,
        trigger_call_id: UUID | None = None,
    ) -> list[RecoveryAction]:
        query = select(RecoveryAction).where(RecoveryAction.workspace_id == workspace_id)
        if status is not None:
            query = query.where(RecoveryAction.status == status)
        if trigger_call_id is not None:
            query = query.where(RecoveryAction.trigger_call_id == trigger_call_id)
        actions = await self.session.scalars(
            query.order_by(RecoveryAction.created_at.desc(), RecoveryAction.sequence)
        )
        return list(actions)

    async def get_action(self, workspace_id: UUID, action_id: UUID) -> RecoveryAction:
        action = await self.session.scalar(
            select(RecoveryAction).where(
                RecoveryAction.id == action_id,
                RecoveryAction.workspace_id == workspace_id,
            )
        )
        if action is None:
            raise NotFoundError("Recovery action was not found in this workspace")
        return action

    async def process_pending(self, limit: int = 50) -> int:
        action_ids = list(
            await self.session.scalars(
                select(RecoveryAction.id)
                .where(RecoveryAction.status == RecoveryStatus.PENDING)
                .order_by(RecoveryAction.created_at, RecoveryAction.sequence)
                .limit(limit)
            )
        )
        processed = 0
        for action_id in action_ids:
            if await self._process_one(action_id):
                processed += 1
        return processed

    async def _process_one(self, action_id: UUID) -> bool:
        action = await self.session.get(RecoveryAction, action_id)
        if action is None:
            await self.session.rollback()
            return False
        # Serialize claims within one persisted chain; release before external I/O.
        await self.session.scalar(
            select(ToolCall.id).where(ToolCall.id == action.trigger_call_id).with_for_update()
        )
        await self.session.refresh(action)
        if action.status is not RecoveryStatus.PENDING:
            await self.session.rollback()
            return False
        predecessors = list(
            await self.session.scalars(
                select(RecoveryAction.status).where(
                    RecoveryAction.trigger_call_id == action.trigger_call_id,
                    RecoveryAction.sequence > 0,
                    RecoveryAction.sequence < action.sequence,
                )
            )
        )
        if any(
            status in {RecoveryStatus.PENDING, RecoveryStatus.RUNNING} for status in predecessors
        ):
            await self.session.rollback()
            return False
        if any(status is not RecoveryStatus.SUCCEEDED for status in predecessors):
            action.status = RecoveryStatus.MANUAL_REVIEW
            action.error = {
                "code": "COMPENSATION_PREDECESSOR_UNRESOLVED",
                "message": "An earlier compensation did not succeed; dependent work is paused",
            }
            action.completed_at = datetime.now(UTC)
            action.encrypted_arguments = None
            action.encryption_key_id = None
            await self.audit.append(
                workspace_id=action.workspace_id,
                aggregate_id=action.trigger_call_id,
                event_type="RECOVERY_MANUAL_REVIEW",
                actor_principal_id=None,
                payload={"recovery_action_id": str(action.id), "reason": action.error["code"]},
            )
            await self.session.commit()
            return True
        claimed = await self.session.scalar(
            update(RecoveryAction)
            .where(
                RecoveryAction.id == action_id,
                RecoveryAction.status == RecoveryStatus.PENDING,
            )
            .values(status=RecoveryStatus.RUNNING, started_at=datetime.now(UTC))
            .returning(RecoveryAction.id)
        )
        if claimed is None:
            await self.session.rollback()
            return False
        await self.session.commit()
        action = await self.session.get(RecoveryAction, action_id)
        assert action is not None
        try:
            arguments = self._decrypt_arguments(action)
            trigger = await self.session.get(ToolCall, action.trigger_call_id)
            source = await self.session.get(ToolCall, action.source_call_id)
            if trigger is None or source is None or action.compensation_tool_id is None:
                raise ConflictError("Recovery action references unavailable execution facts")
            from praxis_core.services.tool_calls import ToolCallService

            compensation = await ToolCallService(self.session, self.executor, self.cipher).submit(
                ToolCallCreate(
                    workspace_id=action.workspace_id,
                    principal_id=source.principal_id,
                    tool_id=action.compensation_tool_id,
                    tool_version=action.compensation_tool_version,
                    arguments=arguments,
                    trace_id=trigger.trace_id,
                    parent_call_id=trigger.id,
                    environment="recovery",
                ),
                f"recovery-{action.id}",
            )
            action.compensation_call_id = compensation.id
            if compensation.status is ToolCallStatus.SUCCEEDED:
                action.status = RecoveryStatus.SUCCEEDED
                action.result = {"compensation_call_id": str(compensation.id)}
                event_type = "RECOVERY_SUCCEEDED"
            elif compensation.status in {
                ToolCallStatus.PENDING_APPROVAL,
                ToolCallStatus.UNKNOWN,
                ToolCallStatus.RECEIVED,
                ToolCallStatus.VALIDATING,
                ToolCallStatus.EXECUTING,
            }:
                action.status = RecoveryStatus.MANUAL_REVIEW
                action.error = {
                    "code": (
                        "COMPENSATION_REQUIRES_APPROVAL"
                        if compensation.status is ToolCallStatus.PENDING_APPROVAL
                        else "COMPENSATION_OUTCOME_UNCONFIRMED"
                    ),
                    "message": "Compensation requires approval or outcome reconciliation",
                }
                event_type = "RECOVERY_MANUAL_REVIEW"
            else:
                action.status = RecoveryStatus.FAILED
                action.error = compensation.error or {
                    "code": "COMPENSATION_FAILED",
                    "message": "Compensation call did not succeed",
                }
                event_type = "RECOVERY_FAILED"
        except PraxisError as exc:
            action.status = RecoveryStatus.FAILED
            action.error = {"code": exc.code, "message": exc.message, "details": exc.details}
            event_type = "RECOVERY_FAILED"
        except Exception:
            action.status = RecoveryStatus.FAILED
            action.error = {
                "code": "RECOVERY_INTERNAL_ERROR",
                "message": "Recovery processing failed",
            }
            event_type = "RECOVERY_FAILED"
        action.encrypted_arguments = None
        action.encryption_key_id = None
        action.completed_at = datetime.now(UTC)
        await self.audit.append(
            workspace_id=action.workspace_id,
            aggregate_id=action.trigger_call_id,
            event_type=event_type,
            actor_principal_id=None,
            payload={"recovery_action_id": str(action.id)},
        )
        await self.session.commit()
        return True

    async def reconcile_interrupted(
        self,
        workspace_id: UUID,
        action_id: UUID,
        *,
        worker_stopped: bool = False,
    ) -> RecoveryAction:
        """Operator reconciliation after the owning Worker has definitely stopped.

        A timeout alone is not evidence that an external effect did not occur.
        Never resubmit the tool here: close a durable success or request manual review.
        """
        if not worker_stopped:
            raise ConflictError("Stop the interrupted Worker before reconciliation")
        action = await self.session.scalar(
            select(RecoveryAction)
            .where(
                RecoveryAction.id == action_id,
                RecoveryAction.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        if action is None:
            raise NotFoundError("Recovery action was not found in this workspace")
        if action.status is not RecoveryStatus.RUNNING:
            await self.session.rollback()
            raise ConflictError("Only an interrupted running recovery can be reconciled")
        source = await self.session.get(ToolCall, action.source_call_id)
        compensation = (
            None
            if source is None
            else await self.session.scalar(
                select(ToolCall).where(
                    ToolCall.workspace_id == workspace_id,
                    ToolCall.principal_id == source.principal_id,
                    ToolCall.idempotency_key == f"recovery-{action.id}",
                )
            )
        )
        if compensation is not None:
            action.compensation_call_id = compensation.id
        if compensation is not None and compensation.status is ToolCallStatus.SUCCEEDED:
            action.status = RecoveryStatus.SUCCEEDED
            action.result = {"compensation_call_id": str(compensation.id), "reconciled": True}
            action.error = None
        else:
            action.status = RecoveryStatus.MANUAL_REVIEW
            action.error = {
                "code": "INTERRUPTED_COMPENSATION_UNCONFIRMED",
                "message": "No durable success; verify external effects before further action",
            }
        action.encrypted_arguments = None
        action.encryption_key_id = None
        action.completed_at = datetime.now(UTC)
        await self.audit.append(
            workspace_id=workspace_id,
            aggregate_id=action.trigger_call_id,
            event_type="RECOVERY_RECONCILED",
            actor_principal_id=None,
            payload={
                "recovery_action_id": str(action.id),
                "status": action.status.value,
                "worker_stopped_confirmed": True,
            },
        )
        await self.session.commit()
        return action

    def _compensation_action(
        self,
        failed_call: ToolCall,
        source_call: ToolCall,
        source_version: ToolVersion,
        sequence: int,
    ) -> RecoveryAction:
        config = source_version.compensation_config or {}
        try:
            arguments = self._compensation_arguments(config, source_call.result)
            cipher = self.cipher or PayloadCipher()
            encrypted = cipher.encrypt(arguments)
            status = RecoveryStatus.PENDING
            action_type = RecoveryActionType.COMPENSATION
            reason_code = "DOWNSTREAM_EXECUTION_FAILED"
            error = None
        except ConfigurationError as exc:
            encrypted = None
            status = RecoveryStatus.MANUAL_REVIEW
            action_type = RecoveryActionType.MANUAL_REVIEW
            reason_code = "RECOVERY_ENCRYPTION_UNAVAILABLE"
            error = {"code": exc.code, "message": exc.message}
        except CompensationMappingError as exc:
            encrypted = None
            status = RecoveryStatus.MANUAL_REVIEW
            action_type = RecoveryActionType.MANUAL_REVIEW
            reason_code = "COMPENSATION_ARGUMENT_MAPPING_FAILED"
            error = {"code": reason_code, "message": str(exc)}
        tool_id = config.get("tool_id")
        return RecoveryAction(
            workspace_id=failed_call.workspace_id,
            trigger_call_id=failed_call.id,
            source_call_id=source_call.id,
            action_type=action_type,
            status=status,
            sequence=sequence,
            reason_code=reason_code,
            compensation_tool_id=None if tool_id is None else UUID(str(tool_id)),
            compensation_tool_version=config.get("tool_version"),
            encrypted_arguments=encrypted,
            encryption_key_id=(None if encrypted is None else cipher.active_key_id),
            error=error,
        )

    @classmethod
    def _compensation_arguments(
        cls,
        config: dict[str, Any],
        source_result: dict[str, Any] | None,
    ) -> dict[str, Any]:
        static_arguments = config.get("arguments", {})
        result_mapping = config.get("result_mapping", {})
        if not isinstance(static_arguments, dict) or not isinstance(result_mapping, dict):
            raise CompensationMappingError("Compensation configuration is malformed")
        arguments = deepcopy(static_arguments)
        if result_mapping and source_result is None:
            raise CompensationMappingError("Source call has no result to map")
        for target, pointer in result_mapping.items():
            if not isinstance(target, str) or not isinstance(pointer, str):
                raise CompensationMappingError("Compensation result mapping is malformed")
            try:
                arguments[target] = resolve_json_pointer(source_result, pointer)
            except JsonPointerError as exc:
                raise CompensationMappingError(str(exc)) from exc
        return arguments

    @staticmethod
    def _rollback_action(failed_call: ToolCall) -> RecoveryAction:
        return RecoveryAction(
            workspace_id=failed_call.workspace_id,
            trigger_call_id=failed_call.id,
            source_call_id=failed_call.id,
            action_type=RecoveryActionType.TRANSACTION_ROLLBACK,
            status=RecoveryStatus.SUCCEEDED,
            sequence=0,
            reason_code="TRANSACTION_ROLLED_BACK",
            result={"transaction_rolled_back": True},
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )

    @staticmethod
    def _manual_action(failed_call: ToolCall, reason_code: str, message: str) -> RecoveryAction:
        return RecoveryAction(
            workspace_id=failed_call.workspace_id,
            trigger_call_id=failed_call.id,
            source_call_id=failed_call.id,
            action_type=RecoveryActionType.MANUAL_REVIEW,
            status=RecoveryStatus.MANUAL_REVIEW,
            sequence=0,
            reason_code=reason_code,
            error={"code": reason_code, "message": message},
        )

    def _decrypt_arguments(self, action: RecoveryAction) -> dict[str, Any]:
        if action.encrypted_arguments is None or action.encryption_key_id is None:
            raise ConflictError("Recovery payload is unavailable")
        return (self.cipher or PayloadCipher()).decrypt(
            action.encrypted_arguments, action.encryption_key_id
        )
