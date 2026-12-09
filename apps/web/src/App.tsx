import { useCallback, useEffect, useState, type FormEvent } from "react";

import { apiRequest } from "./api";
import AccountMultiSelect from "./components/AccountMultiSelect";
import AgentPanel from "./components/AgentPanel";
import ApprovalPanel from "./components/ApprovalPanel";
import { GovernanceEmptyState, GovernanceField, GovernanceSectionHeader } from "./components/GovernanceSurface";
import ModalDialog from "./components/ModalDialog";
import ObservabilityPanel from "./components/ObservabilityPanel";
import PolicyPanel from "./components/PolicyPanel";
import SelectMenu from "./components/SelectMenu";
import ToolPanel from "./components/ToolPanel";
import type { Account, Agent, ResolvedLimits, ResourceLimitProfile, UserSession, Workspace } from "./types";

const tabs = ["Agent", "审批", "工具", "策略", "审计", "系统"] as const;
type Tab = (typeof tabs)[number];
type WorkspaceFormValues = { slug: string; name: string; defaultApproverAccountIds: string[] };
type AuthMode = "login" | "register" | "forgot" | "reset";
type NoticeTone = "info" | "success" | "error";
const emptyAuthForm = { identifier: "", username: "", displayName: "", email: "", verificationCode: "", password: "", confirmPassword: "" };
const sessionKeys = {
  adminKey: "praxis.user-session",
  workspaceId: "praxis.workspace-id",
  tab: "praxis.active-tab",
} as const;

