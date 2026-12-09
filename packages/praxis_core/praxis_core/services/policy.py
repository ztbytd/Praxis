from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit import AuditService
from praxis_core.domain import (
    PolicyStatus,
    PrincipalStatus,
    ToolStatus,
    ToolVersionStatus,
)
from praxis_core.errors import ConflictError, DomainValidationError, NotFoundError
from praxis_core.models import (
    Policy,
    PolicyVersion,
    Principal,
    Tool,
    ToolVersion,
    WorkspaceMembership,
)
from praxis_core.policy import Decision, EvaluationContext, PolicyCandidate, PolicyEngine
from praxis_core.schemas.policy import PolicyCreate, PolicyRead
from praxis_core.schemas.registry import DiscoveryTool
from praxis_core.services.identity import IdentityService


class PolicyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.engine = PolicyEngine()

    async def create_policy(self, data: PolicyCreate) -> PolicyRead:
        await IdentityService(self.session).require_workspace(data.workspace_id)
        self._validate_rule(data)
        policy = Policy(
            workspace_id=data.workspace_id,
            name=data.name,
            status=PolicyStatus.ACTIVE,
        )
        version = PolicyVersion(
            version=1,
            effect=data.effect,
            priority=data.priority,
            subjects=data.subjects,
            resources=data.resources,
            conditions=data.conditions,
        )
        policy.versions = [version]
        self.session.add(policy)
        try:
            await self.session.flush()
            await AuditService(self.session).append(
                workspace_id=data.workspace_id,
                aggregate_id=policy.id,
                event_type="POLICY_CREATED",
                payload={
                    "name": data.name,
                    "effect": data.effect.value,
                    "priority": data.priority,
                    "subjects": data.subjects,
                    "resources": data.resources,
                    "conditions": data.conditions,
                    "version": 1,
                },
                actor_principal_id=None,
            )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Policy name already exists in this workspace") from exc
        await self.session.refresh(policy)
        await self.session.refresh(version)
        return self._policy_read(policy, version)

    async def list_policies(self, workspace_id: UUID) -> list[PolicyRead]:
        await IdentityService(self.session).require_workspace(workspace_id)
        policies = list(
            await self.session.scalars(
                select(Policy).where(Policy.workspace_id == workspace_id).order_by(Policy.name)
            )
        )
        reads: list[PolicyRead] = []
        for policy in policies:
            version = await self.session.scalar(
                select(PolicyVersion)
                .where(PolicyVersion.policy_id == policy.id)
                .order_by(PolicyVersion.version.desc())
                .limit(1)
            )
            if version is not None:
                reads.append(self._policy_read(policy, version))
        return reads

    async def evaluate(
        self,
        workspace_id: UUID,
        principal_id: UUID,
        tool_id: UUID,
        tool_version: int | None,
        environment: str,
    ) -> Decision:
        roles = await self._require_principal_roles(workspace_id, principal_id)
        tool, version = await self._require_published_tool_version(
            workspace_id, tool_id, tool_version
        )
        candidates = await self._active_candidates(workspace_id)
        return self.engine.evaluate(
            EvaluationContext(
                principal_id=principal_id,
                roles=roles,
                tool_id=tool.id,
                risk_level=version.risk_level,
                environment=environment,
            ),
            candidates,
        )

    async def discover(
        self, workspace_id: UUID, principal_id: UUID, environment: str
    ) -> list[DiscoveryTool]:
        await self._require_principal_roles(workspace_id, principal_id)
        tools = await self.session.scalars(
            select(Tool).where(
                Tool.workspace_id == workspace_id,
                Tool.status == ToolStatus.ACTIVE,
            )
        )
        discovered: list[DiscoveryTool] = []
        for tool in tools:
            version = await self._latest_published_version(tool.id)
            if version is None:
                continue
            decision = await self.evaluate(
                workspace_id, principal_id, tool.id, version.version, environment
            )
            if decision.outcome.value == "DENY":
                continue
            discovered.append(
                DiscoveryTool(
                    id=tool.id,
                    slug=tool.slug,
                    name=tool.name,
                    description=tool.description,
                    version=version.version,
                    input_schema=version.input_schema,
                    risk_level=version.risk_level,
                    required_action=decision.outcome,
                )
            )
        return discovered

    async def _require_principal_roles(self, workspace_id: UUID, principal_id: UUID) -> set[str]:
        principal = await self.session.scalar(
            select(Principal).where(
                Principal.id == principal_id,
                Principal.workspace_id == workspace_id,
                Principal.status == PrincipalStatus.ACTIVE,
            )
        )
        if principal is None:
            raise NotFoundError("Active principal was not found in this workspace")
        roles = await self.session.scalars(
            select(WorkspaceMembership.role).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.principal_id == principal_id,
            )
        )
        return set(roles)

    async def _require_published_tool_version(
        self, workspace_id: UUID, tool_id: UUID, version_number: int | None
    ) -> tuple[Tool, ToolVersion]:
        tool = await self.session.scalar(
            select(Tool).where(
                Tool.id == tool_id,
                Tool.workspace_id == workspace_id,
                Tool.status == ToolStatus.ACTIVE,
            )
        )
        if tool is None:
            raise NotFoundError("Active tool was not found in this workspace")
        if version_number is None:
            version = await self._latest_published_version(tool.id)
        else:
            version = await self.session.scalar(
                select(ToolVersion).where(
                    ToolVersion.tool_id == tool.id,
                    ToolVersion.version == version_number,
                    ToolVersion.status == ToolVersionStatus.PUBLISHED,
                )
            )
        if version is None:
            raise NotFoundError("Published tool version was not found")
        return tool, version

    async def _latest_published_version(self, tool_id: UUID) -> ToolVersion | None:
        version: ToolVersion | None = await self.session.scalar(
            select(ToolVersion)
            .where(
                ToolVersion.tool_id == tool_id,
                ToolVersion.status == ToolVersionStatus.PUBLISHED,
            )
            .order_by(ToolVersion.version.desc())
            .limit(1)
        )
        return version

    async def _active_candidates(self, workspace_id: UUID) -> list[PolicyCandidate]:
        versions = await self.session.scalars(
            select(PolicyVersion)
            .join(Policy)
            .where(
                Policy.workspace_id == workspace_id,
                Policy.status == PolicyStatus.ACTIVE,
            )
            .order_by(PolicyVersion.policy_id, PolicyVersion.version.desc())
        )
        latest_by_policy: dict[UUID, PolicyVersion] = {}
        for version in versions:
            latest_by_policy.setdefault(version.policy_id, version)
        return [
            PolicyCandidate(
                version_id=version.id,
                effect=version.effect,
                priority=version.priority,
                subjects=version.subjects,
                resources=version.resources,
                conditions=version.conditions,
            )
            for version in latest_by_policy.values()
        ]

    @staticmethod
    def _validate_rule(data: PolicyCreate) -> None:
        try:
            PolicyCandidate(
                version_id=UUID(int=0),
                effect=data.effect,
                priority=data.priority,
                subjects=data.subjects,
                resources=data.resources,
                conditions=data.conditions,
            )
        except ValidationError as exc:
            raise DomainValidationError(
                "Policy selectors are invalid", details={"errors": exc.errors()}
            ) from exc

    @staticmethod
    def _policy_read(policy: Policy, version: PolicyVersion) -> PolicyRead:
        return PolicyRead(
            id=policy.id,
            workspace_id=policy.workspace_id,
            name=policy.name,
            status=policy.status,
            version_id=version.id,
            version=version.version,
            effect=version.effect,
            priority=version.priority,
            subjects=version.subjects,
            resources=version.resources,
            conditions=version.conditions,
        )
