import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ObservabilityPanel from "./ObservabilityPanel";
import PolicyPanel from "./PolicyPanel";

describe("governance page presentation", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("uses workspace roles and active tools in readable policy selectors", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/agents")) return jsonResponse([{
        id: "agent-1",
        workspace_id: "workspace-1",
        slug: "research_agent",
        name: "研究助手",
        description: "",
        kind: "AGENT",
        status: "ACTIVE",
        roles: ["agent_operator", "researcher"],
        account_id: null,
        approver_mode: "INHERIT",
        approver_account_ids: [],
      }]);
      if (url.includes("/tools")) return jsonResponse([
        { id: "tool-1", slug: "paper-search", name: "论文检索", description: "", status: "ACTIVE" },
        { id: "tool-2", slug: "draft-tool", name: "草稿工具", description: "", status: "DRAFT" },
      ]);
      return jsonResponse([]);
    });

    render(<PolicyPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    expect(await screen.findByRole("button", { name: "主体角色" })).toHaveTextContent("智能体操作员");
    const toolSelect = screen.getByRole("button", { name: "适用工具" });
    fireEvent.click(toolSelect);
    expect(screen.getByRole("option", { name: "论文检索（paper-search）" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /草稿工具/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "决策效果填写说明" })).toBeInTheDocument();
  });

  it("gives all evidence searches the same action hierarchy and field guidance", () => {
    render(<ObservabilityPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    for (const name of ["查询调用", "查看因果链", "检索事件"]) {
      expect(screen.getByRole("button", { name })).toHaveClass("query-action-button");
      expect(screen.getByRole("button", { name })).not.toHaveClass("primary-button");
    }
    expect(screen.getByRole("button", { name: "调用编号填写说明" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "调用链编号填写说明" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "事件类型填写说明" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "工具已停用" })).toBeInTheDocument();
  });

  it("shows localized audit events while retaining the original code in details", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse([{
      id: "event-1", aggregate_id: "tool-1", sequence: 1, event_type: "TOOL_DISABLED", source: "praxis-api", occurred_at: "2026-09-27T00:00:00Z",
    }]));
    render(<ObservabilityPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("审计事件类型"), { target: { value: "TOOL_DISABLED" } });
    fireEvent.click(screen.getByRole("button", { name: "检索事件" }));

    expect(await screen.findByText("工具已停用")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("event_type=TOOL_DISABLED"), expect.anything());
  });
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
