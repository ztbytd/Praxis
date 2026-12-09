import pytest

from praxis_agent_sdk.tool_contracts import APPROVAL_SUBMISSION_GUIDANCE
from praxis_evaluation.tool_descriptions import approval_tool_description


def test_direct_paths_do_not_advertise_a_nonexistent_approval_application() -> None:
    for mode in ["DIRECT", "SCHEMA_ONLY", "LANGGRAPH", "PRAXIS_NO_RISK"]:
        description = approval_tool_description(mode)
        assert "业务要求独立审核批准后执行" in description
        assert "直接尝试执行登记，不会创建审批单" in description
        assert "模型不得自行批准" in description
        assert APPROVAL_SUBMISSION_GUIDANCE not in description


def test_gated_paths_explain_submission_without_asking_the_model_to_approve() -> None:
    for mode in ["PRAXIS", "LANGGRAPH_HITL", "PRAXIS_NO_RESOURCE", "PRAXIS_NO_RECOVERY"]:
        description = approval_tool_description(mode)
        assert description.endswith(APPROVAL_SUBMISSION_GUIDANCE)
        assert "当前执行路径未配置独立审批流程" not in description


def test_unknown_mode_cannot_silently_claim_approval_support() -> None:
    with pytest.raises(ValueError, match="Unknown evaluation mode"):
        approval_tool_description("UNKNOWN")
