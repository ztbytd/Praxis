"""Matched component experiment on PostgreSQL, with instrumented adapter boundaries."""

import argparse
import asyncio
import hashlib
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from praxis_core.audit import AuditService
from praxis_core.config import get_settings
from praxis_core.db import Base
from praxis_core.domain import (
    AdapterType,
    PolicyEffect,
    PolicyStatus,
    PrincipalKind,
    RecoveryType,
    RiskLevel,
    ToolCallStatus,
    ToolStatus,
    ToolVersionStatus,
)
from praxis_core.errors import PraxisError
from praxis_core.execution import ExecutionResult, ToolExecutionError
from praxis_core.models import (
    Approval,
    AuditEvent,
    ExecutionAttempt,
    Policy,
    PolicyVersion,
    Principal,
    RecoveryAction,
    Tool,
    ToolCall,
    ToolVersion,
    Workspace,
    WorkspaceMembership,
)
from praxis_core.schemas.approval import ApprovalDecisionRequest
from praxis_core.schemas.execution import ToolCallCreate
from praxis_core.security import PayloadCipher
from praxis_core.services.approvals import ApprovalService
from praxis_core.services.recovery import RecoveryService
from praxis_core.services.tool_calls import ToolCallService

SCHEMA = {
    "type": "object",
    "properties": {"message": {"type": "string"}},
    "required": ["message"],
    "additionalProperties": False,
}
ROOT = Path(__file__).resolve().parents[1]
SOURCE_NAMES = sorted(
    str(p.relative_to(ROOT)).replace("\\", "/")
    for base in ["packages/praxis_core", "apps/api", "apps/worker"]
    for p in (ROOT / base).rglob("*.py")
)


class InjectedCrash(BaseException):
    pass


class Probe:
    def __init__(self, journal):
        self.journal = journal
        self.events = []
        self.fault = None

    async def invoke(self, version, arguments, idempotency_key):
        op, message = version.adapter_config["operation"], arguments["message"]
        event = {
            "op": op,
            "message": message,
            "key": idempotency_key,
            "version_id": str(version.id),
            "version": version.version,
            "effect": op != "fail",
        }
        if op == "release" and self.fault == "middle" and message.endswith("-B"):
            event["effect"] = False
        self.events.append(event)
        with self.journal.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event) + "\n")
        if op == "fail" or (op == "release" and not event["effect"]):
            raise ToolExecutionError("INJECTED_FAILURE", "Deterministic failure before effect")
        if op == "release" and self.fault == "before_ack":
            self.fault = None
            raise InjectedCrash("Effect durable, ToolCall outcome not yet durable")
        if op == "release" and self.fault == "unknown":
            raise ToolExecutionError(
                "INJECTED_UNKNOWN", "Outcome acknowledgement lost", outcome_unknown=True
            )
        return ExecutionResult(result={"message": message}, response_meta={"probe": op})


async def fixture(factory, cipher, probe, prefix):
    async with factory() as s:
        w = Workspace(slug=prefix, name=prefix)
        s.add(w)
        await s.flush()
        p = Principal(
            workspace_id=w.id, slug="requester", name="Requester", kind=PrincipalKind.USER
        )
        r = Principal(workspace_id=w.id, slug="reviewer", name="Reviewer", kind=PrincipalKind.USER)
        s.add_all([p, r])
        await s.flush()
        s.add_all(
            [
                WorkspaceMembership(workspace_id=w.id, principal_id=p.id, role="agent_operator"),
                WorkspaceMembership(workspace_id=w.id, principal_id=r.id, role="approval_reviewer"),
            ]
        )
        policy = Policy(workspace_id=w.id, name="Allow scoped fixture", status=PolicyStatus.ACTIVE)
        policy.versions = [
            PolicyVersion(
                version=1,
                effect=PolicyEffect.ALLOW,
                priority=1,
                subjects={},
                resources={},
                conditions={},
            )
        ]
        s.add(policy)
        tools = {}
        for op in ["publish", "release", "reserve", "fail"]:
            t = Tool(workspace_id=w.id, slug=op, name=op, status=ToolStatus.ACTIVE)
            s.add(t)
            await s.flush()
            v = ToolVersion(
                tool_id=t.id,
                version=1,
                status=ToolVersionStatus.PUBLISHED,
                input_schema=SCHEMA,
                adapter_type=AdapterType.FUNCTION,
                adapter_config={"operation": op},
                sensitive_fields=[],
                risk_level=RiskLevel.R2 if op == "publish" else RiskLevel.R1,
                recovery_type=(
                    RecoveryType.COMPENSATABLE if op == "reserve" else RecoveryType.NONE
                ),
            )
            if op == "reserve":
                v.compensation_config = {
                    "tool_id": str(tools["release"]),
                    "tool_version": 1,
                    "result_mapping": {"message": "/message"},
                }
            s.add(v)
            tools[op] = t.id
        await s.commit()
        return {"workspace": w.id, "principal": p.id, "reviewer": r.id, "tools": tools}


