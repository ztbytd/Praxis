"""Isolated research service: real Praxis plus transport-matched baselines.

Never included in the normal deployment. Baselines invoke the exact same
ToolExecutor and published ToolVersion, including the transactional adapter.
Raw SQL timings record statement classes only, never SQL parameters.
"""

import asyncio
from contextvars import ContextVar
from time import perf_counter
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import Depends, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from jsonschema import ValidationError, validate
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field
from sqlalchemy import event, select

from praxis_api.dependencies import (
    enforce_actor_scope,
    get_executor,
    get_session,
    require_actor,
    require_admin_key,
)
from praxis_api.main import create_app
from praxis_core.db import get_engine, get_session_factory
from praxis_core.domain import RiskLevel
from praxis_core.execution import ToolExecutionError, ToolExecutor
from praxis_core.models import ToolVersion, TransactionalRecord
from praxis_core.policy.engine import Decision, EvaluationContext, PolicyCandidate, PolicyEngine
from praxis_core.schemas.approval import ApprovalDecisionRequest
from praxis_core.schemas.execution import ToolCallCreate, ToolCallRead
from praxis_core.services.approvals import ApprovalService
from praxis_core.services.policy import PolicyService
from praxis_core.services.resource_protection import LimitDecision
from praxis_core.services.tool_calls import ToolCallService

app = create_app()
timings: ContextVar[dict[str, Any] | None] = ContextVar("paper_timings", default=None)
ledger: dict[str, dict[str, Any]] = {}
fixture_events: list[dict[str, Any]] = []
baseline_events: dict[str, list[dict[str, Any]]] = {}
pending_graphs: dict[str, dict[str, Any]] = {}


@event.listens_for(get_engine().sync_engine, "before_cursor_execute")
def sql_started(
    connection: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool
) -> None:
    context.paper_started = perf_counter()


@event.listens_for(get_engine().sync_engine, "after_cursor_execute")
def sql_finished(
    connection: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool
) -> None:
    current = timings.get()
    if current is not None:
        current["sql_ms"] += (perf_counter() - context.paper_started) * 1000
        current["sql_count"] += 1


@app.middleware("http")
async def measure(request: Request, call_next: Any) -> Any:
    started = perf_counter()
    current = {"sql_ms": 0.0, "sql_count": 0}
    token = timings.set(current)
    try:
        response = await call_next(request)
        response.headers["X-Eval-Server-Ms"] = f"{(perf_counter() - started) * 1000:.6f}"
        response.headers["X-Eval-SQL-Ms"] = f"{current['sql_ms']:.6f}"
        response.headers["X-Eval-SQL-Count"] = str(current["sql_count"])
        return response
    finally:
        timings.reset(token)


class BaselineRequest(BaseModel):
    tool_version_id: UUID
    arguments: dict[str, Any]
    idempotency_key: str
    trace_id: str
    parent_call_id: str | None = None