function App() {
  const [adminKey, setAdminKey] = useState(() => readSessionValue(sessionKeys.adminKey));
  const [connecting, setConnecting] = useState(false);
  const [restoringSession, setRestoringSession] = useState(() => Boolean(readSessionValue(sessionKeys.adminKey)));
  const [authenticated, setAuthenticated] = useState(false);
  const [account, setAccount] = useState<Account | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [authMode, setAuthMode] = useState<AuthMode>(() => new URLSearchParams(window.location.search).has("reset_token") ? "reset" : "login");
  const [authForm, setAuthForm] = useState(emptyAuthForm);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [workspaceForm, setWorkspaceForm] = useState<WorkspaceFormValues>({ slug: "", name: "", defaultApproverAccountIds: [] });
  const [showWorkspaceCreate, setShowWorkspaceCreate] = useState(false);
  const [initialAgentData, setInitialAgentData] = useState<{ workspaceId: string; agents: Agent[] }>();
  const [tab, setTab] = useState<Tab>("Agent");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [sidebarTransitionReady, setSidebarTransitionReady] = useState(false);
  const [message, setMessageText] = useState("");
  const [messageTone, setMessageTone] = useState<NoticeTone>("info");
  const setMessage = useCallback((value: string) => {
    setMessageText(value);
    setMessageTone(inferNoticeTone(value));
  }, []);
  const clearMessage = useCallback(() => setMessageText(""), []);

  const establishConsole = useCallback(async (credential: string) => {
    const [me, data, directory] = await Promise.all([
      apiRequest<Account>("/v1/auth/me", {}, credential),
      apiRequest<Workspace[]>("/v1/admin/workspaces", {}, credential),
      apiRequest<Account[]>("/v1/accounts", {}, credential),
    ]);
    const savedWorkspaceId = readSessionValue(sessionKeys.workspaceId);
    const nextWorkspaceId = data.some((item) => item.id === savedWorkspaceId)
      ? savedWorkspaceId
      : data.find((item) => item.status === "ACTIVE")?.id ?? data[0]?.id ?? "";
    const agents = nextWorkspaceId
      ? await apiRequest<Agent[]>(`/v1/admin/agents?workspace_id=${encodeURIComponent(nextWorkspaceId)}&include_archived=true`, {}, credential)
      : [];
    const savedTab = readSessionValue(sessionKeys.tab);
    const nextTab = tabs.includes(savedTab as Tab) && (nextWorkspaceId || savedTab === "Agent" || savedTab === "系统")
      ? savedTab as Tab
      : "Agent";
    setWorkspaces(data);
    setAccount(me);
    setAccounts(directory);
    setWorkspaceForm((current) => ({
      ...current,
      defaultApproverAccountIds: current.defaultApproverAccountIds.length
        ? current.defaultApproverAccountIds
        : [me.id],
    }));
    setWorkspaceId(nextWorkspaceId);
    setInitialAgentData(nextWorkspaceId ? { workspaceId: nextWorkspaceId, agents } : undefined);
    setTab(nextTab);
    setAuthenticated(true);
    setMessage(data.length ? "" : "治理台已连接，请先创建工作空间。");
  }, [setMessage]);

  useEffect(() => {
    const credential = readSessionValue(sessionKeys.adminKey);
    if (!credential) {
      setRestoringSession(false);
      return;
    }
    void establishConsole(credential)
      .catch(() => {
        clearConsoleSession();
        setAdminKey("");
        setMessage("当前标签页的登录会话已失效，请重新登录。");
      })
      .finally(() => setRestoringSession(false));
  }, [establishConsole, setMessage]);

  useEffect(() => {
    if (!authenticated) return;
    const frame = window.requestAnimationFrame(() => setSidebarTransitionReady(true));
    return () => window.cancelAnimationFrame(frame);
  }, [authenticated]);

  useEffect(() => {
    if (!authenticated) return;
    if (workspaceId) writeSessionValue(sessionKeys.workspaceId, workspaceId);
    else removeSessionValue(sessionKeys.workspaceId);
    writeSessionValue(sessionKeys.tab, tab);
  }, [authenticated, workspaceId, tab]);

  async function submitAuthentication(event: FormEvent) {
    event.preventDefault();
    setConnecting(true);
    try {
      if (authMode === "forgot") {
        const result = await apiRequest<{ message: string }>("/v1/auth/forgot-password", {
          method: "POST",
          body: JSON.stringify({ email: authForm.email }),
        });
        setMessage(result.message);
        return;
      }
      if (authMode === "reset") {
        if (authForm.password !== authForm.confirmPassword) throw new Error("两次输入的密码不一致");
        const token = new URLSearchParams(window.location.search).get("reset_token") ?? "";
        const result = await apiRequest<{ message: string }>("/v1/auth/reset-password", {
          method: "POST",
          body: JSON.stringify({ token, new_password: authForm.password }),
        });
        window.history.replaceState({}, "", window.location.pathname);
        setAuthMode("login");
        setAuthForm({ ...authForm, password: "", confirmPassword: "" });
        setMessage(result.message);
        return;
      }
      if (authMode === "register" && authForm.password !== authForm.confirmPassword) {
        throw new Error("两次输入的密码不一致");
      }
      const session = await apiRequest<UserSession>(
        authMode === "register" ? "/v1/auth/register" : "/v1/auth/login",
        {
          method: "POST",
          body: JSON.stringify(authMode === "register"
            ? { username: authForm.username, display_name: authForm.displayName, email: authForm.email, verification_code: authForm.verificationCode, password: authForm.password }
            : { identifier: authForm.identifier, password: authForm.password }),
        },
      );
      setAdminKey(session.access_token);
      await establishConsole(session.access_token);
      writeSessionValue(sessionKeys.adminKey, session.access_token);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "账号操作失败");
    } finally {
      setConnecting(false);
    }
  }

  async function requestRegistrationCode() {
    setConnecting(true);
    try {
      const result = await apiRequest<{ message: string }>("/v1/auth/register-code", {
        method: "POST",
        body: JSON.stringify({ email: authForm.email }),
      });
      setMessage(result.message);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "验证码发送失败");
    } finally {
      setConnecting(false);
    }
  }

  function logout(nextMessage = "登录会话已从当前标签页清除。") {
    clearConsoleSession();
    setAdminKey("");
    setAccount(null);
    setAccounts([]);
    setWorkspaceId("");
    setWorkspaces([]);
    setInitialAgentData(undefined);
    setSidebarTransitionReady(false);
    setAuthenticated(false);
    setAuthMode("login");
    setAuthForm(emptyAuthForm);
    setMessage(nextMessage);
  }

  async function createWorkspace(event: FormEvent) {
    event.preventDefault();
    try {
      const workspace = await apiRequest<Workspace>(
        "/v1/admin/workspaces",
        {
          method: "POST",
          body: JSON.stringify({
            slug: workspaceForm.slug,
            name: workspaceForm.name,
            default_approver_account_ids: workspaceForm.defaultApproverAccountIds,
          }),
        },
        adminKey,
      );
      setWorkspaces((current) => [...current, workspace]);
      setWorkspaceId(workspace.id);
      setInitialAgentData({ workspaceId: workspace.id, agents: [] });
      setWorkspaceForm({ slug: "", name: "", defaultApproverAccountIds: account ? [account.id] : [] });
      setShowWorkspaceCreate(false);
      setTab("Agent");
      setMessage("工作空间已创建，可以开始注册智能体。");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "工作空间创建失败");
    }
  }

  function closeWorkspaceCreate() {
    setWorkspaceForm({ slug: "", name: "", defaultApproverAccountIds: account ? [account.id] : [] });
    setShowWorkspaceCreate(false);
  }

  const common = { workspaceId, onMessage: setMessage };

  if (restoringSession) {
    return (
      <main className="login-shell">
        <section className="login-copy">
          <h1><span>让每次智能体调用，</span><span>都有据可查。</span></h1>
          <p className="lead">统一管理身份、权限、审批和审计。</p>
        </section>
        <section className="login-card session-restoring-card" aria-live="polite">
          <span className="loading-ring" aria-hidden="true" />
          <h2>正在恢复治理会话</h2>
          <p>正在重新验证当前标签页中的登录会话。</p>
        </section>
      </main>
    );
  }

  if (!authenticated) {
    return (
      <main className={`login-shell login-shell--${authMode}`}>
        <StatusToast message={message} tone={messageTone} onDismiss={clearMessage} />
        <section className="login-copy">
          <h1><span>让每次智能体调用，</span><span>都有据可查。</span></h1>
          <p className="lead">统一管理身份、权限、审批和审计。</p>
        </section>
        <AuthenticationCard mode={authMode} form={authForm} pending={connecting} onModeChange={(nextMode) => { setAuthMode(nextMode); clearMessage(); }} onChange={setAuthForm} onSubmit={submitAuthentication} onRequestRegistrationCode={requestRegistrationCode} />
      </main>
    );
  }

  return (
    <main className={[
      "admin-shell",
      sidebarCollapsed ? "sidebar-collapsed" : "",
      sidebarTransitionReady ? "sidebar-transition-ready" : "",
    ].filter(Boolean).join(" ")}>
      <StatusToast message={message} tone={messageTone} onDismiss={clearMessage} />
      <a className="skip-link" href="#main-content">跳到主要内容</a>
      <aside className="main-sidebar">
        <div className="brand"><span>P</span><div><strong>Praxis</strong><small>智能体工具治理</small></div></div>
        <button
          type="button"
          className="sidebar-toggle"
          aria-label={sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
          aria-expanded={!sidebarCollapsed}
          title={sidebarCollapsed ? "展开侧栏" : "折叠侧栏"}
          onClick={() => setSidebarCollapsed((current) => !current)}
        >
          <ChevronIcon />
        </button>
        <nav className="side-nav" aria-label="治理功能">
          {tabs.map((item) => {
            const disabled = !workspaceId && item !== "Agent" && item !== "系统";
            const label = tabLabel(item);
            return (
              <button
                key={item}
                type="button"
                aria-label={label}
                aria-current={tab === item ? "page" : undefined}
                title={disabled ? "请先创建工作空间" : sidebarCollapsed ? label : undefined}
                className={tab === item ? "active" : ""}
                disabled={disabled}
                onClick={() => { if (item !== "Agent") setInitialAgentData(undefined); setTab(item); }}
              >
                <NavigationIcon tab={item} />
                <span className="nav-label">{label}</span>
              </button>
            );
          })}
        </nav>
        <div className="sidebar-foot">
          <button type="button" className="logout-button" aria-label="退出登录" title={sidebarCollapsed ? "退出登录" : undefined} onClick={() => logout()}>
            <ExitIcon />
            <span className="sidebar-label">{account?.display_name ?? "退出登录"}</span>
          </button>
        </div>
      </aside>
      <div className="admin-content" id="main-content" tabIndex={-1}>
        <header className="topbar">
          <div><h1>{tabsTitle(tab)}</h1></div>
          <div className="workspace-controls">
            <div className="workspace-select-field"><span>工作空间</span><SelectMenu ariaLabel="工作空间" value={workspaceId} disabled={!workspaces.length} options={workspaces.length ? workspaces.map((workspace) => ({ value: workspace.id, label: workspace.name })) : [{ value: "", label: "尚无工作空间" }]} onChange={(nextWorkspaceId) => { setInitialAgentData(undefined); setWorkspaceId(nextWorkspaceId); setMessage(""); }} /></div>
            {!!workspaces.length && <button type="button" onClick={() => setShowWorkspaceCreate(true)}>新建工作空间</button>}
          </div>
        </header>
        {tab === "Agent" && (workspaceId
          ? <AgentPanel {...common} adminKey={adminKey} accounts={accounts} initialAgentData={initialAgentData} onOpenPolicies={() => { setInitialAgentData(undefined); setTab("策略"); }} />
          : <WorkspaceOnboarding form={workspaceForm} accounts={accounts} onChange={setWorkspaceForm} onSubmit={createWorkspace} />)}
        {workspaceId && tab === "审批" && <ApprovalPanel {...common} adminKey={adminKey} currentAccount={account} workspace={workspaces.find((item) => item.id === workspaceId) ?? null} />}
        {workspaceId && tab === "工具" && <ToolPanel {...common} adminKey={adminKey} />}
        {workspaceId && tab === "策略" && <PolicyPanel {...common} adminKey={adminKey} />}
        {workspaceId && tab === "审计" && <ObservabilityPanel {...common} adminKey={adminKey} />}
        {tab === "系统" && <SystemPanel workspaces={workspaces} workspaceId={workspaceId} adminKey={adminKey} accounts={accounts} onWorkspacesChange={setWorkspaces} onSessionEnded={(value) => logout(value)} onMessage={setMessage} />}
      </div>
      {showWorkspaceCreate && (
        <ModalDialog label="新建工作空间" onClose={closeWorkspaceCreate}>
          <form className="modal-card workspace-create-modal" onSubmit={createWorkspace}>
            <div className="panel-heading"><div><h2>新建工作空间</h2></div><button type="button" onClick={closeWorkspaceCreate}>取消</button></div>
            <p className="muted">新空间将独立隔离智能体、工具、策略、审批、限额和审计证据。</p>
            <WorkspaceFields form={workspaceForm} accounts={accounts} onChange={setWorkspaceForm} submitLabel="创建并进入工作空间" />
          </form>
        </ModalDialog>
      )}
    </main>
  );
}

