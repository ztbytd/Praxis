import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ApprovalPanel from "./ApprovalPanel";

const account = {
  id: "account-1",
  username: "reviewer",
  display_name: "审批人",
  email: "reviewer@example.com",
  status: "ACTIVE" as const,
  email_verified: true,
};
const workspace = {
  id: "workspace-1",
  slug: "demo",
  name: "演示空间",
  status: "ACTIVE" as const,
  default_approver_account_ids: ["account-1"],
};
const approval = {
  id: "approval-1",
  call_id: "call-1",
  status: "PENDING",
  requested_by_principal_id: "agent-1",
  request_reason: "高风险工具需要人工确认",
  expires_at: "2030-01-01T00:00:00Z",
};
const agent = {
  id: "agent-1",
  workspace_id: "workspace-1",
  slug: "finance_agent",
  name: "财务智能体",
  description: "",
  kind: "AGENT" as const,
  status: "ACTIVE" as const,
  roles: ["agent_operator"],
  account_id: null,
  approver_mode: "INHERIT" as const,
  approver_account_ids: [],
};

describe("ApprovalPanel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("uses the current login identity and opens a per-record rejection dialog", async () => {
    const requests: Array<{ url: string; body: string | null }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      requests.push({ url, body: typeof init?.body === "string" ? init.body : null });
      if (url.includes("/v1/approvals") && init?.method === "POST") {
        return jsonResponse({ approval, call: {} });
      }
      if (url.includes("/v1/approvals")) return jsonResponse([approval]);
      if (url.includes("/v1/admin/agents")) return jsonResponse([agent]);
      return jsonResponse([]);
    });

    render(
      <ApprovalPanel
        workspaceId="workspace-1"
        adminKey="aaa.bbb.ccc"
        currentAccount={account}
        workspace={workspace}
        onMessage={() => undefined}
      />,
    );

    expect(await screen.findByRole("button", { name: "拒绝调用 call-1：未命名工具" })).toBeInTheDocument();
    expect(screen.queryByLabelText("本次审批人")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "拒绝调用 call-1：未命名工具" }));

    expect(screen.getByRole("dialog", { name: "拒绝调用" })).toBeInTheDocument();
    expect(screen.getByText("审批人 · reviewer")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "确认拒绝" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("本次审批意见"), {
      target: { value: "风险信息不足" },
    });
    fireEvent.click(screen.getByRole("button", { name: "确认拒绝" }));

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "拒绝调用" })).not.toBeInTheDocument());
    const decision = requests.find((item) => item.url.includes("/approval-1/reject"));
    expect(decision?.body).toBe(JSON.stringify({ comment: "风险信息不足" }));
    expect(decision?.body).not.toContain("approver_principal_id");
  });

  it("does not expose decision buttons to an unassigned account", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/v1/approvals")) return jsonResponse([approval]);
      if (url.includes("/v1/admin/agents")) return jsonResponse([agent]);
      return jsonResponse([]);
    });
    render(
      <ApprovalPanel
        workspaceId="workspace-1"
        adminKey="aaa.bbb.ccc"
        currentAccount={{ ...account, id: "account-2" }}
        workspace={workspace}
        onMessage={() => undefined}
      />,
    );

    expect(await screen.findByText("当前账号不是该智能体的审批人，仅可查看。")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^批准调用/ })).not.toBeInTheDocument();
  });

  it("uses the branded status menu and applies the selected filter", async () => {
    const requests: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      requests.push(url);
      if (url.includes("/v1/approvals")) return jsonResponse([]);
      if (url.includes("/v1/admin/agents")) return jsonResponse([agent]);
      return jsonResponse([]);
    });
    render(
      <ApprovalPanel
        workspaceId="workspace-1"
        adminKey="aaa.bbb.ccc"
        currentAccount={account}
        workspace={workspace}
        onMessage={() => undefined}
      />,
    );

    const trigger = screen.getByRole("button", { name: "记录状态" });
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const approved = screen.getByRole("option", { name: "已批准" });
    fireEvent.click(approved);

    expect(trigger).toHaveTextContent("已批准");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    await waitFor(() => expect(requests.some((url) => url.includes("status=APPROVED"))).toBe(true));
  });
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