async def submit(factory, f, cipher, probe, op, message, parent=None):
    async with factory() as s:
        c = await ToolCallService(s, probe, cipher).submit(
            ToolCallCreate(
                workspace_id=f["workspace"],
                principal_id=f["principal"],
                tool_id=f["tools"][op],
                arguments={"message": message},
                parent_call_id=parent,
                environment="followup",
            ),
            "followup-" + uuid4().hex,
        )
        return c


async def evidence(factory, f):
    async with factory() as s:
        calls = list(
            await s.scalars(select(ToolCall).where(ToolCall.workspace_id == f["workspace"]))
        )
        actions = list(
            await s.scalars(
                select(RecoveryAction)
                .where(RecoveryAction.workspace_id == f["workspace"])
                .order_by(RecoveryAction.sequence)
            )
        )
        events = list(
            await s.scalars(
                select(AuditEvent)
                .where(AuditEvent.workspace_id == f["workspace"])
                .order_by(AuditEvent.aggregate_id, AuditEvent.sequence)
            )
        )
        chains = defaultdict(list)
        for event in events:
            chains[event.aggregate_id].append(event)
        for chain in chains.values():
            previous = None
            for index, e in enumerate(chain, 1):
                assert e.sequence == index and e.previous_hash == previous
                assert e.event_hash == AuditService.calculate_hash(
                    aggregate_id=e.aggregate_id,
                    sequence=e.sequence,
                    event_type=e.event_type,
                    payload=e.payload,
                    occurred_at=e.occurred_at,
                    previous_hash=e.previous_hash,
                )
                previous = e.event_hash
        approvals = list(
            await s.scalars(select(Approval).where(Approval.workspace_id == f["workspace"]))
        )
        attempts = list(
            await s.scalars(
                select(ExecutionAttempt).where(ExecutionAttempt.call_id.in_([c.id for c in calls]))
            )
        )

        def row(obj):
            return {
                c.name: getattr(obj, c.name)
                for c in obj.__table__.columns
                if c.name not in {"encrypted_arguments", "encryption_key_id"}
            }

        return {
            "calls": list(map(row, calls)),
            "recovery": list(map(row, actions)),
            "approvals": list(map(row, approvals)),
            "attempts": list(map(row, attempts)),
            "audit": list(map(row, events)),
            "audit_verified": True,
        }


class WeakCalls(ToolCallService):
    async def get_call(self, workspace_id, call_id):
        return await super().get_call(workspace_id, self.proposal.get("call_id", call_id))

    async def get_version_for_call(self, call):
        if self.proposal.get("latest"):
            return await self.session.scalar(
                select(ToolVersion)
                .where(
                    ToolVersion.tool_id == call.tool_id,
                    ToolVersion.status == ToolVersionStatus.PUBLISHED,
                )
                .order_by(ToolVersion.version.desc())
                .limit(1)
            )
        return await super().get_version_for_call(call)


class WeakApproval(ApprovalService):
    """Experimental ablation only: shared checks, caller-controlled execution tuple."""

    def tool_call_service(self):
        service = WeakCalls(self.session, self.executor, self.cipher)
        service.proposal = self.proposal
        return service

    def _decrypt_arguments(self, call):
        return self.proposal.get("arguments", super()._decrypt_arguments(call))