function StatusToast({ message, tone, onDismiss }: { message: string; tone: NoticeTone; onDismiss: () => void }) {
  useEffect(() => {
    if (!message) return undefined;
    const timeout = window.setTimeout(onDismiss, 5000);
    return () => window.clearTimeout(timeout);
  }, [message, onDismiss]);

  if (!message) return null;
  return (
    <div
      className={`status-toast status-toast--${tone}`}
      role={tone === "error" ? "alert" : "status"}
      aria-live={tone === "error" ? "assertive" : "polite"}
      aria-atomic="true"
    >
      <span>{message}</span>
      <button type="button" aria-label="关闭提示" onClick={onDismiss}>×</button>
    </div>
  );
}

function inferNoticeTone(message: string): NoticeTone {
  if (/失败|错误|不正确|无效|过期|不可用|停用|失效|拒绝|已被注册|未注册|冲突|无权限|未找到|HTTP\s*[45]/i.test(message)) return "error";
  if (/成功|已(?:发送|重置|修改|保存|创建|签发|发布|完成)|可以开始/.test(message)) return "success";
  return "info";
}

function AuthenticationCard({
  mode,
  form,
  pending,
  onModeChange,
  onChange,
  onSubmit,
  onRequestRegistrationCode,
}: {
  mode: AuthMode;
  form: { identifier: string; username: string; displayName: string; email: string; verificationCode: string; password: string; confirmPassword: string };
  pending: boolean;
  onModeChange: (mode: AuthMode) => void;
  onChange: (value: typeof form) => void;
  onSubmit: (event: FormEvent) => void;
  onRequestRegistrationCode: () => void;
}) {
  const title = mode === "register" ? "注册 Praxis 账号" : mode === "forgot" ? "找回密码" : mode === "reset" ? "设置新密码" : "登录治理控制台";
  const submitLabel = mode === "register" ? "注册并登录" : mode === "forgot" ? "发送重置邮件" : mode === "reset" ? "重置密码" : "登录";
  return (
    <form className="login-card" onSubmit={onSubmit}>
      <h2>{title}</h2>
      {mode !== "register" && <p>{mode === "login" ? "登录身份将用于空间授权、人工审批和审计留痕。" : mode === "forgot" ? "输入注册邮箱，我们会发送一次性密码重置链接。" : "新密码保存后，已有登录会话将全部失效。"}</p>}
      {mode === "login" && <label className="field">用户名或邮箱<input aria-label="用户名或邮箱" autoComplete="username" required value={form.identifier} onChange={(event) => onChange({ ...form, identifier: event.target.value })} /></label>}
      {mode === "register" && <>
        <label className="field">用户名<input aria-label="用户名" autoComplete="username" required pattern="[a-zA-Z][a-zA-Z0-9_-]{2,79}" value={form.username} onChange={(event) => onChange({ ...form, username: event.target.value })} /></label>
        <label className="field">显示名称<input aria-label="显示名称" required maxLength={160} value={form.displayName} onChange={(event) => onChange({ ...form, displayName: event.target.value })} /></label>
      </>}
      {(mode === "register" || mode === "forgot") && <label className="field">邮箱<input aria-label="邮箱" type="email" autoComplete="email" required value={form.email} onChange={(event) => onChange({ ...form, email: event.target.value })} /></label>}
      {mode === "register" && <div className="field"><label htmlFor="registration-code">邮箱验证码</label><div className="registration-code-row"><input id="registration-code" aria-label="邮箱验证码" inputMode="numeric" autoComplete="one-time-code" required pattern="[0-9]{6}" maxLength={6} value={form.verificationCode} onChange={(event) => onChange({ ...form, verificationCode: event.target.value })} /><button type="button" disabled={pending || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email)} onClick={onRequestRegistrationCode}>发送验证码</button></div><small>验证码有效期 10 分钟，请先填写邮箱。</small></div>}
      {(mode === "login" || mode === "register" || mode === "reset") && <label className="field">密码<input aria-label="密码" type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} required minLength={mode === "login" ? 1 : 10} value={form.password} onChange={(event) => onChange({ ...form, password: event.target.value })} /></label>}
      {(mode === "register" || mode === "reset") && <label className="field">确认密码<input aria-label="确认密码" type="password" autoComplete="new-password" required minLength={10} value={form.confirmPassword} onChange={(event) => onChange({ ...form, confirmPassword: event.target.value })} /></label>}
      <button className="primary-button" disabled={pending} aria-busy={pending}>{pending ? "正在处理…" : submitLabel}</button>
      <div className="auth-mode-actions">
        {mode !== "login" && <button type="button" onClick={() => onModeChange("login")}>返回登录</button>}
        {mode === "login" && <><button type="button" onClick={() => onModeChange("register")}>注册账号</button><button type="button" onClick={() => onModeChange("forgot")}>忘记密码</button></>}
      </div>
    </form>
  );
}

