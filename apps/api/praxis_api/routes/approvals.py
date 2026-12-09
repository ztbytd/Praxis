from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import (
    AuthenticatedUser,
    get_executor,
    get_session,
    require_management_user,
)
from praxis_core.domain import ApprovalStatus
from praxis_core.errors import ForbiddenError
from praxis_core.execution import ToolExecutorProtocol
from praxis_core.models import Approval, Principal, Tool, ToolCall
from praxis_core.schemas.approval import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalRead,
)
from praxis_core.schemas.execution import ToolCallRead
from praxis_core.services.approvals import ApprovalService

router = APIRouter(prefix="/v1/approvals", tags=["approvals"])
Session = Annotated[AsyncSession, Depends(get_session)]
Executor = Annotated[ToolExecutorProtocol, Depends(get_executor)]
User = Annotated[AuthenticatedUser | None, Depends(require_management_user)]


@router.get("", response_model=list[ApprovalRead])
async def list_approvals(
    session: Session,
    executor: Executor,
    user: User,
    workspace_id: Annotated[UUID, Query()],
    approval_status: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
    requester_principal_id: Annotated[UUID | None, Query()] = None,
) -> list[ApprovalRead]:
    await _require_workspace_user(session, user, workspace_id)
    approvals = await ApprovalService(session, executor).list_approvals(
        workspace_id, approval_status, requester_principal_id
    )
    return await _approval_reads(session, approvals, workspace_id)


@router.get("/{approval_id}", response_model=ApprovalRead)
async def get_approval(
    approval_id: UUID,
    session: Session,
    executor: Executor,
    user: User,
    workspace_id: Annotated[UUID, Query()],
) -> ApprovalRead:
    await _require_workspace_user(session, user, workspace_id)
    approval = await ApprovalService(session, executor).get_approval(workspace_id, approval_id)
    return (await _approval_reads(session, [approval], workspace_id))[0]


@router.post("/{approval_id}/approve", response_model=ApprovalDecisionResponse)
async def approve(
    approval_id: UUID,
    data: ApprovalDecisionRequest,
    session: Session,
    executor: Executor,
    user: User,
    workspace_id: Annotated[UUID, Query()],
) -> ApprovalDecisionResponse:
    data = await _decision_for_current_user(session, user, workspace_id, data)
    approval, call = await ApprovalService(session, executor).approve(
        workspace_id, approval_id, data
    )
    return ApprovalDecisionResponse(
        approval=(await _approval_reads(session, [approval], workspace_id))[0],
        call=ToolCallRead.model_validate(call),
    )


@router.post("/{approval_id}/reject", response_model=ApprovalDecisionResponse)
async def reject(
    approval_id: UUID,
    data: ApprovalDecisionRequest,
    session: Session,
    executor: Executor,
    user: User,
    workspace_id: Annotated[UUID, Query()],
) -> ApprovalDecisionResponse:
    data = await _decision_for_current_user(session, user, workspace_id, data)
    approval, call = await ApprovalService(session, executor).reject(
        workspace_id, approval_id, data
    )
    return ApprovalDecisionResponse(
        approval=(await _approval_reads(session, [approval], workspace_id))[0],
        call=ToolCallRead.model_validate(call),
    )


async def _require_workspace_user(
    session: AsyncSession,
    user: AuthenticatedUser | None,
    workspace_id: UUID,
) -> Principal | None:
    if user is None:
        return None
    principal = await session.scalar(
        select(Principal).where(
            Principal.workspace_id == workspace_id,
            Principal.account_id == user.account_id,
        )
    )
    if principal is None:
        raise ForbiddenError("The current user does not belong to this workspace")
    return principal


async def _approval_reads(
    session: AsyncSession, approvals: list[Approval], workspace_id: UUID
) -> list[ApprovalRead]:
    if not approvals:
        return []
    call_rows = await session.execute(
        select(ToolCall.id, ToolCall.tool_id, Tool.name, ToolCall.arguments)
        .join(Tool, Tool.id == ToolCall.tool_id)
        .where(
            ToolCall.workspace_id == workspace_id,
            ToolCall.id.in_([approval.call_id for approval in approvals]),
        )
    )
    calls = {
        call_id: (tool_id, tool_name, arguments)
        for call_id, tool_id, tool_name, arguments in call_rows.all()
    }
    principal_ids = {
        principal_id
        for approval in approvals
        for principal_id in (approval.requested_by_principal_id, approval.decided_by_principal_id)
        if principal_id is not None
    }
    principal_rows = await session.execute(
        select(Principal.id, Principal.name).where(
            Principal.workspace_id == workspace_id, Principal.id.in_(principal_ids)
        )
    )
    names: dict[UUID, str] = {principal_id: name for principal_id, name in principal_rows.all()}
    return [
        ApprovalRead.model_validate(approval).model_copy(
            update={
                "tool_id": calls[approval.call_id][0] if approval.call_id in calls else None,
                "tool_name": calls[approval.call_id][1] if approval.call_id in calls else None,
                "call_arguments": calls[approval.call_id][2] if approval.call_id in calls else None,
                "requested_by_name": names.get(approval.requested_by_principal_id),
                "decided_by_name": (
                    names.get(approval.decided_by_principal_id)
                    if approval.decided_by_principal_id is not None
                    else None
                ),
            }
        )
        for approval in approvals
    ]


async def _decision_for_current_user(
    session: AsyncSession,
    user: AuthenticatedUser | None,
    workspace_id: UUID,
    data: ApprovalDecisionRequest,
) -> ApprovalDecisionRequest:
    if user is None:
        if data.approver_principal_id is None:
            raise ForbiddenError("Management-key approval requires an explicit approver")
        return data
    principal = await _require_workspace_user(session, user, workspace_id)
    assert principal is not None
    return data.model_copy(update={"approver_principal_id": principal.id})
