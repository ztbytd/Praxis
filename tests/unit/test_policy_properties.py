"""Finite state-space checks of risk dominance and order-independent merging."""

from itertools import combinations, permutations
from uuid import UUID

import pytest

from praxis_core.domain import PolicyEffect, RiskLevel
from praxis_core.policy import EvaluationContext, PolicyCandidate, PolicyEngine


@pytest.mark.parametrize("risk", list(RiskLevel))
def test_policy_subsets_and_all_orderings(risk):
    context = EvaluationContext(
        principal_id=UUID(int=1), roles={"operator"}, tool_id=UUID(int=2),
        risk_level=risk, environment="development",
    )
    candidates = [
        PolicyCandidate(version_id=UUID(int=i + 10), priority=priority, effect=effect)
        for i, (priority, effect) in enumerate(
            (priority, effect) for priority in (10, 20) for effect in PolicyEffect
        )
    ]
    irrelevant = PolicyCandidate(
        version_id=UUID(int=99), priority=100, effect=PolicyEffect.DENY,
        conditions={"environments": ["production"]},
    )
    engine = PolicyEngine()
    configurations = orderings = 0
    for size in range(7):
        for subset in combinations(candidates, size):
            configurations += 1
            effects = {
                p.effect for p in subset if p.priority == max(q.priority for q in subset)
            }
            if risk == RiskLevel.R3 or not effects or PolicyEffect.DENY in effects:
                expected = PolicyEffect.DENY
            elif risk == RiskLevel.R2 or PolicyEffect.REQUIRE_APPROVAL in effects:
                expected = PolicyEffect.REQUIRE_APPROVAL
            else:
                expected = PolicyEffect.ALLOW
            for ordered in permutations(subset):
                orderings += 1
                assert engine.evaluate(context, list(ordered)).outcome == expected
                assert engine.evaluate(context, [irrelevant, *ordered]).outcome == expected
    assert configurations == 64
    assert orderings == 1957
