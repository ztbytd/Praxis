"""Workspace-scoped observability reads for authenticated console users."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import get_executor, get_session
from praxis_core.execution import ToolExecutorProtocol
from praxis_core.schemas.execution import (
    AuditEventRead,
    AuditTrailRead,
    ExecutionAttemptRead,
    ToolCallDetail,
    ToolCallRead,
    TraceEdgeRead,
    TraceRead,
)
from praxis_core.services.tool_calls import ToolCallService

router = APIRouter(prefix="/v1/admin", tags=["observability"])
Session = Annotated[AsyncSession, Depends(get_session)]
Executor = Annotated[ToolExecutorProtocol, Depends(get_executor)]


@router.get("/tool-calls/{call_id}", response_model=ToolCallDetail)
async def get_tool_call(
    call_id: UUID,
    session: Session,
    executor: Executor,
    workspace_id: Annotated[UUID, Query()],
) -> ToolCallDetail:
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
    workspace_id: Annotated[UUID, Query()],
) -> TraceRead:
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
    workspace_id: Annotated[UUID, Query()],
) -> AuditTrailRead:
    events, chain_valid = await ToolCallService(session, executor).get_audit_trail(
        workspace_id, call_id
    )
    return AuditTrailRead(
        call_id=call_id,
        chain_valid=chain_valid,
        events=[AuditEventRead.model_validate(event) for event in events],
    )