function WorkspaceOnboarding({ form, accounts, onChange, onSubmit }: { form: WorkspaceFormValues; accounts: Account[]; onChange: (value: WorkspaceFormValues) => void; onSubmit: (event: FormEvent) => void }) {
  return (
    <section className="workspace-panel onboarding-panel">
      <div>
        <h2>创建第一个治理工作空间</h2>
        <p className="muted">工作空间用于隔离智能体、工具、策略、审批、限额和审计证据。</p>
      </div>
      <form className="stack-form compact-form" onSubmit={onSubmit}>
        <WorkspaceFields form={form} accounts={accounts} onChange={onChange} submitLabel="创建工作空间" />
      </form>
    </section>
  );
}

function WorkspaceFields({ form, accounts, onChange, submitLabel }: { form: WorkspaceFormValues; accounts: Account[]; onChange: (value: WorkspaceFormValues) => void; submitLabel: string }) {
  return (
    <>
      <label className="field">工作空间标识<input required pattern="[a-z0-9][a-z0-9-]{1,78}[a-z0-9]" value={form.slug} onChange={(event) => onChange({ ...form, slug: event.target.value })} placeholder="research-lab" /></label>
      <label className="field">显示名称<input required maxLength={160} value={form.name} onChange={(event) => onChange({ ...form, name: event.target.value })} placeholder="论文演示工作空间" /></label>
      <div className="field"><span>默认审批人</span><AccountMultiSelect id="workspace-default-approvers" ariaLabel="默认审批人" accounts={accounts} selectedIds={form.defaultApproverAccountIds} onChange={(selectedIds) => onChange({ ...form, defaultApproverAccountIds: selectedIds })} required /><small>可选择多人；所选账号会自动加入工作空间。</small></div>
      <button className="primary-button" disabled={!form.defaultApproverAccountIds.length}>{submitLabel}</button>
    </>
  );
}

