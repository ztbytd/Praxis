import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { apiRequest } from "../api";
import AccountMultiSelect from "./AccountMultiSelect";
import ModalDialog from "./ModalDialog";
import SelectMenu from "./SelectMenu";
import {
  auditEventLabel,
  auditSourceLabel,
  localizeAgentTerm,
  reasonCodeLabel,
  statusLabel,
  approvalReasonLabel,
  callStatusLabel,
  callStatusTone,
  validationCheckLabel,
} from "../presentation";
import type {
  Account,
  Agent,
  AgentRegistration,
  AgentValidation,
  Approval,
  AuditEvent,
  EffectivePermission,
  ResourceLimitProfile,
  ResolvedLimits,
  ToolCall,
  Tool,
  Trace,
} from "../types";
import TraceDiagram from "./TraceDiagram";

type Props = {
  workspaceId: string;
  adminKey: string;
  accounts?: Account[];
  initialAgentData?: { workspaceId: string; agents: Agent[] };
  onOpenPolicies?: () => void;
  onMessage: (value: string) => void;
};

type DetailTab = "概览" | "校验" | "权限" | "策略" | "限额" | "审批" | "调用链" | "审计";
const detailTabs: DetailTab[] = ["概览", "校验", "权限", "策略", "限额", "审批", "调用链", "审计"];

const emptyLimits = {
  calls_per_minute: "",
  trace_call_budget: "",
  max_trace_depth: "",
  max_repeated_signature: "",
};

