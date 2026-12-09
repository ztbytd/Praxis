import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import AgentPanel from "./AgentPanel";

const agent = {
  id: "agent-1",
  workspace_id: "workspace-1",
  slug: "novel_writer",
  name: "小说创作助手",
  description: "负责生成小说内容",
  kind: "AGENT" as const,
  status: "ACTIVE" as const,
  roles: ["novel_writer"],
};

describe("AgentPanel interactions", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows persistent feedback while refreshing the agent list", async () => {
    let finishRequest: ((response: Response) => void) | undefined;
    vi.spyOn(globalThis, "fetch").mockImplementation(
      () => new Promise<Response>((resolve) => { finishRequest = resolve; }),
    );

    render(
      <AgentPanel
        workspaceId="workspace-1"
        adminKey="admin-secret"
        initialAgentData={{ workspaceId: "workspace-1", agents: [{ ...agent, account_id: null, approver_mode: "INHERIT", approver_account_ids: [] }] }}
        onMessage={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "刷新" }));

    const busyButton = screen.getByRole("button", { name: "正在刷新…" });
    expect(busyButton).toBeDisabled();
    expect(busyButton).toHaveAttribute("aria-busy", "true");

    await act(async () => {
      finishRequest?.(new Response(JSON.stringify([agent]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }));
    });

    expect(screen.getByRole("button", { name: "刷新" })).not.toBeDisabled();
  });

  it("requires the stable identifier before archiving an agent", async () => {
    const onMessage = vi.fn();
    const archivedAgent = { ...agent, status: "ARCHIVED" as const };
    const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(archivedAgent), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <AgentPanel
        workspaceId="workspace-1"
        adminKey="admin-secret"
        initialAgentData={{ workspaceId: "workspace-1", agents: [{ ...agent, account_id: null, approver_mode: "INHERIT", approver_account_ids: [] }] }}
        onMessage={onMessage}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "归档智能体" }));
    const confirm = screen.getByRole("button", { name: "确认归档" });
    expect(confirm).toBeDisabled();

    fireEvent.change(screen.getByRole("textbox", { name: /输入智能体标识/ }), {
      target: { value: "novel_writer" },
    });
    expect(confirm).not.toBeDisabled();
    fireEvent.click(confirm);

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "归档智能体" })).not.toBeInTheDocument());
    expect(request).toHaveBeenCalledWith(
      "/api/v1/admin/agents/agent-1/archive?workspace_id=workspace-1",
      expect.objectContaining({ method: "POST" }),
    );
    expect(screen.getAllByText("已归档").length).toBeGreaterThan(0);
    expect(onMessage).toHaveBeenCalledWith(expect.stringContaining("历史治理证据已保留"));
  });
});
