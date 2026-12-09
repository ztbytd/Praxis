from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit import AuditService
from praxis_core.domain import ApprovalStatus, PolicyEffect, ToolCallStatus
from praxis_core.errors import ConflictError, NotFoundError
from praxis_core.execution import ToolExecutorProtocol
from praxis_core.models import Approval, ToolCall, WorkspaceMembership
from praxis_core.schemas.approval import ApprovalDecisionRequest
from praxis_core.security import PayloadCipher
from praxis_core.services.identity import IdentityService
from praxis_core.services.policy import PolicyService
from praxis_core.services.tool_calls import ToolCallService


class ApprovalService:
    reviewer_roles = frozenset({"approval_reviewer", "workspace_admin"})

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

    def tool_call_service(self) -> ToolCallService:
        return ToolCallService(self.session, self.executor, self.cipher)

    async def list_approvals(
        self,
        workspace_id: UUID,
        status: ApprovalStatus | None = None,
        requester_principal_id: UUID | None = None,
    ) -> list[Approval]:
        query = select(Approval).where(Approval.workspace_id == workspace_id)
        if status is not None:
            query = query.where(Approval.status == status)
        if requester_principal_id is not None:
            query = query.where(Approval.requested_by_principal_id == requester_principal_id)
        approvals = await self.session.scalars(query.order_by(Approval.created_at.desc()))
        return list(approvals)

    async def get_approval(self, workspace_id: UUID, approval_id: UUID) -> Approval:
        approval = await self.session.scalar(
            select(Approval).where(
                Approval.id == approval_id,
                Approval.workspace_id == workspace_id,
            )
        )
        if approval is None:
            raise NotFoundError("Approval was not found in this workspace")
        return approval

    async def approve(
        self,
        workspace_id: UUID,
        approval_id: UUID,
        decision: ApprovalDecisionRequest,
    ) -> tuple[Approval, ToolCall]:
        if decision.approver_principal_id is None:
            raise ConflictError("An authenticated approver is required")
        approval = await self.get_approval(workspace_id, approval_id)
        await self._require_reviewer(
            workspace_id,
            decision.approver_principal_id,
            approval.requested_by_principal_id,
        )
        self._ensure_pending(approval)
        if approval.requested_by_principal_id == decision.approver_principal_id:
            raise ConflictError("Requesters cannot approve their own tool calls")
        if self._is_expired(approval):
            await self._expire_one(approval)
            raise ConflictError("Approval has expired")

        calls = self.tool_call_service()
        call = await calls.get_call(workspace_id, approval.call_id)
        if call.status is not ToolCallStatus.PENDING_APPROVAL:
            raise ConflictError("Tool call is no longer awaiting approval")
        version = await calls.get_version_for_call(call)
        policy = await PolicyService(self.session).evaluate(
            workspace_id=call.workspace_id,
            principal_id=call.principal_id,
            tool_id=call.tool_id,
            tool_version=version.version,
            environment=call.environment,
        )
        if policy.outcome is PolicyEffect.DENY:
            claimed = await self._claim(
                approval,
                ApprovalStatus.REJECTED,
                decision.approver_principal_id,
                "Rejected because policy changed: " + policy.reason_code,
            )
            if not claimed:
                raise ConflictError("Approval was already decided")
            call.policy_outcome = PolicyEffect.DENY
            call.policy_reason_code = policy.reason_code
            call.error = {"code": policy.reason_code, "message": "Policy changed before approval"}
            call.encrypted_arguments = None
            call.encryption_key_id = None
            await calls.transition(call, ToolCallStatus.DENIED, "APPROVAL_POLICY_DENIED")
            await self.session.refresh(approval)
            return approval, call

        arguments = self._decrypt_arguments(call)
        claimed = await self._claim(
            approval,
            ApprovalStatus.APPROVED,
            decision.approver_principal_id,
            decision.comment,
        )
        if not claimed:
            raise ConflictError("Approval was already decided")
        await self.audit.append(
            workspace_id=workspace_id,
            aggregate_id=call.id,
            event_type="APPROVAL_APPROVED",
            actor_principal_id=decision.approver_principal_id,
            payload={"approval_id": str(approval.id), "comment": decision.comment},
        )
        await self.session.commit()
        await self.session.refresh(approval)
        call = await calls.execute_call(call, version, arguments)
        return approval, call

    async def reject(
        self,
        workspace_id: UUID,
        approval_id: UUID,
        decision: ApprovalDecisionRequest,
    ) -> tuple[Approval, ToolCall]:
        if decision.approver_principal_id is None:
            raise ConflictError("An authenticated approver is required")
        if not decision.comment.strip():
            raise ConflictError("A rejection comment is required")
        approval = await self.get_approval(workspace_id, approval_id)
        await self._require_reviewer(
            workspace_id,
            decision.approver_principal_id,
            approval.requested_by_principal_id,
        )
        self._ensure_pending(approval)
        if approval.requested_by_principal_id == decision.approver_principal_id:
            raise ConflictError("Requesters cannot review their own tool calls")
        if self._is_expired(approval):
            await self._expire_one(approval)
            raise ConflictError("Approval has expired")
        claimed = await self._claim(
            approval,
            ApprovalStatus.REJECTED,
            decision.approver_principal_id,
            decision.comment,
        )
        if not claimed:
            raise ConflictError("Approval was already decided")
        calls = self.tool_call_service()
        call = await calls.get_call(workspace_id, approval.call_id)
        call.policy_reason_code = "APPROVAL_REJECTED"
        call.error = {"code": "APPROVAL_REJECTED", "message": "Tool call was rejected"}
        call.encrypted_arguments = None
        call.encryption_key_id = None
        await calls.transition(
            call,
            ToolCallStatus.DENIED,
            "APPROVAL_REJECTED",
            {"approval_id": str(approval.id), "comment": decision.comment},
        )
        await self.session.refresh(approval)
        return approval, call

    async def expire_pending(self, now: datetime | None = None) -> int:
        deadline = now or datetime.now(UTC)
        approvals = list(
            await self.session.scalars(
                select(Approval).where(
                    Approval.status == ApprovalStatus.PENDING,
                    Approval.expires_at <= deadline,
                )
            )
        )
        expired = 0
        for approval in approvals:
            if await self._expire_one(approval, deadline):
                expired += 1
        return expired

    async def _expire_one(self, approval: Approval, now: datetime | None = None) -> bool:
        decided_at = now or datetime.now(UTC)
        claimed = await self._claim(
            approval, ApprovalStatus.EXPIRED, None, "Approval expired", decided_at
        )
        if not claimed:
            return False
        calls = self.tool_call_service()
        call = await calls.get_call(approval.workspace_id, approval.call_id)
        if call.status is ToolCallStatus.PENDING_APPROVAL:
            call.policy_reason_code = "APPROVAL_EXPIRED"
            call.error = {"code": "APPROVAL_EXPIRED", "message": "Approval expired"}
            call.encrypted_arguments = None
            call.encryption_key_id = None
            await calls.transition(
                call,
                ToolCallStatus.DENIED,
                "APPROVAL_EXPIRED",
                {"approval_id": str(approval.id)},
            )
        else:
            await self.session.commit()
        return True

    async def _claim(
        self,
        approval: Approval,
        target: ApprovalStatus,
        approver_id: UUID | None,
        comment: str,
        decided_at: datetime | None = None,
    ) -> bool:
        result = await self.session.execute(
            update(Approval)
            .where(
                Approval.id == approval.id,
                Approval.status == ApprovalStatus.PENDING,
            )
            .values(
                status=target,
                decided_by_principal_id=approver_id,
                decision_comment=comment,
                decided_at=decided_at or datetime.now(UTC),
            )
            .returning(Approval.id)
        )
        return result.scalar_one_or_none() is not None

    async def _require_reviewer(
        self, workspace_id: UUID, principal_id: UUID, requester_principal_id: UUID
    ) -> None:
        await IdentityService(self.session).require_principal(workspace_id, principal_id)
        roles = set(
            await self.session.scalars(
                select(WorkspaceMembership.role).where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.principal_id == principal_id,
                )
            )
        )
        if not roles.intersection(self.reviewer_roles):
            raise ConflictError("Principal is not allowed to review approvals")
        configured = await IdentityService(self.session).effective_reviewer_principal_ids(
            requester_principal_id
        )
        if configured and principal_id not in configured:
            raise ConflictError("Principal is not assigned to review this agent")

    def _decrypt_arguments(self, call: ToolCall) -> dict[str, Any]:
        if call.encrypted_arguments is None or call.encryption_key_id is None:
            raise ConflictError("Approval payload is unavailable")
        cipher = self.cipher or PayloadCipher()
        return cipher.decrypt(call.encrypted_arguments, call.encryption_key_id)

    @staticmethod
    def _ensure_pending(approval: Approval) -> None:
        if approval.status is not ApprovalStatus.PENDING:
            raise ConflictError("Approval was already decided")

    @staticmethod
    def _is_expired(approval: Approval) -> bool:
        expires_at = approval.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        return expires_at <= datetime.now(UTC)
