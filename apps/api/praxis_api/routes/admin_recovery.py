from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import get_executor, get_session
from praxis_core.domain import RecoveryStatus
from praxis_core.execution import ToolExecutorProtocol
from praxis_core.schemas.recovery import RecoveryActionRead
from praxis_core.services.recovery import RecoveryService

router = APIRouter(prefix="/v1/admin/recovery-actions", tags=["recovery"])
Session = Annotated[AsyncSession, Depends(get_session)]
Executor = Annotated[ToolExecutorProtocol, Depends(get_executor)]


@router.get("", response_model=list[RecoveryActionRead])
async def list_recovery_actions(
    session: Session,
    executor: Executor,
    workspace_id: Annotated[UUID, Query()],
    recovery_status: Annotated[RecoveryStatus | None, Query(alias="status")] = None,
    trigger_call_id: Annotated[UUID | None, Query()] = None,
) -> list[RecoveryActionRead]:
    actions = await RecoveryService(session, executor).list_actions(
        workspace_id, recovery_status, trigger_call_id
    )
    return [RecoveryActionRead.model_validate(action) for action in actions]


@router.get("/{action_id}", response_model=RecoveryActionRead)
async def get_recovery_action(
    action_id: UUID,
    session: Session,
    executor: Executor,
    workspace_id: Annotated[UUID, Query()],
) -> RecoveryActionRead:
    action = await RecoveryService(session, executor).get_action(workspace_id, action_id)
    return RecoveryActionRead.model_validate(action)