function SystemPanel({ workspaces, workspaceId, adminKey, accounts, onWorkspacesChange, onSessionEnded, onMessage }: { workspaces: Workspace[]; workspaceId: string; adminKey: string; accounts: Account[]; onWorkspacesChange: (value: Workspace[]) => void; onSessionEnded: (value: string) => void; onMessage: (value: string) => void }) {
  const [limits, setLimits] = useState({ calls_per_minute: "", trace_call_budget: "", max_trace_depth: "", max_repeated_signature: "" });
  const [savedLimits, setSavedLimits] = useState<ResourceLimitProfile | null>(null);
  const [resolvedLimits, setResolvedLimits] = useState<ResolvedLimits | null>(null);
  const [defaultApproverIds, setDefaultApproverIds] = useState<string[]>([]);
  const [passwords, setPasswords] = useState({ current: "", next: "", confirm: "" });
  const currentWorkspace = workspaces.find((item) => item.id === workspaceId) ?? null;
  useEffect(() => {
    if (!workspaceId) return;
    setDefaultApproverIds(workspaces.find((item) => item.id === workspaceId)?.default_approver_account_ids ?? []);
    let active = true;
    setResolvedLimits(null);
    void Promise.all([
      apiRequest<ResourceLimitProfile | null>(`/v1/admin/workspaces/${workspaceId}/limits`, {}, adminKey),
      apiRequest<ResolvedLimits>(`/v1/admin/workspaces/${workspaceId}/resolved-limits`, {}, adminKey),
    ]).then(([profile, resolved]) => {
      if (!active) return;
      setLimits({ calls_per_minute: profile?.calls_per_minute?.toString() ?? "", trace_call_budget: profile?.trace_call_budget?.toString() ?? "", max_trace_depth: profile?.max_trace_depth?.toString() ?? "", max_repeated_signature: profile?.max_repeated_signature?.toString() ?? "" });
      setSavedLimits(profile);
      setResolvedLimits(resolved);
    }).catch(() => undefined);
    return () => { active = false; };
  }, [workspaceId, adminKey, workspaces]);
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!workspaceId) return;
    try {
      const body = Object.fromEntries(Object.entries(limits).map(([key, value]) => [key, value ? Number(value) : null]));
      const [savedProfile, updatedWorkspace] = await Promise.all([
        apiRequest(`/v1/admin/workspaces/${workspaceId}/limits`, { method: "PUT", body: JSON.stringify(body) }, adminKey),
        apiRequest<Workspace>(`/v1/admin/workspaces/${workspaceId}/approvers`, { method: "PUT", body: JSON.stringify({ account_ids: defaultApproverIds }) }, adminKey),
      ]);
      onWorkspacesChange(workspaces.map((item) => item.id === updatedWorkspace.id ? updatedWorkspace : item));
      setSavedLimits(savedProfile as ResourceLimitProfile);
      setResolvedLimits(await apiRequest<ResolvedLimits>(`/v1/admin/workspaces/${workspaceId}/resolved-limits`, {}, adminKey));
      onMessage("工作空间默认审批人和资源限额已保存。");
    } catch (error) { onMessage(error instanceof Error ? error.message : "工作空间限额保存失败"); }
  }
  async function changePassword(event: FormEvent) {
    event.preventDefault();
    if (passwords.next !== passwords.confirm) {
      onMessage("两次输入的新密码不一致。");
      return;
    }
    try {
      await apiRequest("/v1/auth/change-password", { method: "POST", body: JSON.stringify({ current_password: passwords.current, new_password: passwords.next }) }, adminKey);
      setPasswords({ current: "", next: "", confirm: "" });
      onSessionEnded("密码已修改，原有会话已失效，请重新登录。");
    } catch (error) { onMessage(error instanceof Error ? error.message : "密码修改失败"); }
  }
  return (
    <section className="workspace-panel governance-page system-page">
      <GovernanceSectionHeader
        title="运行概况"
        description="查看治理台连接状态，并配置当前工作空间继承的默认资源边界。"
        actions={<span className="status-badge active"><span className="status-indicator active" />治理台已连接</span>}
      />
      <div className="system-summary">
        <article className="system-metric"><span>工作空间总数</span><strong>{workspaces.length}</strong><small>已登记的隔离治理空间</small></article>
        <article className="system-metric"><span>当前上下文</span><strong>{workspaceId ? "已选择" : "未选择"}</strong><small>{workspaceId ? "限额配置作用于当前空间" : "请先创建或选择工作空间"}</small></article>
        <article className="system-metric"><span>身份凭据</span><strong>访问令牌</strong><small>用于当前标签页的治理会话</small></article>
        <article className="system-metric"><span>默认审批</span><strong>{workspaceId ? `${defaultApproverIds.length} 人` : "未配置"}</strong><small>{currentWorkspace ? `应用于 ${currentWorkspace.name}` : "选择空间后配置审批人员"}</small></article>
      </div>
      {workspaceId ? (
        <form className="governance-subsection system-limit-panel" onSubmit={save}>
          <div className="subsection-copy"><h3>工作空间默认设置</h3><p>智能体默认继承审批人员和资源限额，也可以在注册时覆盖审批范围。</p></div>
          <GovernanceField id="system-default-approvers" label="默认审批人" help="当智能体没有单独指定审批人时，需要人工审批的调用会交给这里选择的账号处理。" hint="所选账号将作为当前工作空间的默认审批人员。"><AccountMultiSelect id="system-default-approvers" ariaLabel="空间默认审批人" accounts={accounts} selectedIds={defaultApproverIds} onChange={setDefaultApproverIds} required /></GovernanceField>
          <div className="limit-grid">{Object.entries(limits).map(([key, value]) => <GovernanceField id={`system-${key}`} label={systemLimitLabel(key)} help={systemLimitHelp(key)} hint={resolvedLimits ? `当前生效：${resolvedLimits[systemResolvedKey(key)]}（${savedLimits?.[key as keyof ResourceLimitProfile] != null ? "工作空间设置" : "部署默认值"}）` : "正在读取当前生效值…"} key={key}><input id={`system-${key}`} aria-label={systemLimitLabel(key)} type="number" min="1" value={value} onChange={(event) => setLimits({ ...limits, [key]: event.target.value })} placeholder="使用环境默认值" /></GovernanceField>)}</div>
          <div className="form-actions"><button className="primary-button" disabled={!defaultApproverIds.length}>保存默认设置</button></div>
        </form>
      ) : <GovernanceEmptyState title="尚未选择工作空间" description="系统状态仍可查看；创建或选择工作空间后，可以在这里配置默认资源限额。" />}
      <form className="governance-subsection account-password-panel" onSubmit={changePassword}>
        <div className="subsection-copy"><h3>修改登录密码</h3><p>修改成功后，当前账号的所有既有登录会话都会立即失效。</p></div>
        <div className="limit-grid password-grid"><GovernanceField id="current-password" label="当前密码" help="用于确认是当前账号本人发起修改。"><input id="current-password" type="password" autoComplete="current-password" required value={passwords.current} onChange={(event) => setPasswords({ ...passwords, current: event.target.value })} /></GovernanceField><GovernanceField id="new-password" label="新密码" help="新密码至少 10 个字符，建议混合使用字母、数字和符号。"><input id="new-password" type="password" autoComplete="new-password" required minLength={10} value={passwords.next} onChange={(event) => setPasswords({ ...passwords, next: event.target.value })} /></GovernanceField><GovernanceField id="confirm-password" label="确认新密码" help="再次输入新密码，确保两次内容完全一致。"><input id="confirm-password" type="password" autoComplete="new-password" required minLength={10} value={passwords.confirm} onChange={(event) => setPasswords({ ...passwords, confirm: event.target.value })} /></GovernanceField></div>
        <div className="form-actions"><button className="primary-button">修改密码</button></div>
      </form>
    </section>
  );
}

