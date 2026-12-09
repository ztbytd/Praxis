from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import get_session
from praxis_core.audit import AuditExportService
from praxis_core.domain import ToolCallStatus
from praxis_core.models import AuditEvent, ToolCall
from praxis_core.schemas.execution import AuditEventRead, SignedAuditExportRead
from praxis_core.services.identity import IdentityService

router = APIRouter(prefix="/v1/admin/audit-events", tags=["audit"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("/export", response_model=SignedAuditExportRead)
async def export_audit_events(
    session: Session,
    response: Response,
    workspace_id: Annotated[UUID, Query()],
    occurred_from: Annotated[datetime | None, Query()] = None,
    occurred_to: Annotated[datetime | None, Query()] = None,
) -> dict[str, Any]:
    await IdentityService(session).require_workspace(workspace_id)
    cutoff = occurred_to or datetime.now(UTC)
    export = await AuditExportService(session).export(
        workspace_id=workspace_id,
        occurred_from=occurred_from,
        occurred_to=cutoff,
    )
    normalized_cutoff = (
        cutoff.replace(tzinfo=UTC) if cutoff.tzinfo is None else cutoff.astimezone(UTC)
    )
    timestamp = normalized_cutoff.strftime("%Y%m%dT%H%M%SZ")
    response.headers["Content-Disposition"] = (
        f'attachment; filename="praxis-audit-{workspace_id}-{timestamp}.json"'
    )
    return export


@router.get("", response_model=list[AuditEventRead])
async def search_audit_events(
    session: Session,
    workspace_id: Annotated[UUID, Query()],
    actor_principal_id: Annotated[UUID | None, Query()] = None,
    aggregate_id: Annotated[UUID | None, Query()] = None,
    tool_id: Annotated[UUID | None, Query()] = None,
    call_status: Annotated[ToolCallStatus | None, Query()] = None,
    event_type: Annotated[str | None, Query(max_length=100)] = None,
    occurred_from: Annotated[datetime | None, Query()] = None,
    occurred_to: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditEventRead]:
    await IdentityService(session).require_workspace(workspace_id)
    query = (
        select(AuditEvent)
        .outerjoin(
            ToolCall,
            (ToolCall.id == AuditEvent.aggregate_id)
            & (ToolCall.workspace_id == AuditEvent.workspace_id),
        )
        .where(AuditEvent.workspace_id == workspace_id)
    )
    if actor_principal_id is not None:
        query = query.where(AuditEvent.actor_principal_id == actor_principal_id)
    if aggregate_id is not None:
        query = query.where(AuditEvent.aggregate_id == aggregate_id)
    if tool_id is not None:
        query = query.where(ToolCall.tool_id == tool_id)
    if call_status is not None:
        query = query.where(ToolCall.status == call_status)
    if event_type is not None:
        query = query.where(AuditEvent.event_type == event_type)
    if occurred_from is not None:
        query = query.where(AuditEvent.occurred_at >= occurred_from)
    if occurred_to is not None:
        query = query.where(AuditEvent.occurred_at <= occurred_to)
    events = await session.scalars(query.order_by(AuditEvent.occurred_at.desc()).limit(limit))
    return [AuditEventRead.model_validate(event) for event in events]
