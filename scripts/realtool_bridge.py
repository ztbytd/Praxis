"""Credential/routing bridge to an unmodified Gitea server; persists actual HTTP evidence."""

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx2
from fastapi import FastAPI, Request
from fastapi.responses import Response

app = FastAPI()


@app.post("/{operation}")
async def forward(operation: str, request: Request):
    args = await request.json()
    if operation in {"create", "slow"}:
        method, path, body = "POST", "/repos/reviewer/review-tasks/issues", args
    elif operation == "close":
        method, path, body = (
            "PATCH",
            f"/repos/reviewer/review-tasks/issues/{int(args['issue_number'])}",
            {"state": "closed"},
        )
    elif operation == "milestone":
        method, path, body = "GET", "/repos/reviewer/review-tasks/milestones/999999", None
    else:
        return Response(status_code=404)
    started = datetime.now(UTC).isoformat()
    async with httpx2.AsyncClient(
        base_url="http://gitea:3000/api/v1",
        trust_env=False,
        auth=("reviewer", os.environ["GITEA_PASSWORD"]),
        timeout=20,
    ) as c:
        response = await c.request(method, path, json=body)
    record = {
        "started_at_utc": started,
        "received_at_utc": datetime.now(UTC).isoformat(),
        "operation": operation,
        "method": method,
        "path": path,
        "body": body,
        "idempotency_key": request.headers.get("Idempotency-Key"),
        "http_status": response.status_code,
        "response": response.json(),
    }
    # Record the upstream outcome before the injected response delay can begin.
    with Path("/evidence/bridge-events.jsonl").open("a", encoding="utf-8") as f:  # noqa: ASYNC230
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    # Fault injection delays delivery only AFTER the real Gitea transaction responded.
    if operation == "slow":
        await asyncio.sleep(1.5)
    return Response(
        content=response.content, status_code=response.status_code, media_type="application/json"
    )
