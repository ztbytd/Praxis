import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from praxis_core.config import Settings, get_settings
from praxis_core.models import (
    ResourceCounter,
    ResourceLimitProfile,
    ResourceReservation,
    ToolCall,
)


@dataclass(frozen=True)
class LimitDecision:
    allowed: bool
    reason_code: str = "RESOURCE_LIMIT_OK"
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CounterRequest:
    scope_type: str
    scope_key: str
    window_key: str
    limit: int
    reason_code: str


@dataclass(frozen=True)
class ResolvedResourceLimits:
    workspace_calls_per_minute: int
    principal_calls_per_minute: int
    tool_calls_per_minute: int
    trace_call_budget: int
    max_trace_depth: int
    max_repeated_signature: int


class ResourceProtectionService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    async def evaluate(self, call: ToolCall) -> LimitDecision:
        limits = await self.resolve_limits(call.workspace_id, call.principal_id)
        calls = list(
            await self.session.scalars(
                select(ToolCall).where(
                    ToolCall.workspace_id == call.workspace_id,
                    ToolCall.trace_id == call.trace_id,
                )
            )
        )
        trace_decision = self._check_trace(call, calls, limits)
        if not trace_decision.allowed:
            return trace_decision
        try:
            return await self._reserve(call, limits)
        except SQLAlchemyError:
            await self.session.rollback()
            await self.session.refresh(call)
            return LimitDecision(
                False,
                "RESOURCE_COORDINATION_UNAVAILABLE",
                {"strategy": "database_fail_closed"},
            )

    async def resolve_limits(
        self, workspace_id: UUID, principal_id: UUID | None = None
    ) -> ResolvedResourceLimits:
        profiles = list(
            await self.session.scalars(
                select(ResourceLimitProfile).where(
                    ResourceLimitProfile.workspace_id == workspace_id,
                    ResourceLimitProfile.scope_id.in_(
                        [workspace_id] if principal_id is None else [workspace_id, principal_id]
                    ),
                )
            )
        )
        workspace = next((item for item in profiles if item.scope_type == "WORKSPACE"), None)
        principal = next((item for item in profiles if item.scope_type == "PRINCIPAL"), None)

        def inherited(field: str, default: int) -> int:
            principal_value = getattr(principal, field, None)
            if principal_value is not None:
                return int(principal_value)
            workspace_value = getattr(workspace, field, None)
            return default if workspace_value is None else int(workspace_value)

        workspace_rate = getattr(workspace, "calls_per_minute", None)
        return ResolvedResourceLimits(
            workspace_calls_per_minute=(
                self.settings.workspace_calls_per_minute
                if workspace_rate is None
                else int(workspace_rate)
            ),
            principal_calls_per_minute=inherited(
                "calls_per_minute", self.settings.principal_calls_per_minute
            ),
            tool_calls_per_minute=self.settings.tool_calls_per_minute,
            trace_call_budget=inherited("trace_call_budget", self.settings.trace_call_budget),
            max_trace_depth=inherited("max_trace_depth", self.settings.max_trace_depth),
            max_repeated_signature=inherited(
                "max_repeated_signature", self.settings.max_repeated_signature
            ),
        )

    async def _reserve(self, call: ToolCall, limits: ResolvedResourceLimits) -> LimitDecision:
        existing = await self.session.scalar(
            select(ResourceReservation).where(ResourceReservation.call_id == call.id)
        )
        if existing is not None:
            return LimitDecision(True)

        requests = self._counter_requests(call, limits)
        ordered = sorted(
            requests,
            key=lambda item: (item.scope_type, item.scope_key, item.window_key),
        )
        await self._ensure_counters(ordered)
        keys = [(r.scope_type, r.scope_key, r.window_key) for r in ordered]
        counters = list(
            await self.session.scalars(
                select(ResourceCounter)
                .where(
                    tuple_(
                        ResourceCounter.scope_type,
                        ResourceCounter.scope_key,
                        ResourceCounter.window_key,
                    ).in_(keys)
                )
                .order_by(
                    ResourceCounter.scope_type,
                    ResourceCounter.scope_key,
                    ResourceCounter.window_key,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        if len(counters) != len(ordered):
            raise RuntimeError("Resource counters were not created")
        locked = list(zip(ordered, counters, strict=True))

        for request, counter in locked:
            if counter.count >= request.limit:
                observed = counter.count
                await self.session.rollback()
                await self.session.refresh(call)
                return LimitDecision(
                    False,
                    request.reason_code,
                    {
                        "limit": request.limit,
                        "observed": observed,
                        "window": request.window_key,
                    },
                )

        reservation_details: list[dict[str, Any]] = []
        for request, counter in locked:
            counter.count += 1
            reservation_details.append(
                {
                    "scope_type": request.scope_type,
                    "scope_key": request.scope_key,
                    "window_key": request.window_key,
                }
            )
        self.session.add(ResourceReservation(call_id=call.id, counters=reservation_details))
        await self.session.commit()
        await self.session.refresh(call)
        return LimitDecision(True)

    async def _ensure_counters(self, requests: list[CounterRequest]) -> None:
        values = [
            {
                "scope_type": request.scope_type,
                "scope_key": request.scope_key,
                "window_key": request.window_key,
                "count": 0,
            }
            for request in requests
        ]
        bind = self.session.get_bind()
        statement: Any
        if bind.dialect.name == "postgresql":
            statement = postgresql_insert(ResourceCounter).values(values)
        elif bind.dialect.name == "sqlite":
            statement = sqlite_insert(ResourceCounter).values(values)
        else:
            raise RuntimeError("Resource counters require PostgreSQL or SQLite")
        await self.session.execute(
            statement.on_conflict_do_nothing(
                index_elements=["scope_type", "scope_key", "window_key"]
            )
        )

    def _counter_requests(
        self, call: ToolCall, limits: ResolvedResourceLimits
    ) -> list[CounterRequest]:
        minute = datetime.now(UTC).strftime("%Y%m%d%H%M")
        signature = hashlib.sha256(
            f"{call.trace_id}:{call.tool_id}:{call.arguments_hash}".encode()
        ).hexdigest()
        return [
            CounterRequest(
                "WORKSPACE",
                str(call.workspace_id),
                minute,
                limits.workspace_calls_per_minute,
                "WORKSPACE_RATE_LIMITED",
            ),
            CounterRequest(
                "PRINCIPAL",
                str(call.principal_id),
                minute,
                limits.principal_calls_per_minute,
                "PRINCIPAL_RATE_LIMITED",
            ),
            CounterRequest(
                "TOOL",
                str(call.tool_id),
                minute,
                limits.tool_calls_per_minute,
                "TOOL_RATE_LIMITED",
            ),
            CounterRequest(
                "TRACE",
                str(call.trace_id),
                "lifetime",
                limits.trace_call_budget,
                "TRACE_BUDGET_EXCEEDED",
            ),
            CounterRequest(
                "SIGNATURE",
                signature,
                "lifetime",
                limits.max_repeated_signature,
                "REPEATED_CALL_LIMIT",
            ),
        ]

    def _check_trace(
        self,
        call: ToolCall,
        calls: list[ToolCall],
        limits: ResolvedResourceLimits,
    ) -> LimitDecision:
        by_id: dict[UUID, ToolCall] = {item.id: item for item in calls}
        ancestor_id = call.parent_call_id
        depth = 1
        visited: set[UUID] = set()
        while ancestor_id is not None:
            if ancestor_id in visited:
                return LimitDecision(False, "TRACE_CYCLE_DETECTED")
            visited.add(ancestor_id)
            ancestor = by_id.get(ancestor_id)
            if ancestor is None:
                return LimitDecision(False, "TRACE_PARENT_UNAVAILABLE")
            depth += 1
            if depth > limits.max_trace_depth:
                return LimitDecision(
                    False,
                    "TRACE_DEPTH_EXCEEDED",
                    {"limit": limits.max_trace_depth, "observed": depth},
                )
            if ancestor.tool_id == call.tool_id and ancestor.arguments_hash == call.arguments_hash:
                return LimitDecision(
                    False,
                    "TRACE_LOOP_DETECTED",
                    {"ancestor_call_id": str(ancestor.id), "depth": depth},
                )
            ancestor_id = ancestor.parent_call_id
        return LimitDecision(True)
