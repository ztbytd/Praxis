import argparse
import asyncio
import json
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import httpx2

from praxis_agent_sdk import PraxisClient, PraxisSdkError
from praxis_core.domain import ToolCallStatus
from praxis_core.json_pointer import JsonPointerError, resolve_json_pointer


@dataclass(frozen=True)
class DemoStep:
    tool_id: UUID
    arguments: dict[str, Any]
    result_mapping: dict[str, str] = field(default_factory=dict)


class DemoAgentError(RuntimeError):
    pass


class DemoAgent:
    def __init__(
        self,
        base_url: str,
        workspace_id: UUID,
        principal_id: UUID,
        access_token: str,
        *,
        client: httpx2.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workspace_id = workspace_id
        self.principal_id = principal_id
        self.access_token = access_token
        self.client = client

    async def run(self, first: DemoStep, second: DemoStep) -> dict[str, Any]:
        if self.client is not None:
            return await self._run(self._sdk(self.client), first, second)
        async with PraxisClient(
            base_url=self.base_url,
            workspace_id=self.workspace_id,
            principal_id=self.principal_id,
            access_token=self.access_token,
        ) as sdk:
            return await self._run(sdk, first, second)

    def _sdk(self, client: httpx2.AsyncClient) -> PraxisClient:
        return PraxisClient(
            base_url=self.base_url,
            workspace_id=self.workspace_id,
            principal_id=self.principal_id,
            access_token=self.access_token,
            client=client,
        )

    async def _run(
        self,
        client: PraxisClient,
        first: DemoStep,
        second: DemoStep,
    ) -> dict[str, Any]:
        first_call = await self._submit(client, first)
        second_arguments = deepcopy(second.arguments)
        if second.result_mapping:
            first_result = first_call.get("result")
            if not isinstance(first_result, dict):
                raise DemoAgentError("First step did not return a result object")
            for target, pointer in second.result_mapping.items():
                if target in second_arguments:
                    raise DemoAgentError(
                        f"Second-step static arguments and result mapping overlap at {target!r}"
                    )
                try:
                    second_arguments[target] = resolve_json_pointer(first_result, pointer)
                except JsonPointerError as exc:
                    raise DemoAgentError(f"Second-step result mapping failed: {exc}") from exc
        second_call = await self._submit(
            client,
            DemoStep(second.tool_id, second_arguments),
            trace_id=UUID(first_call["trace_id"]),
            parent_call_id=UUID(first_call["id"]),
        )
        return {
            "trace_id": first_call["trace_id"],
            "first_call": first_call,
            "second_call": second_call,
        }

    async def _submit(
        self,
        client: PraxisClient,
        step: DemoStep,
        *,
        trace_id: UUID | None = None,
        parent_call_id: UUID | None = None,
    ) -> dict[str, Any]:
        try:
            call = await client.submit(
                step.tool_id,
                step.arguments,
                idempotency_key=f"demo-{uuid4()}",
                trace_id=trace_id,
                parent_call_id=parent_call_id,
            )
        except PraxisSdkError as exc:
            raise DemoAgentError(f"Praxis SDK request failed: {exc}") from exc
        data = call.model_dump(mode="json")
        if call.status is not ToolCallStatus.SUCCEEDED:
            raise DemoAgentError(
                f"Demo step did not succeed: status={call.status}, "
                f"reason={call.policy_reason_code}"
            )
        return data


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a governed two-step Praxis demo")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--workspace-id", type=UUID, required=True)
    parser.add_argument("--principal-id", type=UUID, required=True)
    parser.add_argument("--access-token", required=True)
    parser.add_argument("--first-tool-id", type=UUID, required=True)
    parser.add_argument("--first-arguments", type=json.loads, default={})
    parser.add_argument("--second-tool-id", type=UUID, required=True)
    parser.add_argument("--second-arguments", type=json.loads, default={})
    parser.add_argument("--second-result-mapping", type=json.loads, default={})
    return parser.parse_args()


async def async_main() -> None:
    args = parse_arguments()
    agent = DemoAgent(args.base_url, args.workspace_id, args.principal_id, args.access_token)
    result = await agent.run(
        DemoStep(args.first_tool_id, args.first_arguments),
        DemoStep(
            args.second_tool_id,
            args.second_arguments,
            args.second_result_mapping,
        ),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


def run() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    run()
