from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import (
    AuthenticatedActor,
    enforce_actor_scope,
    get_executor,
    get_session,
    require_actor,
)
from praxis_core.domain import ToolCallStatus
from praxis_core.execution import ToolExecutorProtocol
from praxis_core.schemas.execution import (
    AuditEventRead,
    AuditTrailRead,
    ExecutionAttemptRead,
    ToolCallCancelRequest,
    ToolCallCreate,
    ToolCallDetail,
    ToolCallRead,
    TraceEdgeRead,
    TraceRead,
)
from praxis_core.services.tool_calls import ToolCallService

router = APIRouter(prefix="/v1", tags=["tool-calls"])
Session = Annotated[AsyncSession, Depends(get_session)]
Executor = Annotated[ToolExecutorProtocol, Depends(get_executor)]
Actor = Annotated[AuthenticatedActor | None, Depends(require_actor)]


@router.post("/tool-calls", response_model=ToolCallRead)
async def submit_tool_call(
    data: ToolCallCreate,
    response: Response,
    session: Session,
    executor: Executor,
    actor: Actor,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=160)],
) -> ToolCallRead:
    enforce_actor_scope(actor, data.workspace_id, data.principal_id)
    call = await ToolCallService(session, executor).submit(data, idempotency_key)
    resource_limited = call.policy_reason_code in {
        "WORKSPACE_RATE_LIMITED",
        "PRINCIPAL_RATE_LIMITED",
        "TOOL_RATE_LIMITED",
        "TRACE_BUDGET_EXCEEDED",
    }
    response.status_code = {
        ToolCallStatus.PENDING_APPROVAL: status.HTTP_202_ACCEPTED,
        ToolCallStatus.DENIED: (
            status.HTTP_429_TOO_MANY_REQUESTS
            if resource_limited
            else status.HTTP_422_UNPROCESSABLE_CONTENT
            if call.policy_reason_code == "SCHEMA_VALIDATION_FAILED"
            else status.HTTP_403_FORBIDDEN
        ),
        ToolCallStatus.FAILED: status.HTTP_502_BAD_GATEWAY,
        ToolCallStatus.UNKNOWN: status.HTTP_502_BAD_GATEWAY,
    }.get(call.status, status.HTTP_200_OK)
    return ToolCallRead.model_validate(call)


@router.post("/tool-calls/{call_id}/cancel", response_model=ToolCallRead)
async def cancel_tool_call(
    call_id: UUID,
    data: ToolCallCancelRequest,
    session: Session,
    executor: Executor,
    actor: Actor,
    workspace_id: Annotated[UUID, Query()],
) -> ToolCallRead:
    service = ToolCallService(session, executor)
    call = await service.get_call(workspace_id, call_id)
    enforce_actor_scope(actor, workspace_id, call.principal_id)
    cancelled = await service.cancel(
        call,
        None if actor is None else actor.principal_id,
        data.reason,
    )
    return ToolCallRead.model_validate(cancelled)


@router.get("/tool-calls/{call_id}", response_model=ToolCallDetail)
async def get_tool_call(
    call_id: UUID,
    session: Session,
    executor: Executor,
    actor: Actor,
    workspace_id: Annotated[UUID, Query()],
) -> ToolCallDetail:
    enforce_actor_scope(actor, workspace_id)
    service = ToolCallService(session, executor)
    call = await service.get_call(workspace_id, call_id)
    attempts = await service.get_attempts(call.id)
    return ToolCallDetail(
        **ToolCallRead.model_validate(call).model_dump(),
        attempts=[ExecutionAttemptRead.model_validate(attempt) for attempt in attempts],
    )


@router.get("/traces/{trace_id}", response_model=TraceRead)
async def get_trace(
    trace_id: UUID,
    session: Session,
    executor: Executor,
    actor: Actor,
    workspace_id: Annotated[UUID, Query()],
) -> TraceRead:
    enforce_actor_scope(actor, workspace_id)
    calls, edges = await ToolCallService(session, executor).get_trace(workspace_id, trace_id)
    return TraceRead(
        trace_id=trace_id,
        calls=[ToolCallRead.model_validate(call) for call in calls],
        edges=[TraceEdgeRead.model_validate(edge) for edge in edges],
    )


@router.get("/tool-calls/{call_id}/audit-events", response_model=AuditTrailRead)
async def get_audit_trail(
    call_id: UUID,
    session: Session,
    executor: Executor,
    actor: Actor,
    workspace_id: Annotated[UUID, Query()],
) -> AuditTrailRead:
    enforce_actor_scope(actor, workspace_id)
    events, chain_valid = await ToolCallService(session, executor).get_audit_trail(
        workspace_id, call_id
    )
    return AuditTrailRead(
        call_id=call_id,
        chain_valid=chain_valid,
        events=[AuditEventRead.model_validate(event) for event in events],
    )
