from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import get_session
from praxis_core.schemas.registry import (
    ToolCreate,
    ToolRead,
    ToolVersionCreate,
    ToolVersionRead,
)
from praxis_core.services.registry import ToolRegistryService

router = APIRouter(prefix="/v1/admin/tools", tags=["tools"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("", response_model=ToolRead, status_code=status.HTTP_201_CREATED)
async def create_tool(data: ToolCreate, session: Session) -> ToolRead:
    tool = await ToolRegistryService(session).create_tool(data)
    return ToolRead.model_validate(tool)


@router.get("", response_model=list[ToolRead])
async def list_tools(session: Session, workspace_id: Annotated[UUID, Query()]) -> list[ToolRead]:
    tools = await ToolRegistryService(session).list_tools(workspace_id)
    return [ToolRead.model_validate(tool) for tool in tools]


@router.delete("/{tool_id}", response_model=ToolRead)
async def delete_draft_tool(
    tool_id: UUID,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ToolRead:
    tool = await ToolRegistryService(session).delete_draft(workspace_id, tool_id)
    return ToolRead.model_validate(tool)


@router.post("/{tool_id}/disable", response_model=ToolRead)
async def disable_tool(
    tool_id: UUID,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ToolRead:
    tool = await ToolRegistryService(session).disable_tool(workspace_id, tool_id)
    return ToolRead.model_validate(tool)


@router.post("/{tool_id}/enable", response_model=ToolRead)
async def enable_tool(
    tool_id: UUID,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ToolRead:
    tool = await ToolRegistryService(session).enable_tool(workspace_id, tool_id)
    return ToolRead.model_validate(tool)


@router.post(
    "/{tool_id}/versions",
    response_model=ToolVersionRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_tool_version(
    tool_id: UUID,
    data: ToolVersionCreate,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ToolVersionRead:
    version = await ToolRegistryService(session).create_version(workspace_id, tool_id, data)
    return ToolVersionRead.model_validate(version)


@router.get("/{tool_id}/versions", response_model=list[ToolVersionRead])
async def list_tool_versions(
    tool_id: UUID,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> list[ToolVersionRead]:
    versions = await ToolRegistryService(session).list_versions(workspace_id, tool_id)
    return [ToolVersionRead.model_validate(version) for version in versions]


@router.delete("/{tool_id}/versions/{version_number}", response_model=ToolVersionRead)
async def delete_draft_tool_version(
    tool_id: UUID,
    version_number: int,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ToolVersionRead:
    version = await ToolRegistryService(session).discard_draft_version(
        workspace_id, tool_id, version_number
    )
    return ToolVersionRead.model_validate(version)


@router.post(
    "/{tool_id}/versions/{version_number}/publish",
    response_model=ToolVersionRead,
)
async def publish_tool_version(
    tool_id: UUID,
    version_number: int,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ToolVersionRead:
    version = await ToolRegistryService(session).publish_version(
        workspace_id, tool_id, version_number
    )
    return ToolVersionRead.model_validate(version)
