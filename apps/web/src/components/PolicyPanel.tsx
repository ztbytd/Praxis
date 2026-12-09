import { FormEvent, useEffect, useState } from "react";

import { apiRequest } from "../api";
import { statusLabel } from "../presentation";
import type { Agent, Policy, Tool } from "../types";
import { GovernanceEmptyState, GovernanceField, GovernanceSectionHeader } from "./GovernanceSurface";
import SelectMenu from "./SelectMenu";

type Props = { workspaceId: string; adminKey: string; onMessage: (value: string) => void };

export default function PolicyPanel({ workspaceId, adminKey, onMessage }: Props) {
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [name, setName] = useState("");
  const [effect, setEffect] = useState("ALLOW");
  const [priority, setPriority] = useState(100);
  const [role, setRole] = useState("agent_operator");
  const [toolId, setToolId] = useState("");
  const [roles, setRoles] = useState<string[]>(["agent_operator"]);
  const [tools, setTools] = useState<Tool[]>([]);
  const [toolDirectory, setToolDirectory] = useState<Tool[]>([]);

  useEffect(() => {
    let active = true;
    const workspaceQuery = encodeURIComponent(workspaceId);
    void Promise.all([
      apiRequest<Policy[]>(`/v1/admin/policies?workspace_id=${workspaceQuery}`, {}, adminKey),
      apiRequest<Agent[]>(`/v1/admin/agents?workspace_id=${workspaceQuery}&include_archived=false`, {}, adminKey),
      apiRequest<Tool[]>(`/v1/admin/tools?workspace_id=${workspaceQuery}`, {}, adminKey),
    ]).then(([policyData, agents, toolData]) => {
      if (!active) return;
      setPolicies(policyData);
      applyDirectory(agents, toolData);
    }).catch(() => {
      if (active) setPolicies([]);
    });
    return () => { active = false; };
  }, [workspaceId, adminKey]);

  async function load() {
    try {
      const workspaceQuery = encodeURIComponent(workspaceId);
      const [policyData, agents, toolData] = await Promise.all([
        apiRequest<Policy[]>(`/v1/admin/policies?workspace_id=${workspaceQuery}`, {}, adminKey),
        apiRequest<Agent[]>(`/v1/admin/agents?workspace_id=${workspaceQuery}&include_archived=false`, {}, adminKey),
        apiRequest<Tool[]>(`/v1/admin/tools?workspace_id=${workspaceQuery}`, {}, adminKey),
      ]);
      setPolicies(policyData);
      applyDirectory(agents, toolData);
      onMessage(policyData.length ? `已加载 ${policyData.length} 条策略。` : "当前没有策略。");
    } catch (error) { onMessage(error instanceof Error ? error.message : "策略加载失败"); }
  }

  function applyDirectory(agents: Agent[], toolData: Tool[]) {
    const nextRoles = [...new Set(agents.filter((agent) => agent.status === "ACTIVE").flatMap((agent) => agent.roles))].sort();
    const availableRoles = nextRoles.length ? nextRoles : ["agent_operator"];
    setRoles(availableRoles);
    setRole((current) => availableRoles.includes(current) ? current : availableRoles[0]);
    const activeTools = toolData.filter((tool) => tool.status === "ACTIVE");
    setToolDirectory(toolData);
    setTools(activeTools);
    setToolId((current) => current && !activeTools.some((tool) => tool.id === current) ? "" : current);
  }

  async function create(event: FormEvent) {
    event.preventDefault();
    try {
      await apiRequest("/v1/admin/policies", {
        method: "POST",
        body: JSON.stringify({
          workspace_id: workspaceId, name, effect, priority,
          subjects: { roles: [role] }, resources: toolId ? { tool_ids: [toolId] } : {}, conditions: {},
        }),
      }, adminKey);
      setName(""); await load();
    } catch (error) { onMessage(error instanceof Error ? error.message : "策略创建失败"); }
  }

  return (
    <section className="workspace-panel governance-page policy-page" aria-labelledby="policies-title">
      <GovernanceSectionHeader
        title="策略规则"
        titleId="policies-title"
        description="定义什么身份可以使用什么工具，以及调用是否需要人工审批。"
        actions={<><button type="button" onClick={() => document.getElementById("policy-create")?.scrollIntoView({ behavior: "smooth" })}>新建策略</button><button type="button" onClick={() => void load()}>刷新策略</button></>}
      />

      <div className={`policy-layout ${policies.length ? "has-records" : ""}`}>
        <form id="policy-create" className="policy-composer governance-subsection" onSubmit={create}>
          <div className="subsection-copy"><h3>创建访问规则</h3><p>优先级数字越大越优先；同优先级取更严格的决策。选择“全部工具”时匹配该角色的所有工具。</p></div>
          <div className="policy-form-grid">
            <GovernanceField id="policy-name" label="策略名称" help="用于管理员识别这条规则，不参与权限匹配。建议同时体现适用对象、工具范围和决策结果。" hint="示例：研究智能体低风险工具放行" className="field-wide"><input id="policy-name" aria-label="策略名称" placeholder="研究智能体低风险工具放行" value={name} onChange={(event) => setName(event.target.value)} required /></GovernanceField>
            <GovernanceField id="policy-effect" label="决策效果" help="直接允许会立即放行；需要审批会进入审批中心；拒绝调用会阻止匹配范围内的调用。" hint="高风险或不可逆操作建议选择需要审批。"><SelectMenu id="policy-effect" ariaLabel="策略效果" value={effect} onChange={setEffect} options={[{ value: "ALLOW", label: "直接允许" }, { value: "REQUIRE_APPROVAL", label: "需要审批" }, { value: "DENY", label: "拒绝调用" }]} /></GovernanceField>
            <GovernanceField id="policy-priority" label="优先级" help="数字越大越先参与决策。同优先级时，拒绝优先于审批，审批优先于允许。" hint="默认 100；可填写 -10000 到 10000。"><input id="policy-priority" aria-label="优先级" type="number" min="-10000" max="10000" value={priority} onChange={(event) => setPriority(Number(event.target.value))} required /></GovernanceField>
            <GovernanceField id="policy-role" label="主体角色" help="规则会匹配拥有该角色的智能体。选项来自当前工作空间内已启用智能体的角色配置。" hint="角色由智能体注册或角色设置产生。"><SelectMenu id="policy-role" ariaLabel="主体角色" value={role} onChange={setRole} required options={roles.map((item) => ({ value: item, label: roleLabel(item) }))} /></GovernanceField>
            <GovernanceField id="policy-tool" label="适用工具" help="选择具体工具时，规则只影响该工具；选择全部工具时，会影响该角色能够访问的所有工具。" hint="这里只显示已经发布且处于可用状态的工具。" className="field-wide"><SelectMenu id="policy-tool" ariaLabel="适用工具" value={toolId} onChange={setToolId} options={[{ value: "", label: "全部工具" }, ...tools.map((tool) => ({ value: tool.id, label: `${tool.name}（${tool.slug}）` }))]} /></GovernanceField>
          </div>
          <div className="form-actions"><button className="primary-button">创建策略</button></div>
        </form>

        <div className="policy-list-panel">
          <div className="governance-list-heading"><div><h3>当前策略</h3><p>共 {policies.length} 条生效或待维护规则</p></div></div>
          <div className="record-list governance-record-list">
            {policies.map((policy) => (
              <article className="record-card policy-record" key={policy.id}>
                <div className="policy-record-top"><span className={`policy-effect ${policy.effect.toLowerCase()}`}>{policyEffectLabel(policy.effect)}</span><span className="record-index">优先级 {policy.priority}</span></div>
                <h3>{policy.name}</h3>
                <p>{policy.status === "ACTIVE" ? "规则已启用" : statusLabel(policy.status)}</p>
                <p>适用角色：{policyRolesLabel(policy.subjects)}</p>
                <p>适用工具：{policyToolsLabel(policy.resources, toolDirectory)}</p>
                <details className="technical-details"><summary>查看匹配角色与原始规则</summary><code>{JSON.stringify(policy.subjects)}</code></details>
              </article>
            ))}
            {!policies.length && <GovernanceEmptyState title="尚未配置访问策略" description="创建第一条规则，为智能体的工具调用建立明确的允许、审批或拒绝边界。" />}
          </div>
        </div>
      </div>
    </section>
  );
}

function policyEffectLabel(effect: string) {
  return ({ ALLOW: "允许", REQUIRE_APPROVAL: "需要审批", DENY: "拒绝" } as Record<string, string>)[effect] ?? effect;
}

function roleLabel(role: string) {
  return role === "agent_operator" ? "智能体操作员" : role;
}

function policyRolesLabel(subjects: Record<string, unknown>) {
  const roles = subjects.roles;
  return Array.isArray(roles) && roles.length ? roles.filter((role): role is string => typeof role === "string").map(roleLabel).join("、") : "全部角色";
}

function policyToolsLabel(resources: Record<string, unknown>, tools: Tool[]) {
  const ids = resources.tool_ids;
  if (!Array.isArray(ids) || !ids.length) return "全部工具";
  return ids.filter((id): id is string => typeof id === "string").map((id) => tools.find((tool) => tool.id === id)?.name ?? `工具 ${id.slice(0, 8)}`).join("、");
}
