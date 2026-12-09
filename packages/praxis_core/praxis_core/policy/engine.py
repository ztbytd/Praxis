from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from praxis_core.domain import PolicyEffect, RiskLevel


class SubjectSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[str] = Field(default_factory=list)
    principal_ids: list[UUID] = Field(default_factory=list)


class ResourceSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_ids: list[UUID] = Field(default_factory=list)
    risk_levels: list[RiskLevel] = Field(default_factory=list)


class ConditionSelector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environments: list[str] = Field(default_factory=list)


class PolicyCandidate(BaseModel):
    version_id: UUID
    effect: PolicyEffect
    priority: int
    subjects: SubjectSelector = Field(default_factory=SubjectSelector)
    resources: ResourceSelector = Field(default_factory=ResourceSelector)
    conditions: ConditionSelector = Field(default_factory=ConditionSelector)


class EvaluationContext(BaseModel):
    principal_id: UUID
    roles: set[str]
    tool_id: UUID
    risk_level: RiskLevel
    environment: str


class Decision(BaseModel):
    outcome: PolicyEffect
    reason_code: str
    matched_policy_version_ids: list[UUID]


class PolicyEngine:
    _effect_rank = {
        PolicyEffect.ALLOW: 1,
        PolicyEffect.REQUIRE_APPROVAL: 2,
        PolicyEffect.DENY: 3,
    }

    def evaluate(self, context: EvaluationContext, candidates: list[PolicyCandidate]) -> Decision:
        if context.risk_level is RiskLevel.R3:
            return Decision(
                outcome=PolicyEffect.DENY,
                reason_code="RISK_R3_BLOCKED",
                matched_policy_version_ids=[],
            )

        matched = [candidate for candidate in candidates if self._matches(candidate, context)]
        if not matched:
            return Decision(
                outcome=PolicyEffect.DENY,
                reason_code="NO_MATCHING_POLICY",
                matched_policy_version_ids=[],
            )

        highest_priority = max(candidate.priority for candidate in matched)
        winners = [candidate for candidate in matched if candidate.priority == highest_priority]
        selected = max(winners, key=lambda candidate: self._effect_rank[candidate.effect])
        matched_ids = [candidate.version_id for candidate in winners]

        if selected.effect is PolicyEffect.DENY:
            reason_code = "POLICY_DENY"
            outcome = PolicyEffect.DENY
        elif selected.effect is PolicyEffect.REQUIRE_APPROVAL:
            reason_code = "POLICY_APPROVAL_REQUIRED"
            outcome = PolicyEffect.REQUIRE_APPROVAL
        elif context.risk_level is RiskLevel.R2:
            reason_code = "RISK_R2_APPROVAL_REQUIRED"
            outcome = PolicyEffect.REQUIRE_APPROVAL
        else:
            reason_code = "POLICY_ALLOW"
            outcome = PolicyEffect.ALLOW

        return Decision(
            outcome=outcome,
            reason_code=reason_code,
            matched_policy_version_ids=matched_ids,
        )

    @staticmethod
    def _matches(candidate: PolicyCandidate, context: EvaluationContext) -> bool:
        subjects = candidate.subjects
        if subjects.principal_ids and context.principal_id not in subjects.principal_ids:
            return False
        if subjects.roles and not context.roles.intersection(subjects.roles):
            return False

        resources = candidate.resources
        if resources.tool_ids and context.tool_id not in resources.tool_ids:
            return False
        if resources.risk_levels and context.risk_level not in resources.risk_levels:
            return False

        environments = candidate.conditions.environments
        return not environments or context.environment in environments
