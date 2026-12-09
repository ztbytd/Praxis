import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ToolPanel from "./ToolPanel";

const tool = {
  id: "tool-1",
  slug: "reservation-query",
  name: "预订信息查询",
  description: "",
  status: "ACTIVE",
};

describe("ToolPanel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("shows a guided empty state and hides version parameters until a tool exists", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse([]));

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    expect(await screen.findByText("一个工具需要经过三个步骤")).toBeInTheDocument();
    expect(screen.getByText("配置首个版本")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "配置工具版本" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "工具标识填写说明" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "显示名称填写说明" })).toBeInTheDocument();
  });

  it("selects a newly registered tool and opens its version editor", async () => {
    const onMessage = vi.fn();
    let created = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "POST") {
        created = true;
        return jsonResponse(tool);
      }
      return jsonResponse(created ? [tool] : []);
    });

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={onMessage} />);

    await screen.findByText("一个工具需要经过三个步骤");
    fireEvent.change(screen.getByLabelText("工具标识"), { target: { value: "reservation-query" } });
    fireEvent.change(screen.getByLabelText("工具名称"), { target: { value: "预订信息查询" } });
    fireEvent.click(screen.getByRole("button", { name: "注册工具" }));

    expect(await screen.findByRole("heading", { name: "配置工具版本" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "版本所属工具" })).toHaveTextContent("预订信息查询");
    expect(screen.getByRole("button", { name: "适配器填写说明" })).toBeInTheDocument();
    fireEvent.click(screen.getByText("编辑输入规则（JSON Schema）"));
    expect(screen.getByRole("button", { name: "输入规则填写说明" })).toBeInTheDocument();
    expect(onMessage).toHaveBeenCalledWith("工具身份已创建，请继续配置并发布首个版本。");
  });

  it("loads matching examples and recovery constraints when the adapter changes", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse([tool]));

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    await screen.findByRole("heading", { name: "配置工具版本" });
    const adapter = screen.getByRole("button", { name: "适配器类型" });
    fireEvent.click(adapter);
    fireEvent.click(screen.getByRole("option", { name: "HTTP 服务" }));
    expect((screen.getByLabelText("适配器配置") as HTMLTextAreaElement).value).toContain("https://api.example.com/action");

    fireEvent.click(adapter);
    fireEvent.click(screen.getByRole("option", { name: "数据库事务" }));
    expect((screen.getByLabelText("适配器配置") as HTMLTextAreaElement).value).toContain("praxis.atomic_batch");
    await waitFor(() => expect(screen.getByRole("button", { name: "恢复类型" })).toHaveTextContent("事务回滚（仅数据库）"));
  });

  it("presents tool and version enums as readable Chinese labels", async () => {
    const draftTool = { ...tool, status: "DRAFT" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).includes("/versions")) {
        return jsonResponse([{
          id: "version-1",
          version: 1,
          status: "DRAFT",
          adapter_type: "FUNCTION",
          input_schema: { type: "object" },
          risk_level: "R0",
          recovery_type: "NONE",
        }]);
      }
      return jsonResponse([draftTool]);
    });

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    expect(await screen.findByText("草稿")).toBeInTheDocument();
    const versionsButton = screen.getByRole("button", { name: "查看版本" });
    fireEvent.click(versionsButton);
    expect(await screen.findByText("函数适配器 · 低风险（R0） · 草稿")).toBeInTheDocument();
    expect(versionsButton).toHaveTextContent("收起版本");
    fireEvent.click(versionsButton);
    expect(screen.queryByText("函数适配器 · 低风险（R0） · 草稿")).not.toBeInTheDocument();
    expect(versionsButton).toHaveAttribute("aria-expanded", "false");
  });

  it("requires the tool identifier before permanently deleting a draft", async () => {
    const draftTool = { ...tool, status: "DRAFT" };
    const onMessage = vi.fn();
    const request = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      if (init?.method === "DELETE") return jsonResponse(draftTool);
      return jsonResponse([draftTool]);
    });

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={onMessage} />);

    fireEvent.click(await screen.findByRole("button", { name: "删除草稿" }));
    const confirm = screen.getByRole("button", { name: "确认永久删除" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/输入工具标识/), {
      target: { value: "reservation-query" },
    });
    expect(confirm).not.toBeDisabled();
    fireEvent.click(confirm);

    expect(await screen.findByText("一个工具需要经过三个步骤")).toBeInTheDocument();
    expect(request).toHaveBeenCalledWith(
      "/api/v1/admin/tools/tool-1?workspace_id=workspace-1",
      expect.objectContaining({ method: "DELETE" }),
    );
    expect(onMessage).toHaveBeenCalledWith("草稿工具“预订信息查询”已永久删除。");
  });

  it("confirms disabling a published tool and preserves a re-enable action", async () => {
    const activeTool = { ...tool, status: "ACTIVE" };
    const disabledTool = { ...tool, status: "DISABLED" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (String(input).includes("/disable") && init?.method === "POST") {
        return jsonResponse(disabledTool);
      }
      return jsonResponse([activeTool]);
    });

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "停用工具" }));
    expect(screen.getByRole("dialog", { name: "停用工具" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确认停用" }));

    expect((await screen.findAllByText("已禁用")).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "重新启用" }).length).toBeGreaterThan(0);
    expect(screen.getByText("版本配置暂不可用")).toBeInTheDocument();
  });

  it("deletes only draft versions and keeps published versions visible", async () => {
    const draftVersion = {
      id: "version-2",
      version: 2,
      status: "DRAFT",
      adapter_type: "HTTP",
      input_schema: { type: "object" },
      risk_level: "R1",
      recovery_type: "NONE",
    };
    const publishedVersion = { ...draftVersion, id: "version-1", version: 1, status: "PUBLISHED" };
    const request = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/versions/2") && init?.method === "DELETE") {
        return jsonResponse({ ...draftVersion, status: "DISCARDED" });
      }
      if (url.includes("/versions")) return jsonResponse([draftVersion, publishedVersion]);
      return jsonResponse([tool]);
    });

    render(<ToolPanel workspaceId="workspace-1" adminKey="admin-secret" onMessage={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "查看版本" }));
    expect(await screen.findByText("HTTP 服务 · 一般风险（R1） · 草稿")).toBeInTheDocument();
    expect(screen.getByText("HTTP 服务 · 一般风险（R1） · 已发布")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "删除版本" }));
    fireEvent.click(screen.getByRole("button", { name: "确认删除草稿版本" }));

    await waitFor(() => expect(screen.queryByText("HTTP 服务 · 一般风险（R1） · 草稿")).not.toBeInTheDocument());
    expect(screen.getByText("HTTP 服务 · 一般风险（R1） · 已发布")).toBeInTheDocument();
    expect(request).toHaveBeenCalledWith(
      "/api/v1/admin/tools/tool-1/versions/2?workspace_id=workspace-1",
      expect.objectContaining({ method: "DELETE" }),
    );
  });
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
