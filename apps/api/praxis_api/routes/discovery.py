from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import (
    AuthenticatedActor,
    enforce_actor_scope,
    get_session,
    require_actor,
)
from praxis_core.schemas.registry import ToolDiscoveryResponse
from praxis_core.services.policy import PolicyService

router = APIRouter(prefix="/v1/tools", tags=["tool-discovery"])
Session = Annotated[AsyncSession, Depends(get_session)]
Actor = Annotated[AuthenticatedActor | None, Depends(require_actor)]


@router.get("/discovery", response_model=ToolDiscoveryResponse)
async def discover_tools(
    session: Session,
    actor: Actor,
    workspace_id: Annotated[UUID, Query()],
    principal_id: Annotated[UUID, Query()],
    environment: Annotated[str, Query(min_length=1, max_length=80)] = "development",
) -> ToolDiscoveryResponse:
    enforce_actor_scope(actor, workspace_id, principal_id)
    tools = await PolicyService(session).discover(workspace_id, principal_id, environment)
    return ToolDiscoveryResponse(tools=tools)
