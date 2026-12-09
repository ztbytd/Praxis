from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.audit import AuditService
from praxis_core.domain import (
    AdapterType,
    RecoveryType,
    RiskLevel,
    ToolStatus,
    ToolVersionStatus,
)
from praxis_core.errors import ConflictError, DomainValidationError, NotFoundError
from praxis_core.models import Tool, ToolCall, ToolVersion
from praxis_core.registry.validation import (
    validate_adapter_config,
    validate_json_schema,
    validate_sensitive_fields,
)
from praxis_core.schemas.registry import ToolCreate, ToolVersionCreate
from praxis_core.services.identity import IdentityService


class ToolRegistryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_tool(self, data: ToolCreate) -> Tool:
        await IdentityService(self.session).require_workspace(data.workspace_id)
        tool = Tool(
            workspace_id=data.workspace_id,
            slug=data.slug,
            name=data.name,
            description=data.description,
            status=ToolStatus.DRAFT,
        )
        self.session.add(tool)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Tool slug already exists in this workspace") from exc
        await self.session.refresh(tool)
        return tool

    async def list_tools(self, workspace_id: UUID) -> list[Tool]:
        await IdentityService(self.session).require_workspace(workspace_id)
        result = await self.session.scalars(
            select(Tool).where(Tool.workspace_id == workspace_id).order_by(Tool.name)
        )
        return list(result)

    async def create_version(
        self, workspace_id: UUID, tool_id: UUID, data: ToolVersionCreate
    ) -> ToolVersion:
        tool = await self._require_tool(workspace_id, tool_id)
        if tool.status is ToolStatus.DISABLED:
            raise ConflictError("Disabled tools cannot receive new versions")
        validate_json_schema(data.input_schema, field_name="input_schema", require_object=True)
        if data.output_schema is not None:
            validate_json_schema(data.output_schema, field_name="output_schema")
        validate_adapter_config(data.adapter_type, data.adapter_config)
        validate_sensitive_fields(data.input_schema, data.sensitive_fields)
        if data.recovery_type is RecoveryType.COMPENSATABLE:
            if data.compensation_config is None:
                raise DomainValidationError(
                    "COMPENSATABLE tool versions require compensation_config"
                )
            if data.compensation_config.tool_id == tool.id:
                raise DomainValidationError("A tool cannot compensate itself")
            await self._require_tool(workspace_id, data.compensation_config.tool_id)
        elif data.compensation_config is not None:
            raise DomainValidationError(
                "compensation_config is only valid for COMPENSATABLE tool versions"
            )
        if (
            data.recovery_type is RecoveryType.TRANSACTIONAL
            and data.adapter_type is not AdapterType.DATABASE
        ):
            raise DomainValidationError(
                "TRANSACTIONAL recovery requires the DATABASE adapter"
            )
        if (
            data.adapter_type is AdapterType.DATABASE
            and data.recovery_type is not RecoveryType.TRANSACTIONAL
        ):
            raise DomainValidationError(
                "DATABASE adapter versions must use TRANSACTIONAL recovery"
            )
        if data.recovery_type is RecoveryType.IRREVERSIBLE and data.risk_level not in {
            RiskLevel.R2,
            RiskLevel.R3,
        }:
            raise DomainValidationError("IRREVERSIBLE tool versions must be R2 or R3")

        latest = await self.session.scalar(
            select(func.max(ToolVersion.version)).where(ToolVersion.tool_id == tool.id)
        )
        version = ToolVersion(
            tool_id=tool.id,
            version=(latest or 0) + 1,
            status=ToolVersionStatus.DRAFT,
            input_schema=data.input_schema,
            output_schema=data.output_schema,
            adapter_type=data.adapter_type,
            adapter_config=data.adapter_config,
            risk_level=data.risk_level,
            recovery_type=data.recovery_type,
            compensation_config=(
                None
                if data.compensation_config is None
                else data.compensation_config.model_dump(mode="json")
            ),
            sensitive_fields=data.sensitive_fields,
        )
        self.session.add(version)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("A concurrent tool version was created; retry the request") from exc
        await self.session.refresh(version)
        return version

    async def list_versions(self, workspace_id: UUID, tool_id: UUID) -> list[ToolVersion]:
        tool = await self._require_tool(workspace_id, tool_id)
        versions = await self.session.scalars(
            select(ToolVersion)
            .where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.status != ToolVersionStatus.DISCARDED,
            )
            .order_by(ToolVersion.version.desc())
        )
        return list(versions)

    async def publish_version(
        self, workspace_id: UUID, tool_id: UUID, version_number: int
    ) -> ToolVersion:
        tool = await self._require_tool(workspace_id, tool_id)
        if tool.status is ToolStatus.DISABLED:
            raise ConflictError("Disabled tools cannot publish versions")
        version = await self.session.scalar(
            select(ToolVersion).where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.version == version_number,
            )
        )
        if version is None:
            raise NotFoundError("Tool version was not found")
        if version.status is ToolVersionStatus.PUBLISHED:
            return version
        if version.status is ToolVersionStatus.DISCARDED:
            raise ConflictError("Discarded tool versions cannot be published")

        version.status = ToolVersionStatus.PUBLISHED
        tool.status = ToolStatus.ACTIVE
        await self.session.commit()
        await self.session.refresh(version)
        return version

    async def discard_draft_version(
        self, workspace_id: UUID, tool_id: UUID, version_number: int
    ) -> ToolVersion:
        tool = await self._require_tool(workspace_id, tool_id)
        version = await self.session.scalar(
            select(ToolVersion).where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.version == version_number,
            )
        )
        if version is None or version.status is ToolVersionStatus.DISCARDED:
            raise NotFoundError("Tool version was not found")
        if version.status is not ToolVersionStatus.DRAFT:
            raise ConflictError("Published tool versions cannot be deleted")

        call_id = await self.session.scalar(
            select(ToolCall.id).where(ToolCall.tool_version_id == version.id).limit(1)
        )
        compensation_configs = await self.session.scalars(
            select(ToolVersion.compensation_config)
            .join(Tool, Tool.id == ToolVersion.tool_id)
            .where(
                Tool.workspace_id == workspace_id,
                ToolVersion.status != ToolVersionStatus.DISCARDED,
                ToolVersion.compensation_config.is_not(None),
            )
        )
        is_compensation_target = any(
            str(config.get("tool_id")) == str(tool.id)
            and config.get("tool_version") == version.version
            for config in compensation_configs
            if isinstance(config, dict)
        )
        if call_id is not None or is_compensation_target:
            raise ConflictError("Referenced tool versions cannot be deleted")

        version.status = ToolVersionStatus.DISCARDED
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=tool.id,
            event_type="TOOL_VERSION_DRAFT_DISCARDED",
            payload={"slug": tool.slug, "version": version.version},
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(version)
        return version

    async def delete_draft(self, workspace_id: UUID, tool_id: UUID) -> Tool:
        tool = await self._require_tool(workspace_id, tool_id)
        if tool.status is not ToolStatus.DRAFT:
            raise ConflictError("Only draft tools can be permanently deleted")

        published_version_id = await self.session.scalar(
            select(ToolVersion.id)
            .where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.status == ToolVersionStatus.PUBLISHED,
            )
            .limit(1)
        )
        call_id = await self.session.scalar(
            select(ToolCall.id).where(ToolCall.tool_id == tool.id).limit(1)
        )
        compensation_configs = await self.session.scalars(
            select(ToolVersion.compensation_config)
            .join(Tool, Tool.id == ToolVersion.tool_id)
            .where(
                Tool.workspace_id == workspace_id,
                ToolVersion.status != ToolVersionStatus.DISCARDED,
                ToolVersion.compensation_config.is_not(None),
            )
        )
        is_compensation_target = any(
            str(config.get("tool_id")) == str(tool.id)
            for config in compensation_configs
            if isinstance(config, dict)
        )
        if published_version_id is not None or call_id is not None or is_compensation_target:
            raise ConflictError("Referenced or previously used tools cannot be deleted")

        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=tool.id,
            event_type="TOOL_DRAFT_DELETED",
            payload={"slug": tool.slug, "name": tool.name},
            actor_principal_id=None,
        )
        await self.session.delete(tool)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("Referenced tools cannot be deleted") from exc
        return tool

    async def disable_tool(self, workspace_id: UUID, tool_id: UUID) -> Tool:
        tool = await self._require_tool(workspace_id, tool_id)
        if tool.status is ToolStatus.DRAFT:
            raise ConflictError("Draft tools should be deleted instead of disabled")
        if tool.status is ToolStatus.DISABLED:
            return tool
        tool.status = ToolStatus.DISABLED
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=tool.id,
            event_type="TOOL_DISABLED",
            payload={"slug": tool.slug},
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(tool)
        return tool

    async def enable_tool(self, workspace_id: UUID, tool_id: UUID) -> Tool:
        tool = await self._require_tool(workspace_id, tool_id)
        if tool.status is ToolStatus.ACTIVE:
            return tool
        published_version_id = await self.session.scalar(
            select(ToolVersion.id)
            .where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.status == ToolVersionStatus.PUBLISHED,
            )
            .limit(1)
        )
        if published_version_id is None:
            raise ConflictError("Tools without a published version cannot be enabled")
        tool.status = ToolStatus.ACTIVE
        await AuditService(self.session).append(
            workspace_id=workspace_id,
            aggregate_id=tool.id,
            event_type="TOOL_ENABLED",
            payload={"slug": tool.slug},
            actor_principal_id=None,
        )
        await self.session.commit()
        await self.session.refresh(tool)
        return tool

    async def _require_tool(self, workspace_id: UUID, tool_id: UUID) -> Tool:
        tool = await self.session.scalar(
            select(Tool).where(Tool.id == tool_id, Tool.workspace_id == workspace_id)
        )
        if tool is None:
            raise NotFoundError("Tool was not found in this workspace")
        return tool