function systemLimitLabel(key: string) {
  return ({ calls_per_minute: "工作空间每分钟调用数", trace_call_budget: "默认单链路调用预算", max_trace_depth: "默认最大链路深度", max_repeated_signature: "默认重复调用上限" } as Record<string, string>)[key] ?? key;
}

function systemResolvedKey(key: string): keyof ResolvedLimits {
  return key === "calls_per_minute" ? "workspace_calls_per_minute" : key as keyof ResolvedLimits;
}

function systemLimitHelp(key: string) {
  return ({
    calls_per_minute: "限制当前工作空间内所有智能体每分钟可以发起的工具调用总数。",
    trace_call_budget: "限制单条因果链中允许包含的工具调用总数，包括子调用、重试和补偿调用。",
    max_trace_depth: "限制父子工具调用能够递归嵌套的最大层数，用于防止无限调用链。",
    max_repeated_signature: "限制同一链路中相同工具和相同参数组合可以重复出现的次数。",
  } as Record<string, string>)[key] ?? "配置当前工作空间默认继承的资源边界。";
}

function readSessionValue(key: string) {
  try {
    return window.sessionStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function writeSessionValue(key: string, value: string) {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // The console remains usable for the current render when session storage is blocked.
  }
}

function removeSessionValue(key: string) {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // The console remains usable for the current render when session storage is blocked.
  }
}