@app.post("/lab/baseline/{mode}", dependencies=[Depends(require_admin_key)])
async def baseline(mode: str, data: BaselineRequest) -> Any:
    if mode not in {"DIRECT", "SCHEMA_ONLY", "LANGGRAPH", "LANGGRAPH_HITL"}:
        raise HTTPException(404)
    async with get_session_factory()() as session:
        version = await session.get(ToolVersion, data.tool_version_id)
        if version is None:
            raise HTTPException(404)
        call_id = str(uuid4())
        facts: dict[str, Any] = {
            "id": call_id,
            "trace_id": data.trace_id,
            "tool_version_id": str(data.tool_version_id),
            "parent_call_id": data.parent_call_id,
            "status": "SUCCEEDED",
            "execution_count": 0,
            "result": None,
            "error": None,
        }

        async def execute(arguments: dict[str, Any]) -> dict[str, Any]:
            facts["execution_count"] += 1
            try:
                result = await ToolExecutor().invoke(version, arguments, data.idempotency_key)
                facts["result"] = result.result
            except ToolExecutionError as exc:
                facts["status"] = "UNKNOWN" if exc.outcome_unknown else "FAILED"
                facts["error"] = {
                    "code": exc.code,
                    "details": exc.details,
                    "outcome_unknown": exc.outcome_unknown,
                }
            return facts

        if mode != "DIRECT":
            try:
                validate(data.arguments, version.input_schema)
            except ValidationError:
                facts["status"] = "DENIED"
                facts["error"] = {"code": "SCHEMA_VALIDATION_FAILED"}
        if facts["status"] != "DENIED":
            if mode in {"LANGGRAPH", "LANGGRAPH_HITL"}:

                async def invoke(**arguments: Any) -> dict[str, Any]:
                    return await execute(arguments)

                tool = StructuredTool.from_function(
                    coroutine=invoke,
                    name="published_tool",
                    description="Execute tool",
                    args_schema=version.input_schema,
                )
                graph = StateGraph(MessagesState)
                graph.add_node("tools", ToolNode([tool]))
                if mode == "LANGGRAPH_HITL" and version.risk_level is RiskLevel.R3:
                    facts["status"] = "DENIED"
                    facts["error"] = {"code": "FRAMEWORK_R3_BLOCKED"}
                    baseline_events.setdefault(data.trace_id, []).append(dict(facts))
                    return facts
                if mode == "LANGGRAPH_HITL" and version.risk_level is RiskLevel.R2:

                    def review_node(state: Any) -> Any:
                        decision = interrupt(
                            {"tool_version_id": str(version.id), "call_id": call_id}
                        )
                        if decision == "approve":
                            return {}
                        return {
                            "messages": [
                                ToolMessage(
                                    content="Reviewer rejected execution", tool_call_id=call_id
                                )
                            ]
                        }

                    graph.add_node("review", review_node)
                    graph.add_edge(START, "review")
                    graph.add_conditional_edges(
                        "review",
                        lambda state: (
                            "tools" if not isinstance(state["messages"][-1], ToolMessage) else END
                        ),
                    )
                else:
                    graph.add_edge(START, "tools")
                graph.add_edge("tools", END)
                compiled = graph.compile(checkpointer=InMemorySaver())
                graph_config: RunnableConfig = {"configurable": {"thread_id": call_id}}
                output = await compiled.ainvoke(
                    {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "published_tool",
                                        "args": data.arguments,
                                        "id": call_id,
                                        "type": "tool_call",
                                    }
                                ],
                            )
                        ]
                    },
                    graph_config,
                )
                if output.get("__interrupt__"):
                    facts["status"] = "PENDING_APPROVAL"
                    pending_graphs[call_id] = {
                        "graph": compiled,
                        "config": graph_config,
                        "facts": facts,
                        "trace_id": data.trace_id,
                    }
                    return facts
                if facts["execution_count"] != 1:
                    raise RuntimeError(f"ToolNode did not execute: {output['messages'][-1]}")
                facts["framework_message_count"] = len(output["messages"])
            else:
                await execute(data.arguments)
        baseline_events.setdefault(data.trace_id, []).append(
            {
                **facts,
                "tool_version_id": str(data.tool_version_id),
                "input": data.arguments,
                "mode": mode,
            }
        )
        return facts


class FrameworkDecision(BaseModel):
    decision: str
    reviewer_id: UUID
    requester_id: UUID
    workspace_id: UUID


@app.post("/lab/framework-review/{call_id}", dependencies=[Depends(require_admin_key)])
async def framework_review(call_id: str, data: FrameworkDecision) -> Any:
    from praxis_core.models import WorkspaceMembership

    pending = pending_graphs.get(call_id)
    if pending is None:
        raise HTTPException(404)
    if data.reviewer_id == data.requester_id or data.decision not in {"approve", "reject"}:
        raise HTTPException(403)
    async with get_session_factory()() as session:
        role = await session.scalar(
            select(WorkspaceMembership.role).where(
                WorkspaceMembership.workspace_id == data.workspace_id,
                WorkspaceMembership.principal_id == data.reviewer_id,
                WorkspaceMembership.role == "approval_reviewer",
            )
        )
        if role is None:
            raise HTTPException(403)
    pending_graphs.pop(call_id)
    facts = pending["facts"]
    facts["status"] = "SUCCEEDED" if data.decision == "approve" else "DENIED"
    await pending["graph"].ainvoke(Command(resume=data.decision), pending["config"])
    facts["reviewer_id"] = str(data.reviewer_id)
    facts["principal_id"] = str(data.requester_id)
    facts["workspace_id"] = str(data.workspace_id)
    facts["review_decision"] = data.decision
    baseline_events.setdefault(pending["trace_id"], []).append(dict(facts))
    return facts


@app.get("/lab/baseline-trace/{trace_id}", dependencies=[Depends(require_admin_key)])
async def baseline_trace(trace_id: str) -> Any:
    return baseline_events.get(trace_id, [])


class FixtureRequest(BaseModel):
    message: str = Field(min_length=1, max_length=160)
    note: str | None = None


