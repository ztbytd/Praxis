"""Operator-only reconciliation of an interrupted Worker; never repeats an external call."""

import argparse
import asyncio
from uuid import UUID

from praxis_core.db import dispose_engine, get_session_factory
from praxis_core.execution import ToolExecutor
from praxis_core.services.recovery import RecoveryService


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=UUID, required=True)
    parser.add_argument("--action", type=UUID, required=True)
    parser.add_argument(
        "--worker-stopped",
        action="store_true",
        required=True,
        help="Confirm the interrupted Worker is stopped before running this command",
    )
    args = parser.parse_args()
    try:
        async with get_session_factory()() as session:
            action = await RecoveryService(session, ToolExecutor()).reconcile_interrupted(
                args.workspace, args.action, worker_stopped=args.worker_stopped
            )
            print(action.id, action.status.value)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
