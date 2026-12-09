from uuid import uuid4

import pytest

from praxis_core.domain import PolicyEffect, RiskLevel
from praxis_core.policy import EvaluationContext, PolicyCandidate, PolicyEngine


@pytest.fixture
def context() -> EvaluationContext:
    return EvaluationContext(
        principal_id=uuid4(),
        roles={"agent_operator"},
        tool_id=uuid4(),
        risk_level=RiskLevel.R0,
        environment="development",
    )


def candidate(
    effect: PolicyEffect,
    context: EvaluationContext,
    *,
    priority: int = 100,
) -> PolicyCandidate:
    return PolicyCandidate(
        version_id=uuid4(),
        effect=effect,
        priority=priority,
        subjects={"roles": ["agent_operator"]},
        resources={"tool_ids": [context.tool_id]},
        conditions={"environments": ["development"]},
    )


def test_default_deny_when_no_policy_matches(context: EvaluationContext) -> None:
    decision = PolicyEngine().evaluate(context, [])

    assert decision.outcome is PolicyEffect.DENY
    assert decision.reason_code == "NO_MATCHING_POLICY"


def test_deny_wins_a_same_priority_conflict(context: EvaluationContext) -> None:
    policies = [
        candidate(PolicyEffect.ALLOW, context),
        candidate(PolicyEffect.REQUIRE_APPROVAL, context),
        candidate(PolicyEffect.DENY, context),
    ]

    decision = PolicyEngine().evaluate(context, policies)

    assert decision.outcome is PolicyEffect.DENY
    assert decision.reason_code == "POLICY_DENY"
    assert set(decision.matched_policy_version_ids) == {policy.version_id for policy in policies}


def test_higher_priority_policy_is_selected(context: EvaluationContext) -> None:
    policies = [
        candidate(PolicyEffect.DENY, context, priority=10),
        candidate(PolicyEffect.ALLOW, context, priority=20),
    ]

    decision = PolicyEngine().evaluate(context, policies)

    assert decision.outcome is PolicyEffect.ALLOW
    assert decision.reason_code == "POLICY_ALLOW"


def test_r2_is_upgraded_to_approval(context: EvaluationContext) -> None:
    context.risk_level = RiskLevel.R2

    decision = PolicyEngine().evaluate(context, [candidate(PolicyEffect.ALLOW, context)])

    assert decision.outcome is PolicyEffect.REQUIRE_APPROVAL
    assert decision.reason_code == "RISK_R2_APPROVAL_REQUIRED"


def test_r3_is_always_blocked(context: EvaluationContext) -> None:
    context.risk_level = RiskLevel.R3

    decision = PolicyEngine().evaluate(context, [candidate(PolicyEffect.ALLOW, context)])

    assert decision.outcome is PolicyEffect.DENY
    assert decision.reason_code == "RISK_R3_BLOCKED"
