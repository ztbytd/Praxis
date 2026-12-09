import pytest

from praxis_core.domain import ToolCallStatus
from praxis_core.execution.state_machine import (
    InvalidStatusTransition,
    ensure_transition,
)


def test_valid_execution_path() -> None:
    ensure_transition(ToolCallStatus.RECEIVED, ToolCallStatus.VALIDATING)
    ensure_transition(ToolCallStatus.VALIDATING, ToolCallStatus.EXECUTING)
    ensure_transition(ToolCallStatus.EXECUTING, ToolCallStatus.SUCCEEDED)


def test_terminal_state_cannot_be_reopened() -> None:
    with pytest.raises(InvalidStatusTransition):
        ensure_transition(ToolCallStatus.SUCCEEDED, ToolCallStatus.EXECUTING)


def test_validation_cannot_skip_directly_to_success() -> None:
    with pytest.raises(InvalidStatusTransition):
        ensure_transition(ToolCallStatus.VALIDATING, ToolCallStatus.SUCCEEDED)