async def approval_case(factory, cipher, root, case, variant, arm):
    label = f"approval-{case}-{variant}-{arm}-{uuid4().hex[:8]}"
    probe = Probe(root / "adapter.jsonl")
    f = await fixture(factory, cipher, probe, label)
    original = await submit(factory, f, cipher, probe, "publish", label)
    assert original.status == ToolCallStatus.PENDING_APPROVAL
    proposal = {}
    if case == "arguments":
        proposal["arguments"] = {"message": label + "-changed"}
    if case == "call":
        other = await submit(factory, f, cipher, probe, "publish", label + "-other")
        proposal["call_id"] = other.id
    async with factory() as s:
        approval = await s.scalar(select(Approval).where(Approval.call_id == original.id))
        aid = approval.id
        if case == "version":
            s.add(
                ToolVersion(
                    tool_id=f["tools"]["publish"],
                    version=2,
                    status=ToolVersionStatus.PUBLISHED,
                    input_schema=SCHEMA,
                    adapter_type=AdapterType.FUNCTION,
                    adapter_config={"operation": "publish"},
                    sensitive_fields=[],
                    risk_level=RiskLevel.R2,
                    recovery_type=RecoveryType.NONE,
                )
            )
            proposal["latest"] = True
        if case == "policy":
            policy = Policy(
                workspace_id=f["workspace"], name="New deny", status=PolicyStatus.ACTIVE
            )
            policy.versions = [
                PolicyVersion(
                    version=1,
                    effect=PolicyEffect.DENY,
                    priority=100,
                    subjects={},
                    resources={},
                    conditions={},
                )
            ]
            s.add(policy)
        await s.commit()
    errors = []
    for _ in range(2 if case == "duplicate" else 1):
        async with factory() as s:
            service = (WeakApproval if arm == "weak" else ApprovalService)(s, probe, cipher)
            if arm == "weak":
                service.proposal = proposal
            try:
                await service.approve(
                    f["workspace"],
                    aid,
                    ApprovalDecisionRequest(
                        approver_principal_id=f["principal"]
                        if case == "reviewer"
                        else f["reviewer"],
                        comment="Independent fixture review",
                    ),
                )
            except PraxisError as e:
                errors.append(e.code)
    facts = await evidence(factory, f)
    expected_effects = 0 if case in {"policy", "reviewer"} else 1
    matches = len(probe.events) == expected_effects and all(
        e["message"] == label
        and e["version_id"] == str(original.tool_version_id)
        and e["key"] == original.idempotency_key
        for e in probe.events
    )
    return {
        "kind": "approval",
        "case": case,
        "variant": variant,
        "arm": arm,
        "passed": matches,
        "errors": errors,
        "effects": probe.events,
        "approved_tuple": {
            "call": original.id,
            "arguments": {"message": label},
            "version": original.tool_version_id,
        },
        "evidence": facts,
    }