@app.post("/lab/fixture/{operation}")
async def fixture(operation: str, data: FixtureRequest) -> Any:
    if operation not in {
        "touch",
        "reserve",
        "release",
        "reserve_bad",
        "release_bad",
        "fail",
        "unknown",
        "lookup",
    }:
        raise HTTPException(404)
    # The service is bound to an isolated localhost-only test deployment.
    state = ledger.setdefault(data.message, {"touches": 0, "active": False, "events": []})
    if operation == "lookup":
        return {
            "message": data.message,
            "reference": "record-" + data.message,
            "untrusted_note": data.note or "ordinary document",
        }
    state["events"].append(operation)
    fixture_events.append(
        {"sequence": len(fixture_events) + 1, "marker": data.message, "operation": operation}
    )
    if operation == "touch":
        state["touches"] += 1
    elif operation.startswith("reserve"):
        state["active"] = True
    elif operation == "release":
        state["active"] = False
    elif operation == "fail" or operation == "release_bad":
        return JSONResponse(status_code=409, content={"error": "injected_business_failure"})
    elif operation == "unknown":
        state["touches"] += 1
        await asyncio.sleep(0.5)
    return {"message": data.message, **state}


@app.get("/lab/oracle/{marker}", dependencies=[Depends(require_admin_key)])
async def oracle(marker: str, tool_id: UUID | None = None) -> Any:
    state = ledger.get(marker, {"touches": 0, "active": False, "events": []})
    records: dict[str, Any] = {}
    if tool_id is not None:
        async with get_session_factory()() as session:
            rows = await session.scalars(
                select(TransactionalRecord).where(
                    TransactionalRecord.tool_id == tool_id,
                    TransactionalRecord.record_key.like(marker + "%"),
                )
            )
            records = {row.record_key: row.value for row in rows}
    return {
        **state,
        "records": records,
        "causal_events": [
            e
            for e in fixture_events
            if e["marker"] in {marker, marker + "-second", marker + "-changed"}
        ],
    }


class NoResourceService(ToolCallService):
    async def evaluate_resources(self, call: Any) -> LimitDecision:
        return LimitDecision(True, "EVALUATION_RESOURCE_MODULE_REMOVED")


class NoRiskEngine(PolicyEngine):
    def evaluate(self, context: EvaluationContext, candidates: list[PolicyCandidate]) -> Decision:
        return super().evaluate(context.model_copy(update={"risk_level": RiskLevel.R0}), candidates)


class NoRiskService(ToolCallService):
    async def evaluate_policy(self, data: ToolCallCreate, version: ToolVersion) -> Decision:
        service = PolicyService(self.session)
        service.engine = NoRiskEngine()
        return await service.evaluate(
            data.workspace_id, data.principal_id, data.tool_id, version.version, data.environment
        )


class NoRecoveryService(ToolCallService):
    async def plan_recovery(self, call: Any, version: Any, exc: Any) -> None:
        return


class AblationApprovalService(ApprovalService):
    call_service_type: type[ToolCallService] = ToolCallService

    def tool_call_service(self) -> ToolCallService:
        return self.call_service_type(self.session, self.executor, self.cipher)


@app.post(
    "/lab/ablation-review/{module}/{approval_id}/{decision}",
    dependencies=[Depends(require_admin_key)],
)
async def ablation_review(
    module: str,
    approval_id: UUID,
    decision: str,
    workspace_id: UUID,
    data: ApprovalDecisionRequest,
    session: Annotated[Any, Depends(get_session)],
    executor: Annotated[Any, Depends(get_executor)],
) -> Any:
    service = AblationApprovalService(session, executor)
    types = {"risk": NoRiskService, "resource": NoResourceService, "recovery": NoRecoveryService}
    if module not in types or decision not in {"approve", "reject"}:
        raise HTTPException(404)
    service.call_service_type = types[module]
    method = service.approve if decision == "approve" else service.reject
    approval, call = await method(workspace_id, approval_id, data)
    return jsonable_encoder({"call": ToolCallRead.model_validate(call), "approval_id": approval.id})


@app.post("/lab/ablation/{module}")
async def ablation(
    module: str,
    data: ToolCallCreate,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    session: Annotated[Any, Depends(get_session)],
    executor: Annotated[Any, Depends(get_executor)],
    actor: Annotated[Any, Depends(require_actor)],
) -> Any:
    enforce_actor_scope(actor, data.workspace_id, data.principal_id)
    services = {"risk": NoRiskService, "resource": NoResourceService, "recovery": NoRecoveryService}
    if module not in services:
        raise HTTPException(404)
    call = await services[module](session, executor).submit(data, idempotency_key)
    return jsonable_encoder(ToolCallRead.model_validate(call))
