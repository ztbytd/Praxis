from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import get_session
from praxis_core.schemas.policy import (
    PolicyCreate,
    PolicyDecisionRead,
    PolicyDecisionRequest,
    PolicyRead,
)
from praxis_core.services.policy import PolicyService

router = APIRouter(prefix="/v1/admin", tags=["policies"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post(
    "/policies",
    response_model=PolicyRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_policy(data: PolicyCreate, session: Session) -> PolicyRead:
    return await PolicyService(session).create_policy(data)


@router.get("/policies", response_model=list[PolicyRead])
async def list_policies(
    session: Session, workspace_id: Annotated[UUID, Query()]
) -> list[PolicyRead]:
    return await PolicyService(session).list_policies(workspace_id)


@router.post("/policy-decisions/evaluate", response_model=PolicyDecisionRead)
async def evaluate_policy(data: PolicyDecisionRequest, session: Session) -> PolicyDecisionRead:
    decision = await PolicyService(session).evaluate(
        workspace_id=data.workspace_id,
        principal_id=data.principal_id,
        tool_id=data.tool_id,
        tool_version=data.tool_version,
        environment=data.environment,
    )
    return PolicyDecisionRead.model_validate(decision)