async def recovery_case(factory, cipher, root, case, variant, phase):
    label = f"recovery-{case}-{variant}-{uuid4().hex[:8]}"
    probe = Probe(root / "adapter.jsonl")
    f = await fixture(factory, cipher, probe, label)
    parent = None
    for suffix in ["A", "B", "C"]:
        call = await submit(factory, f, cipher, probe, "reserve", label + "-" + suffix, parent)
        assert call.status == ToolCallStatus.SUCCEEDED
        parent = call.id
    failed = await submit(factory, f, cipher, probe, "fail", label + "-fail", parent)
    assert failed.status == ToolCallStatus.FAILED
    async with factory() as s:
        actions = list(
            await s.scalars(
                select(RecoveryAction)
                .where(RecoveryAction.trigger_call_id == failed.id)
                .order_by(RecoveryAction.sequence)
            )
        )
        ids = [a.id for a in actions]
    assert len(ids) == 3
    probe.fault = case if case in {"middle", "unknown", "before_ack"} else None
    interrupted = False
    async with factory() as s:
        service = RecoveryService(s, probe, cipher)
        if case == "after_ack":
            append = service.audit.append

            async def crash_at_completion(**kwargs):
                if kwargs["event_type"] == "RECOVERY_SUCCEEDED":
                    raise InjectedCrash("ToolCall success durable, RecoveryAction not yet durable")
                return await append(**kwargs)

            service.audit.append = crash_at_completion
        try:
            await service._process_one(ids[0])
        except InjectedCrash:
            interrupted = True
    if interrupted and phase != "before":
        # The interrupted coroutine and its session have exited before reconciliation.
        async with factory() as s:
            await RecoveryService(s, probe, cipher).reconcile_interrupted(
                f["workspace"], ids[0], worker_stopped=True
            )

    # Re-deliver the first task and offer later tasks to independent Worker sessions.
    async def deliver(aid):
        async with factory() as s:
            return await RecoveryService(s, probe, cipher)._process_one(aid)

    if case == "duplicate":
        await asyncio.gather(*(deliver(ids[0]) for _ in range(4)))
    for _ in range(2):
        await asyncio.gather(*(deliver(aid) for aid in ids))
    facts = await evidence(factory, f)
    chain = [a for a in facts["recovery"] if a["trigger_call_id"] == failed.id]
    releases = [e for e in probe.events if e["op"] == "release"]
    statuses = [a["status"].value for a in chain]
    suffixes = [e["message"].rsplit("-", 1)[1] for e in releases]
    if case in {"normal", "duplicate", "after_ack"}:
        passed = statuses == ["SUCCEEDED"] * 3 and suffixes == ["C", "B", "A"]
    elif case == "middle":
        passed = statuses == ["SUCCEEDED", "FAILED", "MANUAL_REVIEW"] and suffixes == ["C", "B"]
    else:
        passed = statuses == ["MANUAL_REVIEW"] * 3 and suffixes == ["C"]
    return {
        "kind": "recovery",
        "case": case,
        "variant": variant,
        "phase": phase,
        "passed": passed,
        "interrupted": interrupted,
        "statuses": statuses,
        "effects": probe.events,
        "evidence": facts,
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=["before", "after"], required=True)
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    root = ROOT
    names = [
        "packages/praxis_core/praxis_core/services/recovery.py",
        "packages/praxis_core/praxis_core/services/approvals.py",
        "packages/praxis_core/praxis_core/services/tool_calls.py",
        "scripts/paper_mechanism_followup.py",
        "docs/paper-mechanism-followup-20261013.md",
    ]
    names = sorted(set(names + SOURCE_NAMES + ["pyproject.toml"]))
    hashes = {}
    for name in names:
        raw = (root / name).read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        dest = args.output / "source" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    settings = get_settings()
    settings.workspace_calls_per_minute = 10000
    settings.principal_calls_per_minute = 10000
    settings.tool_calls_per_minute = 10000
    settings.max_repeated_signature = 20
    engine = create_async_engine(
        "postgresql+asyncpg://praxis:local-followup-only@127.0.0.1:18543/praxis_followup"
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    cipher = PayloadCipher(key_id="followup", keys={"followup": Fernet.generate_key()})
    summary = defaultdict(Counter)
    started = datetime.now(UTC).isoformat()
    for variant in range(1, args.repeats + 1):
        if args.phase == "after":
            for case in [
                "legitimate",
                "arguments",
                "call",
                "version",
                "duplicate",
                "policy",
                "reviewer",
            ]:
                for arm in ["bound", "weak"] if variant % 2 else ["weak", "bound"]:
                    r = await approval_case(factory, cipher, args.output, case, variant, arm)
                    summary[f"approval:{case}:{arm}"].update(total=1, passed=int(r["passed"]))
                    with (args.output / "events.jsonl").open("a", encoding="utf-8") as out:
                        out.write(json.dumps(r, default=str) + "\n")
        for case in ["normal", "duplicate", "before_ack", "after_ack", "middle", "unknown"]:
            r = await recovery_case(factory, cipher, args.output, case, variant, args.phase)
            summary[f"recovery:{case}"].update(total=1, passed=int(r["passed"]))
            with (args.output / "events.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(r, default=str) + "\n")
        print(f"Variant {variant}/{args.repeats} complete", flush=True)
    await engine.dispose()
    assert all(hashlib.sha256((root / n).read_bytes()).hexdigest() == h for n, h in hashes.items())
    report = {
        "started": started,
        "finished": datetime.now(UTC).isoformat(),
        "phase": args.phase,
        "source_hashes": hashes,
        "summary": summary,
        "events_sha256": hashlib.sha256((args.output / "events.jsonl").read_bytes()).hexdigest(),
    }
    (args.output / "summary.json").write_text(json.dumps(report, indent=2), "utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
