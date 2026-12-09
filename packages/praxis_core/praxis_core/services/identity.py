from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit import AuditService
from praxis_core.domain import (
    AccountStatus,
    ApprovalStatus,
    ApproverMode,
    PrincipalKind,
    PrincipalStatus,
    ToolCallStatus,
    WorkspaceStatus,
)
from praxis_core.errors import ConflictError, NotFoundError
from praxis_core.models import (
    AgentApprover,
    Approval,
    Principal,
    ResourceLimitProfile,
    ToolCall,
    UserAccount,
    Workspace,
    WorkspaceApprover,
    WorkspaceMembership,
)
from praxis_core.schemas.identity import (
    AgentApproversUpdate,
    AgentRegisterRequest,
    AgentUpdate,
    PrincipalCreate,
    PrincipalRead,
    PrincipalRolesUpdate,
    ResourceLimitProfileUpdate,
    WorkspaceApproversUpdate,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)


class IdentityService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_workspace(
        self, data: WorkspaceCreate, owner_account_id: UUID | None = None
    ) -> WorkspaceRead:
        if owner_account_id is not None and not data.default_approver_account_ids:
            raise ConflictError("At least one default approver is required")
        workspace = Workspace(slug=data.slug, name=data.name, status=WorkspaceStatus.ACTIVE)
        self.session.add(workspace)
        try:
            await self.session.flush()
            if owner_account_id is not None:
                await self._attach_account(workspace.id, owner_account_id, {"workspace_admin"})
            for account_id in dict.fromkeys(data.default_approver_account_ids):
                principal = await self._attach_account(
                    workspace.id, account_id, {"approval_reviewer"}
                )
                self.session.add(
                    WorkspaceApprover(workspace_id=workspace.id, principal_id=principal.id)
                )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Workspace slug already exists") from exc
        await self.session.refresh(workspace)
        return await self._workspace_read(workspace)

    async def list_workspaces(self, account_id: UUID | None = None) -> list[WorkspaceRead]:
        query = select(Workspace)
        if account_id is not None:
            query = (
                query.join(Principal, Principal.workspace_id == Workspace.id)
                .where(Principal.account_id == account_id)
                .distinct()
            )
        workspaces = list(await self.session.scalars(query.order_by(Workspace.name)))
        return [await self._workspace_read(workspace) for workspace in workspaces]

    async def require_workspace(self, workspace_id: UUID) -> Workspace:
        workspace = await self.session.scalar(
            select(Workspace).where(
                Workspace.id == workspace_id,
                Workspace.status == WorkspaceStatus.ACTIVE,
            )
        )
        if workspace is None:
            raise NotFoundError("Active workspace was not found")
        return workspace

    async def require_workspace_record(self, workspace_id: UUID) -> Workspace:
        workspace = await self.session.get(Workspace, workspace_id)
        if workspace is None:
            raise NotFoundError("Workspace was not found")
        return workspace

    async def update_workspace(self, workspace_id: UUID, data: WorkspaceUpdate) -> Workspace:
        workspace = await self.require_workspace_record(workspace_id)
        if data.name is not None:
            workspace.name = data.name
        if data.status is not None:
            workspace.status = data.status
        await self.session.commit()
        await self.session.refresh(workspace)
        return workspace

    async def replace_workspace_approvers(
        self, workspace_id: UUID, data: WorkspaceApproversUpdate
    ) -> WorkspaceRead:
        workspace = await self.require_workspace_record(workspace_id)
        await self.session.execute(
            delete(WorkspaceApprover).where(WorkspaceApprover.workspace_id == workspace_id)
        )
        for account_id in dict.fromkeys(data.account_ids):
            principal = await self._attach_account(
                workspace_id, account_id, {"approval_reviewer"}
            )
            self.session.add(
                WorkspaceApprover(workspace_id=workspace_id, principal_id=principal.id)
            )
        await self.session.commit()
        return await self._workspace_read(workspace)

    async def create_principal(self, workspace_id: UUID, data: PrincipalCreate) -> PrincipalRead:
        await self.require_workspace(workspace_id)
        principal, roles = self._new_principal(
            workspace_id=workspace_id,
            slug=data.slug,
            name=data.name,
            description=data.description,
            kind=data.kind,
            roles=data.roles,
        )
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Principal slug already exists in this workspace") from exc
        await self.session.refresh(principal)
        return await self._principal_read(principal, roles)

    async def register_agent(self, data: AgentRegisterRequest) -> tuple[Principal, list[str]]:
        await self.require_workspace(data.workspace_id)
        principal, roles = self._new_principal(
            workspace_id=data.workspace_id,
            slug=data.slug,
            name=data.name,
            description=data.description,
            kind=PrincipalKind.AGENT,
            roles=data.roles,
        )
        principal.approver_mode = data.approver_mode
        try:
            await self.session.flush()
            await self._assign_agent_approvers(
                principal, data.approver_mode, data.approver_account_ids
            )
            await AuditService(self.session).append(
                workspace_id=data.workspace_id,
                aggregate_id=principal.id,
                event_type="AGENT_REGISTERED",
                payload={"slug": principal.slug, "name": principal.name, "roles": roles},
                actor_principal_id=None,
            )
            if data.limits is not None:
                profile = ResourceLimitProfile(
                    workspace_id=data.workspace_id,
                    principal_id=principal.id,
                    scope_type="PRINCIPAL",
                    scope_id=principal.id,
                    calls_per_minute=data.limits.calls_per_minute,
                    trace_call_budget=data.limits.trace_call_budget,
                    max_trace_depth=data.limits.max_trace_depth,
                    max_repeated_signature=data.limits.max_repeated_signature,
                )
                self.session.add(profile)
                await AuditService(self.session).append(
                    workspace_id=data.workspace_id,
                    aggregate_id=principal.id,
                    event_type="RESOURCE_LIMIT_PROFILE_UPDATED",
                    payload=data.limits.model_dump(),
                    actor_principal_id=None,
                )
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Agent slug already exists in this workspace") from exc
        return principal, roles

    async def commit_agent_registration(self, principal: Principal) -> Principal:
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Agent registration conflicted with existing data") from exc
        await self.session.refresh(principal)
        return principal

    async def require_principal(self, workspace_id: UUID, principal_id: UUID) -> Principal:
        principal = await self.session.scalar(
            select(Principal).where(
                Principal.id == principal_id,
                Principal.workspace_id == workspace_id,
                Principal.status == PrincipalStatus.ACTIVE,
            )
        )
        if principal is None:
            raise NotFoundError("Active principal was not found in this workspace")
        return principal

    async def require_agent(self, workspace_id: UUID, principal_id: UUID) -> Principal:
        principal = await self.session.scalar(
            select(Principal).where(
                Principal.id == principal_id,
                Principal.workspace_id == workspace_id,
                Principal.kind == PrincipalKind.AGENT,
            )
        )
        if principal is None:
            raise NotFoundError("Agent was not found in this workspace")
        return principal

    async def list_principals(self, workspace_id: UUID) -> list[PrincipalRead]:
        await self.require_workspace_record(workspace_id)
        principals = list(
            await self.session.scalars(
                select(Principal)
                .where(Principal.workspace_id == workspace_id)
                .order_by(Principal.name)
            )
        )
        return [
            await self._principal_read(item, await self.list_roles(item.id))
            for item in principals
        ]

    async def list_agents(
        self,
        workspace_id: UUID,
        *,
        status: PrincipalStatus | None = None,
        include_archived: bool = False,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[PrincipalRead]:
        await self.require_workspace_record(workspace_id)
        query = select(Principal).where(
            Principal.workspace_id == workspace_id,
            Principal.kind == PrincipalKind.AGENT,
        )
        if status is not None:
            query = query.where(Principal.status == status)
        elif not include_archived:
            query = query.where(Principal.status != PrincipalStatus.ARCHIVED)
        if search:
            pattern = f"%{search.strip()}%"
            query = query.where(or_(Principal.name.ilike(pattern), Principal.slug.ilike(pattern)))
        agents = list(
            await self.session.scalars(query.order_by(Principal.name).offset(offset).limit(limit))
        )
        return [
            await self._principal_read(item, await self.list_roles(item.id)) for item in agents
        ]

    async def read_agent(self, workspace_id: UUID, principal_id: UUID) -> PrincipalRead:
        agent = await self.require_agent(workspace_id, principal_id)
        return await self._principal_read(agent, await self.list_roles(agent.id))

    async def update_agent(
        self, workspace_id: UUID, principal_id: UUID, data: AgentUpdate
    ) -> PrincipalRead:
        agent = await self.require_agent(workspace_id, principal_id)
        self._ensure_agent_mutable(agent)
        changes: dict[str, str] = {}
        if data.name is not None:
            agent.name = data.name
            changes["name"] = data.name
        if data.description is not None:
            agent.description = data.description
            changes["description"] = data.description
        if data.status is not None:
            agent.status = data.status
            changes["status"] = data.status.value
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=agent.id,
            event_type="AGENT_UPDATED",
            payload=changes,
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(agent)
        return await self._principal_read(agent, await self.list_roles(agent.id))

    async def archive_agent(self, workspace_id: UUID, principal_id: UUID) -> PrincipalRead:
        agent = await self.require_agent(workspace_id, principal_id)
        if agent.status is PrincipalStatus.ARCHIVED:
            return await self._principal_read(agent, await self.list_roles(agent.id))

        previous_status = agent.status
        agent.status = PrincipalStatus.ARCHIVED
        archived_at = datetime.now(UTC)
        pending_approvals = list(
            await self.session.scalars(
                select(Approval).where(
                    Approval.workspace_id == workspace_id,
                    Approval.requested_by_principal_id == principal_id,
                    Approval.status == ApprovalStatus.PENDING,
                )
            )
        )
        closed_approvals = 0
        audit = AuditService(self.session)
        for approval in pending_approvals:
            approval.status = ApprovalStatus.REJECTED
            approval.decision_comment = "Requesting agent archived"
            approval.decided_at = archived_at
            call = await self.session.get(ToolCall, approval.call_id)
            if call is not None and call.status is ToolCallStatus.PENDING_APPROVAL:
                call.status = ToolCallStatus.DENIED
                call.policy_reason_code = "AGENT_ARCHIVED"
                call.error = {
                    "code": "AGENT_ARCHIVED",
                    "message": "Requesting agent was archived",
                }
                call.encrypted_arguments = None
                call.encryption_key_id = None
                await audit.append(
                    workspace_id=workspace_id,
                    aggregate_id=call.id,
                    event_type="CALL_DENIED",
                    payload={
                        "from_status": ToolCallStatus.PENDING_APPROVAL.value,
                        "to_status": ToolCallStatus.DENIED.value,
                        "reason_code": "AGENT_ARCHIVED",
                        "approval_id": str(approval.id),
                    },
                    actor_principal_id=None,
                )
            closed_approvals += 1

        await audit.append(
            workspace_id=workspace_id,
            aggregate_id=agent.id,
            event_type="AGENT_ARCHIVED",
            payload={
                "from_status": previous_status.value,
                "closed_pending_approvals": closed_approvals,
            },
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(agent)
        return await self._principal_read(agent, await self.list_roles(agent.id))

    async def replace_roles(
        self, workspace_id: UUID, principal_id: UUID, data: PrincipalRolesUpdate
    ) -> PrincipalRead:
        agent = await self.require_agent(workspace_id, principal_id)
        self._ensure_agent_mutable(agent)
        roles = self._normalize_roles(data.roles)
        await self.session.execute(
            delete(WorkspaceMembership).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.principal_id == principal_id,
            )
        )
        self.session.add_all(
            [
                WorkspaceMembership(workspace_id=workspace_id, principal_id=principal_id, role=role)
                for role in roles
            ]
        )
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=principal_id,
            event_type="AGENT_ROLES_REPLACED",
            payload={"roles": roles},
            actor_principal_id=None,
        )
        await self.session.commit()
        return await self._principal_read(agent, roles)

    async def replace_agent_approvers(
        self,
        workspace_id: UUID,
        principal_id: UUID,
        data: AgentApproversUpdate,
    ) -> PrincipalRead:
        agent = await self.require_agent(workspace_id, principal_id)
        self._ensure_agent_mutable(agent)
        await self._assign_agent_approvers(
            agent, data.approver_mode, data.approver_account_ids
        )
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=principal_id,
            event_type="AGENT_APPROVERS_REPLACED",
            payload={
                "approver_mode": data.approver_mode.value,
                "approver_account_ids": [str(item) for item in data.approver_account_ids],
            },
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(agent)
        return await self._principal_read(agent, await self.list_roles(agent.id))

    async def effective_reviewer_principal_ids(self, agent_id: UUID) -> set[UUID]:
        agent = await self.session.get(Principal, agent_id)
        if agent is None or agent.kind is not PrincipalKind.AGENT:
            return set()
        workspace_ids: set[UUID] = set()
        agent_ids: set[UUID] = set()
        if agent.approver_mode in {ApproverMode.INHERIT, ApproverMode.EXTEND}:
            workspace_ids = set(
                await self.session.scalars(
                    select(WorkspaceApprover.principal_id).where(
                        WorkspaceApprover.workspace_id == agent.workspace_id
                    )
                )
            )
        if agent.approver_mode in {ApproverMode.OVERRIDE, ApproverMode.EXTEND}:
            agent_ids = set(
                await self.session.scalars(
                    select(AgentApprover.principal_id).where(
                        AgentApprover.agent_id == agent.id
                    )
                )
            )
        return workspace_ids | agent_ids

    async def get_limit_profile(
        self, workspace_id: UUID, principal_id: UUID | None = None
    ) -> ResourceLimitProfile | None:
        scope_type = "PRINCIPAL" if principal_id is not None else "WORKSPACE"
        scope_id = principal_id or workspace_id
        profile: ResourceLimitProfile | None = await self.session.scalar(
            select(ResourceLimitProfile).where(
                ResourceLimitProfile.workspace_id == workspace_id,
                ResourceLimitProfile.scope_type == scope_type,
                ResourceLimitProfile.scope_id == scope_id,
            )
        )
        return profile

    async def upsert_limit_profile(
        self,
        workspace_id: UUID,
        data: ResourceLimitProfileUpdate,
        principal_id: UUID | None = None,
    ) -> ResourceLimitProfile:
        await self.require_workspace_record(workspace_id)
        # Serialize first creation and updates of profiles in the same workspace.
        await self.session.scalar(
            select(Workspace).where(Workspace.id == workspace_id).with_for_update()
        )
        if principal_id is not None:
            agent = await self.require_agent(workspace_id, principal_id)
            self._ensure_agent_mutable(agent)
        profile = await self.get_limit_profile(workspace_id, principal_id)
        if profile is None:
            profile = ResourceLimitProfile(
                workspace_id=workspace_id,
                principal_id=principal_id,
                scope_type="PRINCIPAL" if principal_id is not None else "WORKSPACE",
                scope_id=principal_id or workspace_id,
            )
            self.session.add(profile)
        profile.calls_per_minute = data.calls_per_minute
        profile.trace_call_budget = data.trace_call_budget
        profile.max_trace_depth = data.max_trace_depth
        profile.max_repeated_signature = data.max_repeated_signature
        aggregate_id = principal_id or workspace_id
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=aggregate_id,
            event_type="RESOURCE_LIMIT_PROFILE_UPDATED",
            payload=data.model_dump(),
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(profile)
        return profile

    async def list_roles(self, principal_id: UUID) -> list[str]:
        return list(
            await self.session.scalars(
                select(WorkspaceMembership.role)
                .where(WorkspaceMembership.principal_id == principal_id)
                .order_by(WorkspaceMembership.role)
            )
        )

    async def _workspace_read(self, workspace: Workspace) -> WorkspaceRead:
        account_ids = list(
            await self.session.scalars(
                select(Principal.account_id)
                .join(WorkspaceApprover, WorkspaceApprover.principal_id == Principal.id)
                .where(
                    WorkspaceApprover.workspace_id == workspace.id,
                    Principal.account_id.is_not(None),
                )
                .order_by(Principal.name)
            )
        )
        return WorkspaceRead(
            id=workspace.id,
            slug=workspace.slug,
            name=workspace.name,
            status=workspace.status,
            default_approver_account_ids=[item for item in account_ids if item is not None],
        )

    async def _attach_account(
        self, workspace_id: UUID, account_id: UUID, roles: set[str]
    ) -> Principal:
        account = await self.session.scalar(
            select(UserAccount).where(
                UserAccount.id == account_id,
                UserAccount.status == AccountStatus.ACTIVE,
            )
        )
        if account is None:
            raise NotFoundError("Active user account was not found")
        principal = await self.session.scalar(
            select(Principal).where(
                Principal.workspace_id == workspace_id,
                Principal.account_id == account_id,
            )
        )
        if principal is None:
            slug = account.username
            slug_taken = await self.session.scalar(
                select(Principal.id).where(
                    Principal.workspace_id == workspace_id, Principal.slug == slug
                )
            )
            if slug_taken is not None:
                slug = f"user_{account.id.hex[:12]}"
            principal = Principal(
                workspace_id=workspace_id,
                account_id=account.id,
                slug=slug,
                name=account.display_name,
                description="Praxis user account",
                kind=PrincipalKind.USER,
                status=PrincipalStatus.ACTIVE,
                approver_mode=ApproverMode.INHERIT,
            )
            self.session.add(principal)
            await self.session.flush()
        existing_roles = set(await self.list_roles(principal.id))
        self.session.add_all(
            WorkspaceMembership(
                workspace_id=workspace_id,
                principal_id=principal.id,
                role=role,
            )
            for role in sorted(roles - existing_roles)
        )
        return principal

    async def _assign_agent_approvers(
        self,
        agent: Principal,
        mode: ApproverMode,
        account_ids: list[UUID],
    ) -> None:
        if mode is ApproverMode.OVERRIDE and not account_ids:
            raise ConflictError("Override approval mode requires at least one approver")
        agent.approver_mode = mode
        await self.session.execute(
            delete(AgentApprover).where(AgentApprover.agent_id == agent.id)
        )
        for account_id in dict.fromkeys(account_ids):
            principal = await self._attach_account(
                agent.workspace_id, account_id, {"approval_reviewer"}
            )
            self.session.add(AgentApprover(agent_id=agent.id, principal_id=principal.id))

    def _new_principal(
        self,
        *,
        workspace_id: UUID,
        slug: str,
        name: str,
        description: str,
        kind: PrincipalKind,
        roles: list[str],
    ) -> tuple[Principal, list[str]]:
        normalized_roles = self._normalize_roles(roles)
        principal = Principal(
            workspace_id=workspace_id,
            slug=slug,
            name=name,
            description=description,
            kind=kind,
            status=PrincipalStatus.ACTIVE,
        )
        principal.memberships = [
            WorkspaceMembership(workspace_id=workspace_id, role=role) for role in normalized_roles
        ]
        self.session.add(principal)
        return principal, normalized_roles

    @staticmethod
    def _normalize_roles(roles: list[str]) -> list[str]:
        normalized = sorted({role.strip() for role in roles if role.strip()})
        if not normalized:
            raise ConflictError("At least one non-empty role is required")
        return normalized

    @staticmethod
    def _ensure_agent_mutable(agent: Principal) -> None:
        if agent.status is PrincipalStatus.ARCHIVED:
            raise ConflictError("Archived agents are immutable")

    async def _principal_read(self, principal: Principal, roles: list[str]) -> PrincipalRead:
        approver_account_ids: list[UUID] = []
        if principal.kind is PrincipalKind.AGENT:
            approver_account_ids = [
                item
                for item in await self.session.scalars(
                    select(Principal.account_id)
                    .join(AgentApprover, AgentApprover.principal_id == Principal.id)
                    .where(
                        AgentApprover.agent_id == principal.id,
                        Principal.account_id.is_not(None),
                    )
                    .order_by(Principal.name)
                )
                if item is not None
            ]
        return PrincipalRead(
            id=principal.id,
            workspace_id=principal.workspace_id,
            slug=principal.slug,
            name=principal.name,
            description=principal.description,
            kind=principal.kind,
            status=principal.status,
            roles=roles,
            account_id=principal.account_id,
            approver_mode=principal.approver_mode,
            approver_account_ids=approver_account_ids,
        )