export default function AgentPanel({
  workspaceId,
  adminKey,
  accounts = [],
  initialAgentData,
  onOpenPolicies,
  onMessage,
}: Props) {
  const initialAgents = initialAgentData?.workspaceId === workspaceId ? initialAgentData.agents : [];
  const initialAgent = initialAgents.find((agent) => agent.status !== "ARCHIVED") ?? null;
  const initialWorkspaceRef = useRef(workspaceId);
  const hydratedAgentDataRef = useRef(initialAgentData);
  const [agents, setAgents] = useState<Agent[]>(initialAgents);
  const [agentsLoaded, setAgentsLoaded] = useState(initialAgentData?.workspaceId === workspaceId);
  const [selected, setSelected] = useState<Agent | null>(initialAgent);
  const [detailTab, setDetailTab] = useState<DetailTab>("概览");
  const [loadingTab, setLoadingTab] = useState<DetailTab | null>(null);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [showRegister, setShowRegister] = useState(false);
  const [showAdvancedRegistration, setShowAdvancedRegistration] = useState(false);
  const [showArchiveConfirm, setShowArchiveConfirm] = useState(false);
  const [archiveConfirmation, setArchiveConfirmation] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [credential, setCredential] = useState<AgentRegistration["credential"] | null>(null);
  const [credentialAgent, setCredentialAgent] = useState<Agent | null>(null);
  const [validation, setValidation] = useState<AgentValidation | null>(null);
  const [permissions, setPermissions] = useState<EffectivePermission[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [calls, setCalls] = useState<ToolCall[]>([]);
  const [tools, setTools] = useState<Tool[]>([]);
  const [trace, setTrace] = useState<Trace | null>(null);
  const traceRef = useRef<HTMLDivElement>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [roles, setRoles] = useState(initialAgent?.roles.join(", ") ?? "");
  const [limits, setLimits] = useState(emptyLimits);
  const [savedLimits, setSavedLimits] = useState<ResourceLimitProfile | null>(null);
  const [workspaceLimits, setWorkspaceLimits] = useState<ResourceLimitProfile | null>(null);
  const [resolvedLimits, setResolvedLimits] = useState<ResolvedLimits | null>(null);
  const [registerForm, setRegisterForm] = useState({
    slug: "",
    name: "",
    description: "",
    roles: "agent_operator",
    expires: "900",
    callsPerMinute: "",
    traceBudget: "",
    maxDepth: "",
    repeatLimit: "",
    approverMode: "INHERIT" as Agent["approver_mode"],
    approverAccountIds: [] as string[],
  });

  useEffect(() => {
    if (trace && window.matchMedia?.("(max-width: 680px)").matches) {
      traceRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [trace]);

  useEffect(() => {
    if (initialWorkspaceRef.current === workspaceId && initialAgentData?.workspaceId === workspaceId) return;
    if (hydratedAgentDataRef.current !== initialAgentData && initialAgentData?.workspaceId === workspaceId) {
      hydratedAgentDataRef.current = initialAgentData;
      initialWorkspaceRef.current = workspaceId;
      const nextAgent = initialAgentData.agents.find((agent) => agent.status !== "ARCHIVED") ?? null;
      setAgents(initialAgentData.agents);
      setSelected(nextAgent);
      setRoles(nextAgent?.roles.join(", ") ?? "");
      setAgentsLoaded(true);
      return;
    }
    initialWorkspaceRef.current = workspaceId;
    setSelected(null);
    setAgents([]);
    setAgentsLoaded(false);
    if (!workspaceId) return;
    let active = true;
    void apiRequest<Agent[]>(
      `/v1/admin/agents?workspace_id=${encodeURIComponent(workspaceId)}&include_archived=true`,
      {},
      adminKey,
    ).then((data) => {
      if (!active) return;
      setAgents(data);
      const initialAgent = data.find((agent) => agent.status !== "ARCHIVED") ?? null;
      setSelected(initialAgent);
      setRoles(initialAgent?.roles.join(", ") ?? "");
      setAgentsLoaded(true);
    }).catch(() => {
      if (!active) return;
      setAgents([]);
      setAgentsLoaded(true);
    });
    return () => { active = false; };
  }, [workspaceId, adminKey, initialAgentData]);

  async function loadAgents() {
    setPendingAction("refresh");
    try {
      const data = await apiRequest<Agent[]>(
        `/v1/admin/agents?workspace_id=${encodeURIComponent(workspaceId)}&include_archived=true`,
        {},
        adminKey,
      );
      setAgents(data);
      const available = data.filter((agent) => statusFilter ? agent.status === statusFilter : agent.status !== "ARCHIVED");
      const nextSelected = selected ? available.find((item) => item.id === selected.id) ?? available[0] ?? null : available[0] ?? null;
      setSelected(nextSelected);
      setRoles(nextSelected?.roles.join(", ") ?? "");
      onMessage(data.length ? `已加载 ${data.length} 个智能体。` : "当前工作空间还没有智能体。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "智能体加载失败");
    } finally {
      setPendingAction((current) => current === "refresh" ? null : current);
    }
  }

  async function registerAgent(event: FormEvent) {
    event.preventDefault();
    setPendingAction("register");
    try {
      const result = await apiRequest<AgentRegistration>(
        "/v1/admin/agents/register",
        {
          method: "POST",
          body: JSON.stringify({
            workspace_id: workspaceId,
            slug: registerForm.slug,
            name: registerForm.name,
            description: registerForm.description,
            roles: splitRoles(registerForm.roles),
            expires_in_seconds: Number(registerForm.expires),
            limits: registrationLimits(registerForm),
            approver_mode: registerForm.approverMode,
            approver_account_ids: registerForm.approverAccountIds,
          }),
        },
        adminKey,
      );
      setAgents((current) => [...current, result.agent].sort((a, b) => a.name.localeCompare(b.name)));
      setSelected(result.agent);
      setRoles(result.agent.roles.join(", "));
      setCredentialAgent(result.agent);
      setCredential(result.credential);
      setShowRegister(false);
      setRegisterForm({ slug: "", name: "", description: "", roles: "agent_operator", expires: "900", callsPerMinute: "", traceBudget: "", maxDepth: "", repeatLimit: "", approverMode: "INHERIT", approverAccountIds: [] });
      onMessage("智能体注册成功。请立即保存一次性凭据。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "智能体注册失败");
    } finally {
      setPendingAction((current) => current === "register" ? null : current);
    }
  }

  function selectAgent(agent: Agent) {
    setSelected(agent);
    setRoles(agent.roles.join(", "));
    setDetailTab("概览");
    setTrace(null);
  }

  async function updateStatus() {
    if (!selected) return;
    const nextStatus = selected.status === "ACTIVE" ? "DISABLED" : "ACTIVE";
    setPendingAction("status");
    try {
      const updated = await apiRequest<Agent>(
        `/v1/admin/agents/${selected.id}?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "PATCH", body: JSON.stringify({ status: nextStatus }) },
        adminKey,
      );
      replaceAgent(updated);
      onMessage(nextStatus === "DISABLED" ? "智能体已禁用，已有 JWT 将立即失效。" : "智能体已启用。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "状态更新失败");
    } finally {
      setPendingAction((current) => current === "status" ? null : current);
    }
  }

  async function archiveAgent(event: FormEvent) {
    event.preventDefault();
    if (!selected || archiveConfirmation !== selected.slug) return;
    setPendingAction("archive");
    try {
      const archived = await apiRequest<Agent>(
        `/v1/admin/agents/${selected.id}/archive?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "POST" },
        adminKey,
      );
      replaceAgent(archived);
      setStatusFilter("ARCHIVED");
      setArchiveConfirmation("");
      setShowArchiveConfirm(false);
      onMessage("智能体已归档，凭据与未处理审批均已失效；历史治理证据已保留。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "智能体归档失败");
    } finally {
      setPendingAction((current) => current === "archive" ? null : current);
    }
  }

  function changeStatusFilter(value: string) {
    setStatusFilter(value);
    const candidates = agents.filter((agent) => value ? agent.status === value : agent.status !== "ARCHIVED");
    if (!selected || !candidates.some((agent) => agent.id === selected.id)) {
      const next = candidates[0] ?? null;
      setSelected(next);
      setRoles(next?.roles.join(", ") ?? "");
      setDetailTab("概览");
    }
  }

  async function saveRoles() {
    if (!selected) return;
    setPendingAction("roles");
    try {
      const updated = await apiRequest<Agent>(
        `/v1/admin/agents/${selected.id}/roles?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "PUT", body: JSON.stringify({ roles: splitRoles(roles) }) },
        adminKey,
      );
      replaceAgent(updated);
      onMessage("智能体角色已更新，新权限将在下一次请求生效。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "角色更新失败");
    } finally {
      setPendingAction((current) => current === "roles" ? null : current);
    }
  }

  async function issueCredential() {
    if (!selected) return;
    setPendingAction("credential");
    try {
      const next = await apiRequest<AgentRegistration["credential"]>(
        `/v1/admin/principals/${selected.id}/access-token`,
        { method: "POST", body: JSON.stringify({ workspace_id: workspaceId, expires_in_seconds: 900 }) },
        adminKey,
      );
      setCredentialAgent(selected);
      setCredential(next);
      onMessage("新凭据已签发。旧凭据不会被页面保存或展示。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "凭据签发失败");
    } finally {
      setPendingAction((current) => current === "credential" ? null : current);
    }
  }

  async function openTab(tab: DetailTab) {
    if (!selected) return;
    setDetailTab(tab);
    setLoadingTab(tab === "概览" ? null : tab);
    try {
      if (tab === "校验") {
        setValidation(null);
        setValidation(await apiRequest<AgentValidation>(agentPath(selected.id, "validation"), {}, adminKey));
      } else if (tab === "权限") {
        setPermissions([]);
        setPermissions(await apiRequest<EffectivePermission[]>(agentPath(selected.id, "permissions"), {}, adminKey));
      } else if (tab === "策略") {
        setPermissions([]);
        setPermissions(await apiRequest<EffectivePermission[]>(agentPath(selected.id, "permissions"), {}, adminKey));
      } else if (tab === "限额") {
        setResolvedLimits(null);
        const [profile, workspaceProfile, validationData] = await Promise.all([
          apiRequest<ResourceLimitProfile | null>(agentPath(selected.id, "limits"), {}, adminKey),
          apiRequest<ResourceLimitProfile | null>(`/v1/admin/workspaces/${workspaceId}/limits`, {}, adminKey),
          apiRequest<AgentValidation>(agentPath(selected.id, "validation"), {}, adminKey),
        ]);
        setLimits(profile ? stringifyLimits(profile) : emptyLimits);
        setSavedLimits(profile);
        setWorkspaceLimits(workspaceProfile);
        setResolvedLimits(validationData.resolved_limits);
      } else if (tab === "审批") {
        setApprovals([]);
        setApprovals(await apiRequest<Approval[]>(`/v1/approvals?workspace_id=${encodeURIComponent(workspaceId)}&requester_principal_id=${selected.id}`, {}, adminKey));
      } else if (tab === "调用链") {
        setCalls([]);
        setTrace(null);
        const [callRecords, toolRecords] = await Promise.all([
          apiRequest<ToolCall[]>(agentPath(selected.id, "tool-calls"), {}, adminKey),
          apiRequest<Tool[]>(`/v1/admin/tools?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey),
        ]);
        setCalls(callRecords);
        setTools(toolRecords);
      } else if (tab === "审计") {
        setEvents([]);
        setEvents(await apiRequest<AuditEvent[]>(`/v1/admin/audit-events?workspace_id=${encodeURIComponent(workspaceId)}&aggregate_id=${selected.id}`, {}, adminKey));
      }
    } catch (error) {
      onMessage(error instanceof Error ? error.message : `${tab}加载失败`);
    } finally {
      setLoadingTab((current) => current === tab ? null : current);
    }
  }

  async function saveLimits(event: FormEvent) {
    event.preventDefault();
    if (!selected) return;
    setPendingAction("limits");
    try {
      const profile = await apiRequest<ResourceLimitProfile>(
        agentPath(selected.id, "limits"),
        { method: "PUT", body: JSON.stringify(parseLimits(limits)) },
        adminKey,
      );
      setLimits(stringifyLimits(profile));
      setSavedLimits(profile);
      const validationData = await apiRequest<AgentValidation>(agentPath(selected.id, "validation"), {}, adminKey);
      setResolvedLimits(validationData.resolved_limits);
      onMessage("智能体限额已保存并立即参与运行时判定。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "限额保存失败");
    } finally {
      setPendingAction((current) => current === "limits" ? null : current);
    }
  }

  async function loadTrace(traceId: string) {
    const action = `trace:${traceId}`;
    setPendingAction(action);
    try {
      setTrace(await apiRequest<Trace>(`/v1/admin/traces/${traceId}?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey));
      onMessage("完整调用因果链已加载。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "调用链加载失败");
    } finally {
      setPendingAction((current) => current === action ? null : current);
    }
  }

  function agentPath(agentId: string, suffix: string) {
    return `/v1/admin/agents/${agentId}/${suffix}?workspace_id=${encodeURIComponent(workspaceId)}`;
  }

  function replaceAgent(agent: Agent) {
    setSelected(agent);
    setAgents((current) => current.map((item) => (item.id === agent.id ? agent : item)));
  }

  const normalizedSearch = search.trim().toLocaleLowerCase();
  const visibleAgents = agents.filter((agent) => {
    const matchesSearch = !normalizedSearch
      || agent.name.toLocaleLowerCase().includes(normalizedSearch)
      || agent.slug.toLocaleLowerCase().includes(normalizedSearch);
    const matchesStatus = statusFilter ? agent.status === statusFilter : agent.status !== "ARCHIVED";
    return matchesSearch && matchesStatus;
  });

  return (
    <section className={!agentsLoaded ? "agent-loading-surface" : !agents.length ? "agent-onboarding" : "agent-console"}>
      {!agentsLoaded ? (
        <div className="agent-loading" role="status">
          <span className="loading-ring" />
          <h2>正在加载智能体</h2>
          <p>正在读取当前工作空间的治理身份。</p>
        </div>
      ) : !agents.length ? (
        <>
          <div className="agent-onboarding-copy">
            <div className="agent-starter-icon"><AgentStarterIcon /></div>
            <p className="onboarding-label">首次接入</p>
            <h2>开始治理第一个智能体</h2>
            <p>注册后，系统会为智能体建立独立治理身份，并立即签发用于接入的短期凭据。</p>
            <button className="primary-button onboarding-action" onClick={() => setShowRegister(true)}>注册第一个智能体</button>
            <p className="credential-reminder">访问令牌只展示一次。关闭凭据窗口后无法再次查看，请及时安全保存。</p>
          </div>
          <ol className="agent-onboarding-steps">
            <li><span>01</span><div><strong>创建治理身份</strong><p>填写稳定标识、显示名称和职责描述。</p></div></li>
            <li><span>02</span><div><strong>配置治理边界</strong><p>设置初始角色、调用限额以及允许使用的工具。</p></div></li>
            <li><span>03</span><div><strong>保存接入凭据</strong><p>复制智能体编号、工作空间编号和一次性访问令牌。</p></div></li>
          </ol>
        </>
      ) : (
        <>
      <aside className="agent-sidebar">
        <div className="agent-directory-header">
          <div><h2>智能体列表</h2><span>{visibleAgents.length} 个</span></div>
          <div className="panel-actions">
            <button disabled={pendingAction === "refresh"} aria-busy={pendingAction === "refresh"} onClick={() => void loadAgents()}>{pendingAction === "refresh" ? "正在刷新…" : "刷新"}</button>
            <button className="primary-button" onClick={() => setShowRegister(true)}>注册智能体</button>
          </div>
        </div>
        <div className="agent-filters">
          <input aria-label="搜索智能体" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索名称或标识" />
          <SelectMenu ariaLabel="智能体状态" value={statusFilter} onChange={changeStatusFilter} options={[{ value: "", label: "全部状态" }, { value: "ACTIVE", label: "正常" }, { value: "DISABLED", label: "已禁用" }, { value: "ARCHIVED", label: "已归档" }]} />
        </div>
        <div className="agent-list">
          {visibleAgents.map((agent) => (
            <button key={agent.id} className={selected?.id === agent.id ? "agent-item active" : "agent-item"} onClick={() => selectAgent(agent)}>
              <span className={`status-indicator ${agent.status.toLowerCase()}`} />
              <span><strong>{agent.name}</strong><code>{agent.slug}</code></span>
              <small className="agent-state">{agentStatusLabel(agent.status)}</small>
            </button>
          ))}
          {!visibleAgents.length && <AgentEmptyState compact title="未找到智能体" description="请调整名称、标识或状态筛选条件。" />}
        </div>
      </aside>

      <div className="agent-detail">
        {!selected ? (
          <AgentEmptyState title="请选择一个智能体" description="选择列表中的智能体，或先注册新的治理身份。" />
        ) : (
          <>
            <header className="agent-title">
              <div>
                <div className="agent-technical-id"><span>智能体标识</span><code>{selected.slug}</code></div>
                <h2>{selected.name}</h2>
                <p>{selected.description || "尚未填写职责描述。"}</p>
              </div>
              <span className={`status-badge ${selected.status.toLowerCase()}`}>{agentStatusLabel(selected.status)}</span>
            </header>
            <nav className="detail-tabs" aria-label="智能体详情">{detailTabs.map((item) => <button key={item} className={detailTab === item ? "active" : ""} onClick={() => void openTab(item)}>{detailTabLabel(item)}</button>)}</nav>
            <div className="agent-tab-body">
              {loadingTab === detailTab ? (
                <div className="agent-tab-loading" role="status"><span className="loading-ring" /><p>正在加载{detailTab}数据</p></div>
              ) : (
                <>
                  {detailTab === "概览" && <>
                    <AgentTabHeader title="治理身份" description="查看身份标识、所属空间和当前凭据状态。" />
                    <div className="detail-grid identity-grid">
                      <article className="metric-card"><span>当前状态</span><strong>{agentStatusLabel(selected.status)}</strong></article>
                      <article className="metric-card"><span>策略角色</span><strong>{selected.roles.map(agentRoleLabel).join(" · ")}</strong></article>
                      <article className="metric-card"><span>访问令牌</span><strong>仅在签发时显示</strong></article>
                    </div>
                    <details className="technical-details identity-technical-details"><summary>查看智能体与工作空间编号</summary><dl><div><dt>智能体编号</dt><dd><code>{selected.id}</code></dd></div><div><dt>工作空间编号</dt><dd><code>{selected.workspace_id}</code></dd></div></dl></details>
                    <section className="agent-settings-card">
                      <div className="agent-settings-copy"><h3>接入凭据与状态</h3><p>{selected.status === "ARCHIVED" ? "该智能体已归档，不能签发凭据或重新启用。" : "可重新签发 15 分钟有效的访问令牌；禁用后，已有令牌立即失效。"}</p></div>
                      {selected.status !== "ARCHIVED" && <div className="detail-actions"><button disabled={pendingAction === "credential"} aria-busy={pendingAction === "credential"} onClick={() => void issueCredential()}>{pendingAction === "credential" ? "正在签发…" : "签发访问令牌"}</button><button className={selected.status === "ACTIVE" ? "danger-button" : "primary-button"} disabled={pendingAction === "status"} aria-busy={pendingAction === "status"} onClick={() => void updateStatus()}>{pendingAction === "status" ? "正在更新…" : selected.status === "ACTIVE" ? "禁用智能体" : "启用智能体"}</button></div>}
                    </section>
                    <section className="agent-settings-card role-settings">
                      <div className="agent-settings-copy"><h3>策略角色</h3><p>角色是策略匹配标签，多个角色请使用英文逗号分隔。</p></div>
                      <div className="role-editor"><label className="field"><span>角色</span><input disabled={selected.status === "ARCHIVED"} value={roles} onChange={(event) => setRoles(event.target.value)} /></label><button disabled={selected.status === "ARCHIVED" || pendingAction === "roles"} aria-busy={pendingAction === "roles"} onClick={() => void saveRoles()}>{pendingAction === "roles" ? "正在保存…" : "保存角色"}</button></div>
                    </section>
                    {selected.status !== "ARCHIVED" && <section className="agent-danger-zone">
                      <div><h3>归档智能体</h3><p>永久停止该身份，关闭未处理审批并保留全部调用和审计记录。归档后不可恢复。</p></div>
                      <button className="danger-button" onClick={() => { setArchiveConfirmation(""); setShowArchiveConfirm(true); }}>归档智能体</button>
                    </section>}
                  </>}
                  {detailTab === "校验" && <>
                    <AgentTabHeader title="接入校验" description="确认身份、角色、凭据配置和工具权限是否满足接入条件。" />
                    {validation ? <div className="check-list">
                      <div className="validation-summary">
                        <article><span>总体状态</span><strong>{statusLabel(validation.status)}</strong></article>
                        <article><span>可用工具</span><strong>{validation.accessible_tool_count}</strong></article>
                        <article><span>最近调用</span><strong>{validation.recent_call_count}</strong></article>
                        <article><span>拒绝 / 失败</span><strong>{validation.recent_denied_count} / {validation.recent_failed_count}</strong></article>
                      </div>
                      {validation.checks.map((check) => <article key={check.code} className={check.passed ? "check-card passed" : "check-card failed"}><span className="check-result">{check.passed ? "通过" : "未通过"}</span><div><strong className="check-name">{validationCheckLabel(check.code)}</strong><p>{localizeAgentTerm(check.message)}</p></div></article>)}
                    </div> : <AgentEmptyState title="暂无校验数据" description="重新进入此标签可发起接入校验。" />}
                  </>}
                  {detailTab === "权限" && <>
                    <AgentTabHeader title="有效工具权限" description="展示当前策略计算后，该智能体对各工具实际拥有的权限。" />
                    {permissions.length ? <div className="record-list">{permissions.map((permission) => <article className="record-card permission-row" key={permission.tool_id}><div><h3>{permission.tool_name}</h3><small>{permission.tool_slug} · 版本 {permission.tool_version}</small></div><div><span className={`permission ${permission.outcome.toLowerCase()}`}>{statusLabel(permission.outcome)}</span><small>{reasonCodeLabel(permission.reason_code)}</small><details className="technical-details"><summary>判定代码</summary><code>{permission.reason_code}</code></details></div></article>)}</div> : <AgentEmptyState title="暂无有效权限" description="请先发布工具，并在访问策略中为该智能体角色配置规则。" action={onOpenPolicies && <button type="button" onClick={onOpenPolicies}>前往访问策略</button>} />}
                  </>}
                  {detailTab === "策略" && <>
                    <AgentTabHeader title="策略计算结果" description="按工具查看最终决策、判定代码以及命中的策略版本。" />
                    {permissions.length ? <div className="record-list policy-result-list">{permissions.map((permission) => <article className="record-card permission-row" key={permission.tool_id}><div><h3>{permission.tool_name}</h3><p>{reasonCodeLabel(permission.reason_code)}</p><details className="technical-details"><summary>查看判定与策略版本</summary><code>{permission.reason_code}</code><small>命中策略版本：{permission.matched_policy_version_ids.join(" · ") || "默认规则"}</small></details></div><span className={`permission ${permission.outcome.toLowerCase()}`}>{statusLabel(permission.outcome)}</span></article>)}</div> : <AgentEmptyState title="暂无策略结果" description="当前没有已发布工具，或尚未形成可展示的策略决策。" />}
                  </>}
                  {detailTab === "限额" && <>
                    <AgentTabHeader title="资源限额" description="为当前智能体设置独立上限；留空字段将继承工作空间配置。" />
                    <form className="limit-grid agent-limit-panel" onSubmit={saveLimits}>{Object.entries(limits).map(([key, value]) => <label className="field" key={key}><span>{limitLabel(key)}</span><input disabled={selected.status === "ARCHIVED"} type="number" inputMode="numeric" min="1" value={value} onChange={(event) => setLimits({ ...limits, [key]: event.target.value })} placeholder="继承工作空间" /><small>{resolvedLimits ? `当前生效：${resolvedLimits[agentResolvedKey(key)]}（${limitSource(key, savedLimits, workspaceLimits)}）` : "正在读取当前生效值…"}</small>{key === "calls_per_minute" && resolvedLimits && <small>工作空间总上限：{resolvedLimits.workspace_calls_per_minute} 次/分钟</small>}</label>)}<div className="limit-actions"><p>{selected.status === "ARCHIVED" ? "已归档智能体的限额仅供历史查阅。" : "生效顺序：智能体配置 → 工作空间配置 → 部署默认值"}</p><button className="primary-button" disabled={selected.status === "ARCHIVED" || pendingAction === "limits"} aria-busy={pendingAction === "limits"}>{pendingAction === "limits" ? "正在保存…" : "保存限额"}</button></div></form>
                  </>}
                  {detailTab === "审批" && <>
                    <AgentTabHeader title="相关审批" description="查看由该智能体发起的工具调用审批及处理状态。" />
                    {approvals.length ? <div className="record-list">{approvals.map((approval) => <article className="record-card approval-summary-card" key={approval.id}><div><span className={`status-badge ${approval.status.toLowerCase()}`}>{statusLabel(approval.status)}</span><h3>{approval.tool_name || "未命名工具"}</h3><p>{approvalReasonLabel(approval.request_reason)}</p></div><dl><div><dt>调用编号</dt><dd><code title={approval.call_id}>{approval.call_id.slice(0, 8)}</code></dd></div><div><dt>{approval.decided_at ? "决定时间" : approval.status === "EXPIRED" ? "过期时间" : "到期时间"}</dt><dd>{new Date(approval.decided_at || approval.expires_at).toLocaleString("zh-CN")}</dd></div></dl></article>)}</div> : <AgentEmptyState title="暂无审批记录" description="需要人工确认的工具调用会显示在这里。" />}
                  </>}
                  {detailTab === "调用链" && <>
                    <AgentTabHeader title="调用链路" description="选择一次调用，查看父子调用关系和完整因果链。" />
                    {calls.length ? <div className="record-list trace-groups">{groupCalls(calls).map(([traceId, group], index) => <details className="trace-group" key={traceId} open={index === 0 ? true : undefined}><summary><strong>链路 {traceId.slice(0, 8)}</strong><span>{group.length} 次调用 · {group.some((call) => call.status === "FAILED") ? "含失败节点" : "查看调用"}</span></summary><div className="trace-group-calls">{group.map((call) => <button className="call-row" key={call.id} disabled={pendingAction === `trace:${call.trace_id}`} aria-busy={pendingAction === `trace:${call.trace_id}`} onClick={() => void loadTrace(call.trace_id)}><span className={`status-badge ${callStatusTone(call.status, call.policy_reason_code)}`}>{callStatusLabel(call.status, call.environment, call.policy_reason_code)}</span><span><strong>{tools.find((tool) => tool.id === call.tool_id)?.name || `工具 ${call.tool_id.slice(0, 8)}`}</strong><small>调用 {call.id.slice(0, 8)}{call.created_at ? ` · ${new Date(call.created_at).toLocaleString("zh-CN")}` : ""}</small></span></button>)}</div></details>)}</div> : <AgentEmptyState title="暂无调用记录" description="该智能体发起工具调用后，可在这里查看完整因果链。" />}
                    {trace && <div ref={traceRef}><CausalGraph trace={trace} tools={tools} /></div>}
                  </>}
                  {detailTab === "审计" && <>
                    <AgentTabHeader title="身份审计" description="按时间顺序查看该智能体的注册、状态、角色和限额变更记录。" />
                    {events.length ? <div className="timeline agent-audit-timeline">{events.map((event) => <article key={event.id}><span>{event.sequence}</span><div><strong>{auditEventLabel(event.event_type)}</strong><small>{new Date(event.occurred_at).toLocaleString()} · 来源：{auditSourceLabel(event.source)}</small></div></article>)}</div> : <AgentEmptyState title="暂无身份审计记录" description="注册、角色、状态和限额变更后，相关事件会显示在这里。" />}
                  </>}
                </>
              )}
            </div>
          </>
        )}
      </div>
        </>
      )}

      {showRegister && (
        <ModalDialog label="注册智能体" onClose={() => setShowRegister(false)} closeOnEscape={pendingAction !== "register"}>
          <form className="modal-card agent-register-modal" onSubmit={registerAgent}>
            <header className="agent-register-header">
              <div><p className="section-label">创建治理身份</p><h2>注册智能体</h2><p>先填写基本身份；审批人和限额可以沿用工作空间设置。</p></div>
              <button className="modal-close-button" type="button" aria-label="关闭注册智能体" onClick={() => setShowRegister(false)}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
              </button>
            </header>

            <div className="agent-register-body">
              <section className="agent-form-section" aria-labelledby="agent-basic-heading">
                <div className="agent-form-section-heading"><span>01</span><div><h3 id="agent-basic-heading">基本信息</h3><p>用于在治理台、策略和审计记录中识别这个智能体。</p></div></div>
                <div className="agent-registration-grid">
                  <AgentRegistrationField id="agent-slug" label="智能体标识" help="稳定的机器标识，用于接口、策略和审计记录。建议创建后不再修改；必须以小写字母开头，只能包含小写字母、数字、下划线或连字符。" hint="示例：research_agent">
                    <input id="agent-slug" required pattern="[a-z][a-z0-9_-]{2,99}" value={registerForm.slug} onChange={(event) => setRegisterForm({ ...registerForm, slug: event.target.value })} placeholder="research_agent" />
                  </AgentRegistrationField>
                  <AgentRegistrationField id="agent-name" label="显示名称" help="展示给管理员和审批人的名称，不参与策略匹配，可以使用中文。" hint="示例：论文研究助手">
                    <input id="agent-name" required value={registerForm.name} onChange={(event) => setRegisterForm({ ...registerForm, name: event.target.value })} placeholder="论文研究助手" />
                  </AgentRegistrationField>
                  <AgentRegistrationField className="field-span" id="agent-description" label="职责描述" help="描述智能体的用途、职责和不应越过的边界，帮助审批人判断调用意图。" hint="示例：检索论文并整理摘要，只允许使用只读工具">
                    <textarea id="agent-description" rows={3} value={registerForm.description} onChange={(event) => setRegisterForm({ ...registerForm, description: event.target.value })} placeholder="说明智能体的任务范围和使用边界" />
                  </AgentRegistrationField>
                </div>
              </section>

              <section className="agent-form-section" aria-labelledby="agent-identity-heading">
                <div className="agent-form-section-heading"><span>02</span><div><h3 id="agent-identity-heading">身份与凭据</h3><p>角色决定可使用的工具；访问令牌用于接入治理接口。</p></div></div>
                <div className="agent-registration-grid">
                  <AgentRegistrationField id="agent-roles" label="初始角色" help="角色是策略引擎匹配身份的标签。agent_operator 表示可以发起工具调用；多个角色使用英文逗号分隔，例如 agent_operator, researcher。" hint="默认 agent_operator；多个角色用英文逗号分隔">
                    <input id="agent-roles" required value={registerForm.roles} onChange={(event) => setRegisterForm({ ...registerForm, roles: event.target.value })} placeholder="agent_operator" />
                  </AgentRegistrationField>
                  <AgentRegistrationField id="agent-jwt-ttl" label="访问令牌有效期" help="注册完成时签发的访问令牌（JWT）有效时长。到期后可在智能体详情页重新签发。" hint="默认 900 秒，即 15 分钟">
                    <div className="input-with-suffix"><input id="agent-jwt-ttl" type="number" inputMode="numeric" min="60" max="86400" value={registerForm.expires} onChange={(event) => setRegisterForm({ ...registerForm, expires: event.target.value })} /><span>秒</span></div>
                  </AgentRegistrationField>
                </div>
              </section>

              <button type="button" className="advanced-settings-toggle" aria-expanded={showAdvancedRegistration} onClick={() => setShowAdvancedRegistration((current) => !current)}>{showAdvancedRegistration ? "收起审批与限额设置" : "展开审批与限额设置（可选）"}</button>
              {showAdvancedRegistration && <><section className="agent-form-section" aria-labelledby="agent-approval-heading">
                <div className="agent-form-section-heading"><span>03</span><div><h3 id="agent-approval-heading">审批人员</h3><p>决定需要人工审批时，由空间默认审批人还是该智能体的指定人员处理。</p></div></div>
                <div className="agent-registration-grid">
                  <AgentRegistrationField id="agent-approver-mode" label="审批人范围" help="继承使用空间默认审批人；仅指定会覆盖空间默认值；追加允许两组人员审批。" hint="推荐默认继承空间配置">
                    <SelectMenu id="agent-approver-mode" ariaLabel="审批人范围" value={registerForm.approverMode} options={[{ value: "INHERIT", label: "继承空间默认审批人" }, { value: "OVERRIDE", label: "仅使用指定审批人" }, { value: "EXTEND", label: "默认审批人 + 指定审批人" }]} onChange={(approverMode) => setRegisterForm({ ...registerForm, approverMode: approverMode as Agent["approver_mode"], approverAccountIds: approverMode === "INHERIT" ? [] : registerForm.approverAccountIds })} />
                  </AgentRegistrationField>
                  {registerForm.approverMode !== "INHERIT" && <AgentRegistrationField id="agent-approvers" label="指定审批人" help="可从系统已有账号中多选；所选账号会自动加入当前空间。" hint="点击账号即可选择或取消选择">
                    <AccountMultiSelect id="agent-approvers" ariaLabel="指定审批人" accounts={accounts} selectedIds={registerForm.approverAccountIds} onChange={(approverAccountIds) => setRegisterForm({ ...registerForm, approverAccountIds })} required={registerForm.approverMode === "OVERRIDE"} />
                  </AgentRegistrationField>}
                </div>
              </section>

              <section className="agent-form-section" aria-labelledby="agent-limits-heading">
                <div className="agent-form-section-heading"><span>04</span><div><h3 id="agent-limits-heading">资源限额</h3><p>全部可选。留空时依次继承工作空间配置和环境默认值。</p></div></div>
                <div className="agent-registration-grid agent-limit-fields">
                  <AgentRegistrationField id="agent-rate-limit" label="每分钟调用数" help="限制该智能体每分钟最多发起多少次工具调用，用于控制突发流量和资源消耗。" hint="留空＝继承工作空间">
                    <input id="agent-rate-limit" type="number" inputMode="numeric" min="1" value={registerForm.callsPerMinute} onChange={(event) => setRegisterForm({ ...registerForm, callsPerMinute: event.target.value })} placeholder="继承工作空间" />
                  </AgentRegistrationField>
                  <AgentRegistrationField id="agent-trace-budget" label="单链路调用预算" help="同一条调用链路最多允许包含的工具调用总数，包含嵌套调用、重试和补偿调用。" hint="留空＝继承工作空间">
                    <input id="agent-trace-budget" type="number" inputMode="numeric" min="1" value={registerForm.traceBudget} onChange={(event) => setRegisterForm({ ...registerForm, traceBudget: event.target.value })} placeholder="继承工作空间" />
                  </AgentRegistrationField>
                  <AgentRegistrationField id="agent-max-depth" label="最大链路深度" help="限制父子工具调用可以递归嵌套的最大层数，防止智能体形成无限调用链。" hint="留空＝继承工作空间">
                    <input id="agent-max-depth" type="number" inputMode="numeric" min="1" max="100" value={registerForm.maxDepth} onChange={(event) => setRegisterForm({ ...registerForm, maxDepth: event.target.value })} placeholder="继承工作空间" />
                  </AgentRegistrationField>
                  <AgentRegistrationField id="agent-repeat-limit" label="重复调用上限" help="同一条调用链路中，相同工具和相同参数组成的调用签名允许重复出现的最大次数，用于阻止循环调用。" hint="留空＝继承工作空间">
                    <input id="agent-repeat-limit" type="number" inputMode="numeric" min="1" max="20" value={registerForm.repeatLimit} onChange={(event) => setRegisterForm({ ...registerForm, repeatLimit: event.target.value })} placeholder="继承工作空间" />
                  </AgentRegistrationField>
                </div>
              </section></>}
            </div>

            <footer className="agent-register-actions">
              <p>注册后，访问令牌只展示一次，请立即安全保存。</p>
              <div><button type="button" onClick={() => setShowRegister(false)}>取消</button><button className="primary-button agent-register-submit" disabled={pendingAction === "register" || (registerForm.approverMode === "OVERRIDE" && !registerForm.approverAccountIds.length)} aria-busy={pendingAction === "register"}>{pendingAction === "register" ? "正在注册…" : "注册并签发凭据"}</button></div>
            </footer>
          </form>
        </ModalDialog>
      )}
      {showArchiveConfirm && selected && (
        <ModalDialog label="归档智能体" onClose={() => setShowArchiveConfirm(false)} closeOnEscape={pendingAction !== "archive"}>
          <form className="modal-card archive-confirm-card" onSubmit={archiveAgent}>
            <header><div><p className="section-label">不可逆操作</p><h2>归档“{selected.name}”</h2></div><button type="button" className="modal-close-button" aria-label="关闭归档确认" onClick={() => setShowArchiveConfirm(false)}>×</button></header>
            <p>归档后，该智能体不能重新启用、签发凭据或修改治理配置；未处理审批会被关闭，历史调用与审计记录继续保留。</p>
            <label className="field"><span>输入智能体标识 <code>{selected.slug}</code> 以确认</span><input autoFocus value={archiveConfirmation} onChange={(event) => setArchiveConfirmation(event.target.value)} placeholder={selected.slug} /></label>
            <div className="archive-confirm-actions"><button type="button" onClick={() => setShowArchiveConfirm(false)}>取消</button><button className="danger-button" disabled={archiveConfirmation !== selected.slug || pendingAction === "archive"} aria-busy={pendingAction === "archive"}>{pendingAction === "archive" ? "正在归档…" : "确认归档"}</button></div>
          </form>
        </ModalDialog>
      )}
      {credential && credentialAgent && <CredentialModal agent={credentialAgent} credential={credential} onClose={() => { setCredential(null); setCredentialAgent(null); }} onMessage={onMessage} />}
    </section>
  );
}

function AgentTabHeader({ title, description }: { title: string; description: string }) {
  return <header className="agent-tab-header"><div><h3>{title}</h3><p>{description}</p></div></header>;
}

function AgentEmptyState({ title, description, compact = false, action }: { title: string; description: string; compact?: boolean; action?: ReactNode }) {
  return <div className={compact ? "agent-empty-state compact" : "agent-empty-state"}><span aria-hidden="true">—</span><h3>{title}</h3><p>{description}</p>{action}</div>;
}

function AgentStarterIcon() {
  return (
    <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="16" cy="11" r="5" />
      <path d="M7 27c1.3-6 4.3-9 9-9s7.7 3 9 9M24 5v6M21 8h6" />
    </svg>
  );
}

function AgentRegistrationField({ id, label, help, hint, className = "", children }: { id: string; label: string; help: string; hint: string; className?: string; children: ReactNode }) {
  const helpId = `${id}-help`;
  return (
    <div className={`field agent-registration-field ${className}`.trim()}>
      <div className="field-label-row">
        <label htmlFor={id}>{label}</label>
        <span className="field-help">
          <button type="button" className="field-help-trigger" aria-label={`${label}填写说明`} aria-describedby={helpId}>?</button>
          <span className="field-help-content" id={helpId} role="tooltip">{help}</span>
        </span>
      </div>
      {children}
      <small>{hint}</small>
    </div>
  );
}

function agentStatusLabel(status: Agent["status"]) {
  if (status === "ACTIVE") return "正常";
  if (status === "DISABLED") return "已禁用";
  return "已归档";
}

function CredentialModal({ agent, credential, onClose, onMessage }: { agent: Agent; credential: AgentRegistration["credential"]; onClose: () => void; onMessage: (value: string) => void }) {
  async function copy(value: string, label: string) {
    await navigator.clipboard.writeText(value);
    onMessage(`${label} 已复制。`);
  }
  const environment = `PRAXIS_BASE_URL=${window.location.origin}/api\nPRAXIS_WORKSPACE_ID=${agent.workspace_id}\nPRAXIS_PRINCIPAL_ID=${agent.id}\nPRAXIS_ACCESS_TOKEN=${credential.access_token}`;
  return <ModalDialog label="一次性智能体凭据" onClose={onClose} closeOnEscape={false}><div className="modal-card credential-card"><h2>立即保存智能体凭据</h2><p className="warning-copy">关闭此窗口后，访问令牌将无法再次查看，需要时只能重新签发。</p><CredentialRow label="智能体编号" value={agent.id} onCopy={copy} /><CredentialRow label="工作空间编号" value={agent.workspace_id} onCopy={copy} /><CredentialRow label="访问令牌" value={credential.access_token} onCopy={copy} secret /><details className="technical-details"><summary>查看接入环境变量模板</summary><div className="environment-template"><div><span>环境变量模板</span><button onClick={() => void copy(environment, "环境变量模板")}>复制完整模板</button></div><pre>{environment.replace(credential.access_token, `${credential.access_token.slice(0, 28)}…`)}</pre></div></details><p className="muted">有效期至 {new Date(credential.expires_at).toLocaleString("zh-CN")}</p><button className="primary-button" onClick={onClose}>我已保存，关闭窗口</button></div></ModalDialog>;
}

function CredentialRow({ label, value, onCopy, secret = false }: { label: string; value: string; onCopy: (value: string, label: string) => void; secret?: boolean }) {
  return <div className="credential-row"><span>{label}</span><code>{secret ? `${value.slice(0, 28)}…` : value}</code><button onClick={() => void onCopy(value, label)}>复制</button></div>;
}

function CausalGraph({ trace, tools }: { trace: Trace; tools: Tool[] }) {
  return <div className="causal-panel"><div className="panel-heading trace-panel-heading"><div><h3>完整因果链</h3><p>链路 {trace.trace_id.slice(0, 8)}</p></div><details className="technical-details"><summary>完整编号</summary><code>{trace.trace_id}</code></details></div><TraceDiagram trace={trace} tools={tools} /></div>;
}

function groupCalls(calls: ToolCall[]): Array<[string, ToolCall[]]> {
  const groups = new Map<string, ToolCall[]>();
  for (const call of calls) groups.set(call.trace_id, [...(groups.get(call.trace_id) || []), call]);
  return [...groups.entries()];
}

function splitRoles(value: string) {
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

function parseLimits(values: typeof emptyLimits) {
  return Object.fromEntries(Object.entries(values).map(([key, value]) => [key, value ? Number(value) : null]));
}

function stringifyLimits(profile: ResourceLimitProfile) {
  return {
    calls_per_minute: profile.calls_per_minute?.toString() ?? "",
    trace_call_budget: profile.trace_call_budget?.toString() ?? "",
    max_trace_depth: profile.max_trace_depth?.toString() ?? "",
    max_repeated_signature: profile.max_repeated_signature?.toString() ?? "",
  };
}

function limitLabel(key: string) {
  return ({ calls_per_minute: "每分钟调用数", trace_call_budget: "单链路调用预算", max_trace_depth: "最大链路深度", max_repeated_signature: "重复调用上限" } as Record<string, string>)[key] ?? key;
}

function detailTabLabel(tab: DetailTab) {
  return ({ 策略: "策略结果", 审批: "相关审批", 审计: "身份审计" } as Partial<Record<DetailTab, string>>)[tab] ?? tab;
}

function agentRoleLabel(role: string) {
  return role === "agent_operator" ? "智能体操作员" : role;
}

function agentResolvedKey(key: string): keyof ResolvedLimits {
  return key === "calls_per_minute" ? "principal_calls_per_minute" : key as keyof ResolvedLimits;
}

function limitSource(key: string, agent: ResourceLimitProfile | null, workspace: ResourceLimitProfile | null) {
  const field = key as keyof ResourceLimitProfile;
  return agent?.[field] != null ? "智能体设置" : workspace?.[field] != null ? "工作空间设置" : "部署默认值";
}

function registrationLimits(form: { callsPerMinute: string; traceBudget: string; maxDepth: string; repeatLimit: string }) {
  if (!form.callsPerMinute && !form.traceBudget && !form.maxDepth && !form.repeatLimit) return null;
  return {
    calls_per_minute: form.callsPerMinute ? Number(form.callsPerMinute) : null,
    trace_call_budget: form.traceBudget ? Number(form.traceBudget) : null,
    max_trace_depth: form.maxDepth ? Number(form.maxDepth) : null,
    max_repeated_signature: form.repeatLimit ? Number(form.repeatLimit) : null,
  };
}
