import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_api.dependencies import AuthenticatedUser, get_session
from praxis_core.audit import AuditService
from praxis_core.config import get_settings
from praxis_core.domain import PrincipalStatus, ToolCallStatus, ToolStatus, ToolVersionStatus
from praxis_core.models import Tool, ToolCall, ToolVersion, WorkspaceMembership
from praxis_core.schemas.execution import ToolCallRead
from praxis_core.schemas.identity import (
    AccessTokenIssueRequest,
    AccessTokenResponse,
    AgentApproversUpdate,
    AgentRegisterRequest,
    AgentRegistrationResponse,
    AgentUpdate,
    AgentValidationCheck,
    AgentValidationRead,
    EffectiveToolPermissionRead,
    PrincipalCreate,
    PrincipalRead,
    PrincipalRolesUpdate,
    ResolvedResourceLimitsRead,
    ResourceLimitProfileRead,
    ResourceLimitProfileUpdate,
    WorkspaceApproversUpdate,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from praxis_core.security import issue_access_token
from praxis_core.services.identity import IdentityService
from praxis_core.services.policy import PolicyService
from praxis_core.services.resource_protection import ResourceProtectionService

router = APIRouter(prefix="/v1/admin", tags=["identity"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/workspaces", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    data: WorkspaceCreate, request: Request, session: Session
) -> WorkspaceRead:
    user = _management_user(request)
    return await IdentityService(session).create_workspace(
        data, None if user is None else user.account_id
    )


@router.get("/workspaces", response_model=list[WorkspaceRead])
async def list_workspaces(request: Request, session: Session) -> list[WorkspaceRead]:
    user = _management_user(request)
    return await IdentityService(session).list_workspaces(
        None if user is None else user.account_id
    )


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def get_workspace(workspace_id: UUID, session: Session) -> WorkspaceRead:
    row = await IdentityService(session).require_workspace_record(workspace_id)
    return WorkspaceRead.model_validate(row)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: UUID, data: WorkspaceUpdate, session: Session
) -> WorkspaceRead:
    row = await IdentityService(session).update_workspace(workspace_id, data)
    return WorkspaceRead.model_validate(row)


@router.put("/workspaces/{workspace_id}/approvers", response_model=WorkspaceRead)
async def replace_workspace_approvers(
    workspace_id: UUID,
    data: WorkspaceApproversUpdate,
    session: Session,
) -> WorkspaceRead:
    return await IdentityService(session).replace_workspace_approvers(workspace_id, data)


@router.get(
    "/workspaces/{workspace_id}/limits",
    response_model=ResourceLimitProfileRead | None,
)
async def get_workspace_limits(
    workspace_id: UUID, session: Session
) -> ResourceLimitProfileRead | None:
    service = IdentityService(session)
    await service.require_workspace_record(workspace_id)
    profile = await service.get_limit_profile(workspace_id)
    return None if profile is None else ResourceLimitProfileRead.model_validate(profile)


@router.put("/workspaces/{workspace_id}/limits", response_model=ResourceLimitProfileRead)
async def put_workspace_limits(
    workspace_id: UUID,
    data: ResourceLimitProfileUpdate,
    session: Session,
) -> ResourceLimitProfileRead:
    profile = await IdentityService(session).upsert_limit_profile(workspace_id, data)
    return ResourceLimitProfileRead.model_validate(profile)


@router.get(
    "/workspaces/{workspace_id}/resolved-limits",
    response_model=ResolvedResourceLimitsRead,
)
async def get_workspace_resolved_limits(
    workspace_id: UUID, session: Session
) -> ResolvedResourceLimitsRead:
    await IdentityService(session).require_workspace_record(workspace_id)
    limits = await ResourceProtectionService(session).resolve_limits(workspace_id)
    return ResolvedResourceLimitsRead(**limits.__dict__)


@router.post(
    "/workspaces/{workspace_id}/principals",
    response_model=PrincipalRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_principal(
    workspace_id: UUID, data: PrincipalCreate, session: Session
) -> PrincipalRead:
    return await IdentityService(session).create_principal(workspace_id, data)


@router.get("/principals", response_model=list[PrincipalRead])
async def list_principals(
    session: Session, workspace_id: Annotated[UUID, Query()]
) -> list[PrincipalRead]:
    return await IdentityService(session).list_principals(workspace_id)


@router.post(
    "/agents/register",
    response_model=AgentRegistrationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register_agent(data: AgentRegisterRequest, session: Session) -> AgentRegistrationResponse:
    service = IdentityService(session)
    principal, roles = await service.register_agent(data)
    issued = issue_access_token(
        principal.id,
        principal.workspace_id,
        roles,
        expires_in_seconds=data.expires_in_seconds,
    )
    await _audit_token_issue(
        session,
        workspace_id=principal.workspace_id,
        principal_id=principal.id,
        jti=issued.jti,
        expires_at=issued.expires_at.isoformat(),
    )
    await service.commit_agent_registration(principal)
    return AgentRegistrationResponse(
        agent=await service.read_agent(principal.workspace_id, principal.id),
        credential=AccessTokenResponse(access_token=issued.token, expires_at=issued.expires_at),
    )


@router.get("/agents", response_model=list[PrincipalRead])
async def list_agents(
    session: Session,
    workspace_id: Annotated[UUID, Query()],
    agent_status: Annotated[PrincipalStatus | None, Query(alias="status")] = None,
    include_archived: Annotated[bool, Query()] = False,
    search: Annotated[str | None, Query(max_length=160)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PrincipalRead]:
    return await IdentityService(session).list_agents(
        workspace_id,
        status=agent_status,
        include_archived=include_archived,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get("/agents/{agent_id}", response_model=PrincipalRead)
async def get_agent(
    agent_id: UUID, session: Session, workspace_id: Annotated[UUID, Query()]
) -> PrincipalRead:
    return await IdentityService(session).read_agent(workspace_id, agent_id)


@router.patch("/agents/{agent_id}", response_model=PrincipalRead)
async def update_agent(
    agent_id: UUID,
    data: AgentUpdate,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> PrincipalRead:
    return await IdentityService(session).update_agent(workspace_id, agent_id, data)


@router.post("/agents/{agent_id}/archive", response_model=PrincipalRead)
async def archive_agent(
    agent_id: UUID, session: Session, workspace_id: Annotated[UUID, Query()]
) -> PrincipalRead:
    return await IdentityService(session).archive_agent(workspace_id, agent_id)


@router.put("/agents/{agent_id}/roles", response_model=PrincipalRead)
async def replace_agent_roles(
    agent_id: UUID,
    data: PrincipalRolesUpdate,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> PrincipalRead:
    return await IdentityService(session).replace_roles(workspace_id, agent_id, data)


@router.put("/agents/{agent_id}/approvers", response_model=PrincipalRead)
async def replace_agent_approvers(
    agent_id: UUID,
    data: AgentApproversUpdate,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> PrincipalRead:
    return await IdentityService(session).replace_agent_approvers(
        workspace_id, agent_id, data
    )


@router.post("/principals/{principal_id}/access-token", response_model=AccessTokenResponse)
async def create_access_token(
    principal_id: UUID, data: AccessTokenIssueRequest, session: Session
) -> AccessTokenResponse:
    principal = await IdentityService(session).require_principal(data.workspace_id, principal_id)
    roles = list(
        await session.scalars(
            select(WorkspaceMembership.role).where(
                WorkspaceMembership.workspace_id == data.workspace_id,
                WorkspaceMembership.principal_id == principal.id,
            )
        )
    )
    issued = issue_access_token(
        principal.id,
        principal.workspace_id,
        roles,
        expires_in_seconds=data.expires_in_seconds,
    )
    await _audit_token_issue(
        session,
        workspace_id=principal.workspace_id,
        principal_id=principal.id,
        jti=issued.jti,
        expires_at=issued.expires_at.isoformat(),
    )
    await session.commit()
    return AccessTokenResponse(access_token=issued.token, expires_at=issued.expires_at)


@router.get("/agents/{agent_id}/limits", response_model=ResourceLimitProfileRead | None)
async def get_agent_limits(
    agent_id: UUID, session: Session, workspace_id: Annotated[UUID, Query()]
) -> ResourceLimitProfileRead | None:
    await IdentityService(session).require_agent(workspace_id, agent_id)
    profile = await IdentityService(session).get_limit_profile(workspace_id, agent_id)
    return None if profile is None else ResourceLimitProfileRead.model_validate(profile)


@router.put("/agents/{agent_id}/limits", response_model=ResourceLimitProfileRead)
async def put_agent_limits(
    agent_id: UUID,
    data: ResourceLimitProfileUpdate,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
) -> ResourceLimitProfileRead:
    profile = await IdentityService(session).upsert_limit_profile(workspace_id, data, agent_id)
    return ResourceLimitProfileRead.model_validate(profile)


@router.get("/agents/{agent_id}/permissions", response_model=list[EffectiveToolPermissionRead])
async def get_agent_permissions(
    agent_id: UUID,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
    environment: Annotated[str, Query(max_length=80)] = "development",
) -> list[EffectiveToolPermissionRead]:
    await IdentityService(session).require_agent(workspace_id, agent_id)
    tools = list(
        await session.scalars(
            select(Tool)
            .where(Tool.workspace_id == workspace_id, Tool.status == ToolStatus.ACTIVE)
            .order_by(Tool.name)
        )
    )
    policy = PolicyService(session)
    result: list[EffectiveToolPermissionRead] = []
    for tool in tools:
        version = await session.scalar(
            select(ToolVersion)
            .where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.status == ToolVersionStatus.PUBLISHED,
            )
            .order_by(ToolVersion.version.desc())
            .limit(1)
        )
        if version is None:
            continue
        decision = await policy.evaluate(
            workspace_id, agent_id, tool.id, version.version, environment
        )
        result.append(
            EffectiveToolPermissionRead(
                tool_id=tool.id,
                tool_slug=tool.slug,
                tool_name=tool.name,
                tool_version=version.version,
                outcome=decision.outcome.value,
                reason_code=decision.reason_code,
                matched_policy_version_ids=decision.matched_policy_version_ids,
            )
        )
    return result


@router.get("/agents/{agent_id}/validation", response_model=AgentValidationRead)
async def validate_agent(
    agent_id: UUID, session: Session, workspace_id: Annotated[UUID, Query()]
) -> AgentValidationRead:
    service = IdentityService(session)
    agent = await service.require_agent(workspace_id, agent_id)
    roles = await service.list_roles(agent.id)
    settings = get_settings()
    limits = await ResourceProtectionService(session).resolve_limits(workspace_id, agent_id)
    accessible = []
    if agent.status.value == "ACTIVE":
        accessible = await PolicyService(session).discover(
            workspace_id, agent_id, settings.environment
        )
    recent_calls = list(
        await session.scalars(
            select(ToolCall)
            .where(
                ToolCall.workspace_id == workspace_id,
                ToolCall.principal_id == agent_id,
            )
            .order_by(ToolCall.created_at.desc())
            .limit(100)
        )
    )
    checks = [
        AgentValidationCheck(
            code="AGENT_ACTIVE",
            passed=agent.status.value == "ACTIVE",
            message="Agent 已启用" if agent.status.value == "ACTIVE" else "Agent 已禁用",
        ),
        AgentValidationCheck(
            code="ROLES_CONFIGURED", passed=bool(roles), message=f"已配置 {len(roles)} 个角色"
        ),
        AgentValidationCheck(
            code="JWT_SIGNING_READY",
            passed=bool(settings.auth_jwt_secret and settings.auth_jwt_secret.get_secret_value()),
            message="JWT 签发配置可用",
        ),
        AgentValidationCheck(
            code="TOOLS_ACCESSIBLE",
            passed=bool(accessible),
            message=f"当前可访问 {len(accessible)} 个工具",
        ),
    ]
    blocked = any(not item.passed for item in checks[:3])
    validation_status = "BLOCKED" if blocked else ("WARNING" if not accessible else "READY")
    return AgentValidationRead(
        status=validation_status,
        valid=validation_status == "READY",
        checks=checks,
        accessible_tool_count=len(accessible),
        recent_call_count=len(recent_calls),
        recent_denied_count=sum(item.status == ToolCallStatus.DENIED for item in recent_calls),
        recent_failed_count=sum(
            item.status in {ToolCallStatus.FAILED, ToolCallStatus.UNKNOWN} for item in recent_calls
        ),
        resolved_limits=ResolvedResourceLimitsRead(**limits.__dict__),
    )


@router.get("/agents/{agent_id}/tool-calls", response_model=list[ToolCallRead])
async def list_agent_tool_calls(
    agent_id: UUID,
    session: Session,
    workspace_id: Annotated[UUID, Query()],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ToolCallRead]:
    await IdentityService(session).require_agent(workspace_id, agent_id)
    rows = await session.scalars(
        select(ToolCall)
        .where(ToolCall.workspace_id == workspace_id, ToolCall.principal_id == agent_id)
        .order_by(ToolCall.created_at.desc())
        .limit(limit)
    )
    return [ToolCallRead.model_validate(row) for row in rows]


async def _audit_token_issue(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    principal_id: UUID,
    jti: UUID,
    expires_at: str,
) -> None:
    await AuditService(session).append(
        workspace_id=workspace_id,
        aggregate_id=principal_id,
        event_type="ACCESS_TOKEN_ISSUED",
        payload={
            "jti_sha256": hashlib.sha256(str(jti).encode()).hexdigest(),
            "expires_at": expires_at,
        },
        actor_principal_id=None,
    )


def _management_user(request: Request) -> AuthenticatedUser | None:
    value = getattr(request.state, "management_user", None)
    return value if isinstance(value, AuthenticatedUser) else None
