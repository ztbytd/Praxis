import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "./App";

const account = {
  id: "account-1",
  username: "reviewer",
  display_name: "审批人",
  email: "reviewer@example.com",
  status: "ACTIVE",
  email_verified: true,
};
const workspace = {
  id: "workspace-1",
  slug: "demo",
  name: "演示空间",
  status: "ACTIVE",
  default_approver_account_ids: ["account-1"],
};

describe("App", () => {
  afterEach(() => {
    cleanup();
    window.sessionStorage.clear();
    window.history.replaceState({}, "", "/");
    vi.restoreAllMocks();
  });

  it("starts at account login and exposes registration and password recovery", () => {
    render(<App />);

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "让每次智能体调用，都有据可查。",
    );
    expect(screen.getByLabelText("用户名或邮箱")).toBeInTheDocument();
    expect(screen.getByLabelText("密码")).toHaveAttribute("type", "password");
    expect(screen.getByRole("button", { name: "注册账号" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "忘记密码" })).toBeInTheDocument();
    expect(screen.queryByLabelText("管理密钥")).not.toBeInTheDocument();
  });

  it("shows the full registration form", () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "注册账号" }));

    expect(screen.getByRole("heading", { name: "注册 Praxis 账号" })).toBeInTheDocument();
    expect(screen.getByLabelText("用户名")).toBeInTheDocument();
    expect(screen.getByLabelText("显示名称")).toBeInTheDocument();
    expect(screen.getByLabelText("邮箱")).toBeInTheDocument();
    expect(screen.getByLabelText("邮箱验证码")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "发送验证码" })).toBeDisabled();
    expect(screen.getByLabelText("确认密码")).toBeInTheDocument();
  });

  it("loads account-scoped workspaces after login", async () => {
    mockConsole();
    render(<App />);
    submitLogin();

    expect(await screen.findByRole("heading", { name: "智能体控制台" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "注册第一个智能体" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "工作空间" })).toHaveTextContent("演示空间");
    expect(screen.getByRole("button", { name: "新建工作空间" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "跳到主要内容" })).toHaveAttribute("href", "#main-content");
    expect(screen.getByRole("button", { name: "智能体" })).toHaveAttribute("aria-current", "page");
    expect(window.sessionStorage.getItem("praxis.user-session")).toBe("aaa.bbb.ccc");
  });

  it("reloads the first agent after navigating away and back", async () => {
    const agent = {
      id: "agent-1", workspace_id: "workspace-1", slug: "first_agent", name: "首个智能体",
      description: "", kind: "AGENT", status: "ACTIVE", roles: ["agent_operator"],
      account_id: null, approver_mode: "INHERIT", approver_account_ids: [],
    };
    let registered = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/v1/auth/login")) return jsonResponse({ access_token: "aaa.bbb.ccc", token_type: "bearer", expires_at: "2030-01-01T00:00:00Z", account });
      if (url.includes("/v1/auth/me")) return jsonResponse(account);
      if (url.includes("/v1/accounts")) return jsonResponse([account]);
      if (url.includes("/v1/admin/agents/register")) {
        registered = true;
        return jsonResponse({ agent, credential: { access_token: "token", token_type: "bearer", expires_at: "2030-01-01T00:00:00Z" } }, 201);
      }
      if (url.includes("/v1/admin/agents")) return jsonResponse(registered ? [agent] : []);
      if (url.includes("/v1/admin/workspaces")) return jsonResponse([workspace]);
      return jsonResponse([]);
    });
    render(<App />);
    submitLogin();
    fireEvent.click(await screen.findByRole("button", { name: "注册第一个智能体" }));
    fireEvent.change(screen.getByLabelText("智能体标识"), { target: { value: "first_agent" } });
    fireEvent.change(screen.getByLabelText("显示名称"), { target: { value: "首个智能体" } });
    fireEvent.click(screen.getByRole("button", { name: "注册并签发凭据" }));
    fireEvent.click(await screen.findByRole("button", { name: "我已保存，关闭窗口" }));
    fireEvent.click(screen.getByRole("button", { name: /^策略$/ }));
    fireEvent.click(screen.getByRole("button", { name: /^智能体$/ }));
    expect(await screen.findByRole("heading", { name: "首个智能体" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "开始治理第一个智能体" })).not.toBeInTheDocument();
  });

  it("returns to login after signing out of a newly registered session", async () => {
    mockConsole();
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "注册账号" }));
    fireEvent.change(screen.getByLabelText("用户名"), { target: { value: "new-user" } });
    fireEvent.change(screen.getByLabelText("显示名称"), { target: { value: "新用户" } });
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "new@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "发送验证码" }));
    expect(await screen.findByText(/验证码.*有效期 10 分钟/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("邮箱验证码"), { target: { value: "123456" } });
    fireEvent.change(screen.getByLabelText("密码"), { target: { value: "secure-password" } });
    fireEvent.change(screen.getByLabelText("确认密码"), { target: { value: "secure-password" } });
    fireEvent.click(screen.getByRole("button", { name: "注册并登录" }));

    await screen.findByRole("heading", { name: "智能体控制台" });
    fireEvent.click(screen.getByRole("button", { name: "退出登录" }));

    expect(screen.getByRole("heading", { name: "登录治理控制台" })).toBeInTheDocument();
    expect(screen.getByLabelText("用户名或邮箱")).toHaveValue("");
  });

  it("restores the current workspace and tab after a browser refresh", async () => {
    window.sessionStorage.setItem("praxis.user-session", "aaa.bbb.ccc");
    window.sessionStorage.setItem("praxis.workspace-id", "workspace-1");
    window.sessionStorage.setItem("praxis.active-tab", "系统");
    mockConsole();

    render(<App />);

    expect(screen.getByRole("heading", { name: "正在恢复治理会话" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "系统设置" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "工作空间" })).toHaveTextContent("演示空间");
    expect(await screen.findByText("1 人")).toBeInTheDocument();
    expect(screen.getByText("默认审批")).toBeInTheDocument();
    expect(screen.queryByText("正式评测")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "默认审批人填写说明" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "新密码填写说明" })).toBeInTheDocument();
  });

  it("adds approval configuration to intelligent-agent registration", async () => {
    mockConsole();
    render(<App />);
    submitLogin();

    await screen.findByRole("heading", { name: "智能体控制台" });
    fireEvent.click(screen.getByRole("button", { name: "注册第一个智能体" }));
    expect(screen.queryByRole("button", { name: "审批人范围" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "展开审批与限额设置（可选）" }));
    const approverMode = screen.getByRole("button", { name: "审批人范围" });
    expect(approverMode).toHaveTextContent("继承空间默认审批人");
    fireEvent.click(approverMode);
    fireEvent.click(screen.getByRole("option", { name: "仅使用指定审批人" }));
    expect(screen.getByLabelText("指定审批人")).toBeInTheDocument();
    const approver = screen.getByRole("checkbox", { name: "审批人 · reviewer" });
    expect(approver).not.toBeChecked();
    expect(screen.getByRole("button", { name: "注册并签发凭据" })).toBeDisabled();
    fireEvent.click(approver);
    expect(approver).toBeChecked();
    expect(screen.getByRole("button", { name: "注册并签发凭据" })).not.toBeDisabled();
  });

  it("selects the current account as the workspace default approver", async () => {
    mockConsole();
    render(<App />);
    submitLogin();

    await screen.findByRole("heading", { name: "智能体控制台" });
    fireEvent.click(screen.getByRole("button", { name: "新建工作空间" }));

    expect(screen.getByRole("dialog", { name: "新建工作空间" })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "审批人 · reviewer" })).toBeChecked();
    expect(screen.getByRole("button", { name: "工作空间" })).toHaveTextContent("演示空间");
  });

  it("disables workspace-scoped navigation until the first workspace exists", async () => {
    mockConsole([]);
    render(<App />);
    submitLogin();

    expect(await screen.findByRole("heading", { name: "创建第一个治理工作空间" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "审批" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "工具" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "系统" })).not.toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "审批人 · reviewer" })).toBeChecked();
  });

  it("shows login errors returned by the API", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ message: "用户名、邮箱或密码不正确" }, 401),
    );
    render(<App />);
    submitLogin();

    const toast = await screen.findByRole("alert");
    expect(toast).toHaveClass("status-toast", "status-toast--error");
    expect(toast).toHaveTextContent("用户名、邮箱或密码不正确");
  });

  it("shows an unregistered recovery email as a red error", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse({ message: "该邮箱未注册，请先注册账号" }, 404),
    );
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "忘记密码" }));
    fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: "unknown@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "发送重置邮件" }));

    const toast = await screen.findByRole("alert");
    expect(toast).toHaveClass("status-toast", "status-toast--error");
    expect(toast).toHaveTextContent("该邮箱未注册，请先注册账号");
  });
});

function submitLogin() {
  fireEvent.change(screen.getByLabelText("用户名或邮箱"), { target: { value: "reviewer" } });
  fireEvent.change(screen.getByLabelText("密码"), { target: { value: "correct-password" } });
  fireEvent.click(screen.getByRole("button", { name: "登录" }));
}

function mockConsole(workspaces = [workspace]) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url.includes("/v1/auth/register-code")) return jsonResponse({ message: "验证码已发送；有效期 10 分钟。" });
    if (url.includes("/v1/auth/login") || url.includes("/v1/auth/register")) {
      return jsonResponse({ access_token: "aaa.bbb.ccc", token_type: "bearer", expires_at: "2030-01-01T00:00:00Z", account });
    }
    if (url.includes("/v1/auth/me")) return jsonResponse(account);
    if (url.includes("/v1/accounts")) return jsonResponse([account]);
    if (url.includes("/v1/admin/workspaces")) return jsonResponse(workspaces);
    if (url.includes("/v1/admin/agents")) return jsonResponse([]);
    return jsonResponse([]);
  });
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
