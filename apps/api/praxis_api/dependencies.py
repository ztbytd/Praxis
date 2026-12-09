from collections.abc import AsyncIterator
from dataclasses import dataclass
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.config import get_settings
from praxis_core.db import get_session_factory
from praxis_core.domain import AccountStatus, PrincipalStatus, WorkspaceStatus
from praxis_core.errors import ConfigurationError, ForbiddenError, UnauthorizedError
from praxis_core.execution import ToolExecutor, ToolExecutorProtocol
from praxis_core.models import Principal, UserAccount, Workspace, WorkspaceMembership
from praxis_core.security import decode_access_token, decode_user_session_token


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as session:
        yield session


def get_executor() -> ToolExecutorProtocol:
    return ToolExecutor()


def _valid_admin_key(provided_key: str | None) -> bool:
    configured = get_settings().admin_api_key
    return bool(
        configured is not None
        and configured.get_secret_value()
        and provided_key is not None
        and compare_digest(provided_key, configured.get_secret_value())
    )


def require_admin_key(
    provided_key: Annotated[str | None, Header(alias="X-Praxis-Admin-Key")] = None,
) -> None:
    configured = get_settings().admin_api_key
    if configured is None or not configured.get_secret_value():
        raise ConfigurationError("PRAXIS_ADMIN_API_KEY is required for management APIs")
    if not _valid_admin_key(provided_key):
        raise ForbiddenError("A valid management API key is required")


@dataclass(frozen=True)
class AuthenticatedActor:
    principal_id: UUID
    workspace_id: UUID
    roles: frozenset[str]


@dataclass(frozen=True)
class AuthenticatedUser:
    account_id: UUID
    username: str
    display_name: str
    session_version: int


_bearer = HTTPBearer(auto_error=False)


async def require_user(
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AuthenticatedUser:
    if credentials is None:
        raise UnauthorizedError("A Praxis user session is required")
    identity = decode_user_session_token(credentials.credentials)
    account = await session.scalar(
        select(UserAccount).where(
            UserAccount.id == identity.account_id,
            UserAccount.status == AccountStatus.ACTIVE,
            UserAccount.session_version == identity.session_version,
        )
    )
    if account is None:
        raise UnauthorizedError("The user session has been revoked or the account is unavailable")
    return AuthenticatedUser(
        account_id=account.id,
        username=account.username,
        display_name=account.display_name,
        session_version=account.session_version,
    )


async def require_management_user(
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    admin_key: Annotated[str | None, Header(alias="X-Praxis-Admin-Key")] = None,
) -> AuthenticatedUser | None:
    if _valid_admin_key(admin_key):
        return None
    if credentials is None:
        if admin_key is not None:
            raise ForbiddenError("A valid management API key is required")
        raise UnauthorizedError("A Praxis user session or management API key is required")
    identity = decode_user_session_token(credentials.credentials)
    account = await session.scalar(
        select(UserAccount).where(
            UserAccount.id == identity.account_id,
            UserAccount.status == AccountStatus.ACTIVE,
            UserAccount.session_version == identity.session_version,
        )
    )
    if account is None:
        raise UnauthorizedError("The user session has been revoked or the account is unavailable")
    return AuthenticatedUser(
        account_id=account.id,
        username=account.username,
        display_name=account.display_name,
        session_version=account.session_version,
    )


async def require_management_access(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[AuthenticatedUser | None, Depends(require_management_user)],
) -> None:
    request.state.management_user = user
    if user is None:
        return
    path = request.url.path.rstrip("/")
    if path == "/v1/admin/workspaces" and request.method in {"GET", "POST"}:
        return
    raw_workspace_id = request.path_params.get("workspace_id") or request.query_params.get(
        "workspace_id"
    )
    if raw_workspace_id is None and request.method not in {"GET", "HEAD"}:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        if isinstance(body, dict):
            raw_workspace_id = body.get("workspace_id")
    try:
        workspace_id = UUID(str(raw_workspace_id))
    except (TypeError, ValueError) as exc:
        raise ForbiddenError("A workspace-scoped user permission is required") from exc
    principal = await session.scalar(
        select(Principal).where(
            Principal.workspace_id == workspace_id,
            Principal.account_id == user.account_id,
            Principal.status == PrincipalStatus.ACTIVE,
        )
    )
    if principal is None:
        raise ForbiddenError("The current user does not belong to this workspace")
    roles = set(
        await session.scalars(
            select(WorkspaceMembership.role).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.principal_id == principal.id,
            )
        )
    )
    if request.method not in {"GET", "HEAD"}:
        if "workspace_admin" not in roles:
            raise ForbiddenError("Workspace administrator permission is required")
        return
    if roles.intersection({"workspace_admin", "workspace_auditor"}):
        return
    reviewer_read_paths = ("/v1/admin/agents", "/v1/admin/principals")
    if "approval_reviewer" in roles and path.startswith(reviewer_read_paths):
        return
    raise ForbiddenError("The current workspace role cannot access this management resource")


async def require_actor(
    session: Annotated[AsyncSession, Depends(get_session)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    admin_key: Annotated[str | None, Header(alias="X-Praxis-Admin-Key")] = None,
) -> AuthenticatedActor | None:
    if credentials is None:
        if _valid_admin_key(admin_key):
            return None
        raise UnauthorizedError("A Praxis bearer token is required")

    identity = decode_access_token(credentials.credentials)
    principal = await session.scalar(
        select(Principal)
        .join(Workspace, Workspace.id == Principal.workspace_id)
        .where(
            Principal.id == identity.principal_id,
            Principal.workspace_id == identity.workspace_id,
            Principal.status == PrincipalStatus.ACTIVE,
            Workspace.status == WorkspaceStatus.ACTIVE,
        )
    )
    if principal is None:
        raise UnauthorizedError("The authenticated principal is disabled or unavailable")

    roles = frozenset(
        await session.scalars(
            select(WorkspaceMembership.role).where(
                WorkspaceMembership.workspace_id == identity.workspace_id,
                WorkspaceMembership.principal_id == identity.principal_id,
            )
        )
    )
    return AuthenticatedActor(
        principal_id=identity.principal_id,
        workspace_id=identity.workspace_id,
        roles=roles,
    )


def enforce_actor_scope(
    actor: AuthenticatedActor | None,
    workspace_id: UUID,
    principal_id: UUID | None = None,
) -> None:
    if actor is None:
        return
    if actor.workspace_id != workspace_id:
        raise ForbiddenError("The access token does not belong to this workspace")
    if principal_id is not None and actor.principal_id != principal_id:
        raise ForbiddenError("The access token does not belong to this principal")