function clearConsoleSession() {
  try {
    Object.values(sessionKeys).forEach((key) => window.sessionStorage.removeItem(key));
  } catch {
    // Storage can be unavailable in hardened browser contexts; React state is still cleared.
  }
}

function NavigationIcon({ tab }: { tab: Tab }) {
  const paths: Record<Tab, React.ReactNode> = {
    Agent: <><circle cx="12" cy="8" r="3" /><path d="M6.5 19c.8-3.2 2.7-5 5.5-5s4.7 1.8 5.5 5" /></>,
    审批: <><rect x="5" y="4" width="14" height="16" rx="2" /><path d="M9 4.5V3h6v1.5M8.5 12l2.2 2.2 4.8-5" /></>,
    工具: <><path d="M14.7 6.3a4 4 0 0 0-5 5L4 17l3 3 5.7-5.7a4 4 0 0 0 5-5l-2.4 2.4-3-3z" /></>,
    策略: <><path d="M12 3l7 3v5c0 4.5-2.7 7.8-7 10-4.3-2.2-7-5.5-7-10V6z" /><path d="M9 12l2 2 4-4" /></>,
    审计: <><circle cx="10.5" cy="10.5" r="5.5" /><path d="M14.5 14.5L20 20M8 11l1.7 1.7L13 9.5" /></>,
    系统: <><path d="M4 7h10M18 7h2M4 17h2M10 17h10M8 4v6M16 14v6" /></>,
  };
  return <svg className="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[tab]}</svg>;
}

function ChevronIcon() {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6" /></svg>;
}

function ExitIcon() {
  return <svg className="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M10 5H5v14h5M14 8l4 4-4 4M18 12H9" /></svg>;
}

function tabsTitle(tab: Tab) {
  return ({ Agent: "智能体控制台", 审批: "审批中心", 工具: "工具注册表", 策略: "访问策略", 审计: "调用与审计", 系统: "系统设置" } as Record<Tab, string>)[tab];
}

function tabLabel(tab: Tab) {
  return tab === "Agent" ? "智能体" : tab;
}

export default App;
