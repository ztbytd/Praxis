from praxis_core.domain import ToolCallStatus


class InvalidStatusTransition(ValueError):
    pass


ALLOWED_TRANSITIONS: dict[ToolCallStatus, frozenset[ToolCallStatus]] = {
    ToolCallStatus.RECEIVED: frozenset({ToolCallStatus.VALIDATING, ToolCallStatus.CANCELLED}),
    ToolCallStatus.VALIDATING: frozenset(
        {
            ToolCallStatus.DENIED,
            ToolCallStatus.PENDING_APPROVAL,
            ToolCallStatus.EXECUTING,
        }
    ),
    ToolCallStatus.PENDING_APPROVAL: frozenset(
        {ToolCallStatus.DENIED, ToolCallStatus.EXECUTING, ToolCallStatus.CANCELLED}
    ),
    ToolCallStatus.EXECUTING: frozenset(
        {ToolCallStatus.SUCCEEDED, ToolCallStatus.FAILED, ToolCallStatus.UNKNOWN}
    ),
    ToolCallStatus.DENIED: frozenset(),
    ToolCallStatus.SUCCEEDED: frozenset(),
    ToolCallStatus.FAILED: frozenset(),
    ToolCallStatus.UNKNOWN: frozenset(),
    ToolCallStatus.CANCELLED: frozenset(),
}


def ensure_transition(current: ToolCallStatus, target: ToolCallStatus) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStatusTransition(f"Cannot transition tool call from {current} to {target}")
