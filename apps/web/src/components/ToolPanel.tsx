import { FormEvent, useEffect, useState, type ReactNode } from "react";

import { apiRequest } from "../api";
import type { Tool, ToolVersion } from "../types";
import { GovernanceSectionHeader } from "./GovernanceSurface";
import ModalDialog from "./ModalDialog";
import SelectMenu from "./SelectMenu";

type Props = { workspaceId: string; adminKey: string; onMessage: (value: string) => void };
type ToolLifecycleAction = "DELETE" | "DISABLE";
type ToolLifecycleTarget = { tool: Tool; action: ToolLifecycleAction };
type VersionDeleteTarget = { tool: Tool; version: ToolVersion };

const adapterConfigExamples: Record<string, Record<string, unknown>> = {
  FUNCTION: { function: "praxis.echo" },
  HTTP: { url: "https://api.example.com/action", method: "POST" },
  MCP: { server: "https://mcp.example.com/mcp", tool: "tool_name", timeout_seconds: 30 },
  DATABASE: { operation: "praxis.atomic_batch" },
};
const defaultInputSchema = {
  type: "object",
  properties: { message: { type: "string", description: "需要处理的消息" } },
  required: ["message"],
  additionalProperties: false,
};

export default function ToolPanel({ workspaceId, adminKey, onMessage }: Props) {
  const [tools, setTools] = useState<Tool[]>([]);
  const [loading, setLoading] = useState(false);
  const [versions, setVersions] = useState<Record<string, ToolVersion[]>>({});
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [selectedTool, setSelectedTool] = useState("");
  const [adapterType, setAdapterType] = useState("FUNCTION");
  const [adapterConfig, setAdapterConfig] = useState(JSON.stringify(adapterConfigExamples.FUNCTION, null, 2));
  const [inputSchema, setInputSchema] = useState(JSON.stringify(defaultInputSchema, null, 2));
  const [riskLevel, setRiskLevel] = useState("R0");
  const [recoveryType, setRecoveryType] = useState("NONE");
  const [compensationConfig, setCompensationConfig] = useState(JSON.stringify({ tool_id: "", arguments: {}, result_mapping: { reservation_id: "/reservation/id" } }, null, 2));
  const [lifecycleTarget, setLifecycleTarget] = useState<ToolLifecycleTarget | null>(null);
  const [lifecycleConfirmation, setLifecycleConfirmation] = useState("");
  const [versionDeleteTarget, setVersionDeleteTarget] = useState<VersionDeleteTarget | null>(null);
  const [expandedToolIds, setExpandedToolIds] = useState<string[]>([]);
  const [pendingToolAction, setPendingToolAction] = useState<string | null>(null);
  const selectedToolRecord = tools.find((tool) => tool.id === selectedTool) ?? null;

  useEffect(() => {
    let active = true;
    void apiRequest<Tool[]>(
      `/v1/admin/tools?workspace_id=${encodeURIComponent(workspaceId)}`,
      {},
      adminKey,
    ).then((data) => {
      if (active) {
        setTools(data);
        setSelectedTool((current) => data.some((tool) => tool.id === current) ? current : data[0]?.id ?? "");
      }
    }).catch(() => {
      if (active) setTools([]);
    });
    return () => { active = false; };
  }, [workspaceId, adminKey]);

  async function loadTools(announce = true) {
    setLoading(true);
    try {
      const data = await apiRequest<Tool[]>(
        `/v1/admin/tools?workspace_id=${encodeURIComponent(workspaceId)}`,
        {},
        adminKey,
      );
      setTools(data);
      setSelectedTool((current) => data.some((tool) => tool.id === current) ? current : data[0]?.id ?? "");
      if (announce) onMessage(data.length ? `已加载 ${data.length} 个工具。` : "当前没有工具。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "工具加载失败");
    } finally {
      setLoading(false);
    }
  }

  async function createTool(event: FormEvent) {
    event.preventDefault();
    try {
      const created = await apiRequest<Tool>(
        "/v1/admin/tools",
        { method: "POST", body: JSON.stringify({ workspace_id: workspaceId, slug, name }) },
        adminKey,
      );
      setName("");
      setSlug("");
      await loadTools(false);
      setSelectedTool(created.id);
      setVersions((current) => ({ ...current, [created.id]: [] }));
      onMessage("工具身份已创建，请继续配置并发布首个版本。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "工具创建失败");
    }
  }

  async function loadVersions(toolId: string) {
    const data = await apiRequest<ToolVersion[]>(
      `/v1/admin/tools/${toolId}/versions?workspace_id=${encodeURIComponent(workspaceId)}`,
      {},
      adminKey,
    );
    setVersions((current) => ({ ...current, [toolId]: data }));
  }

  async function toggleVersions(tool: Tool) {
    setSelectedTool(tool.id);
    if (expandedToolIds.includes(tool.id)) {
      setExpandedToolIds((current) => current.filter((id) => id !== tool.id));
      return;
    }
    setPendingToolAction(`LOAD:${tool.id}`);
    try {
      await loadVersions(tool.id);
      setExpandedToolIds((current) => current.includes(tool.id) ? current : [...current, tool.id]);
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "工具版本加载失败");
    } finally {
      setPendingToolAction(null);
    }
  }

  async function createVersion(event: FormEvent) {
    event.preventDefault();
    if (!selectedTool) return;
    try {
      await apiRequest<ToolVersion>(
        `/v1/admin/tools/${selectedTool}/versions?workspace_id=${encodeURIComponent(workspaceId)}`,
        {
          method: "POST",
          body: JSON.stringify({
            input_schema: JSON.parse(inputSchema),
            adapter_type: adapterType,
            adapter_config: JSON.parse(adapterConfig),
            risk_level: riskLevel,
            recovery_type: recoveryType,
            compensation_config:
              recoveryType === "COMPENSATABLE" ? JSON.parse(compensationConfig) : null,
          }),
        },
        adminKey,
      );
      await loadVersions(selectedTool);
      setExpandedToolIds((current) => current.includes(selectedTool) ? current : [...current, selectedTool]);
      onMessage("工具版本已创建，可在列表中发布。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "版本创建失败");
    }
  }

  function changeAdapterType(nextType: string) {
    setAdapterType(nextType);
    setAdapterConfig(JSON.stringify(adapterConfigExamples[nextType], null, 2));
    if (nextType === "DATABASE") setRecoveryType("TRANSACTIONAL");
    else if (recoveryType === "TRANSACTIONAL") setRecoveryType("NONE");
  }

  function changeRiskLevel(nextLevel: string) {
    setRiskLevel(nextLevel);
    if ((nextLevel === "R0" || nextLevel === "R1") && recoveryType === "IRREVERSIBLE") {
      setRecoveryType("NONE");
    }
  }

  async function publish(toolId: string, version: number) {
    try {
      await apiRequest(
        `/v1/admin/tools/${toolId}/versions/${version}/publish?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "POST" },
        adminKey,
      );
      await Promise.all([loadTools(), loadVersions(toolId)]);
      onMessage(`版本 ${version} 已发布。`);
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "版本发布失败");
    }
  }

  function openLifecycleDialog(tool: Tool, action: ToolLifecycleAction) {
    setLifecycleConfirmation("");
    setLifecycleTarget({ tool, action });
  }

  function closeLifecycleDialog() {
    if (pendingToolAction) return;
    setLifecycleConfirmation("");
    setLifecycleTarget(null);
  }

  async function confirmLifecycleAction(event: FormEvent) {
    event.preventDefault();
    if (!lifecycleTarget) return;
    const { tool, action } = lifecycleTarget;
    if (action === "DELETE" && lifecycleConfirmation !== tool.slug) return;
    setPendingToolAction(`${action}:${tool.id}`);
    try {
      if (action === "DELETE") {
        await apiRequest<Tool>(
          `/v1/admin/tools/${tool.id}?workspace_id=${encodeURIComponent(workspaceId)}`,
          { method: "DELETE" },
          adminKey,
        );
        const remaining = tools.filter((item) => item.id !== tool.id);
        setTools(remaining);
        setSelectedTool((current) => current === tool.id ? remaining[0]?.id ?? "" : current);
        setExpandedToolIds((current) => current.filter((id) => id !== tool.id));
        setVersions((current) => {
          const next = { ...current };
          delete next[tool.id];
          return next;
        });
        onMessage(`草稿工具“${tool.name}”已永久删除。`);
      } else {
        const updated = await apiRequest<Tool>(
          `/v1/admin/tools/${tool.id}/disable?workspace_id=${encodeURIComponent(workspaceId)}`,
          { method: "POST" },
          adminKey,
        );
        replaceTool(updated);
        onMessage(`工具“${tool.name}”已停用，智能体将无法发现或调用它。`);
      }
      setLifecycleConfirmation("");
      setLifecycleTarget(null);
    } catch (error) {
      onMessage(error instanceof Error ? error.message : action === "DELETE" ? "工具删除失败" : "工具停用失败");
    } finally {
      setPendingToolAction(null);
    }
  }

  async function enableTool(tool: Tool) {
    setPendingToolAction(`ENABLE:${tool.id}`);
    try {
      const updated = await apiRequest<Tool>(
        `/v1/admin/tools/${tool.id}/enable?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "POST" },
        adminKey,
      );
      replaceTool(updated);
      onMessage(`工具“${tool.name}”已重新启用。`);
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "工具启用失败");
    } finally {
      setPendingToolAction(null);
    }
  }

  function replaceTool(updated: Tool) {
    setTools((current) => current.map((tool) => tool.id === updated.id ? updated : tool));
  }

  async function deleteDraftVersion() {
    if (!versionDeleteTarget) return;
    const { tool, version } = versionDeleteTarget;
    setPendingToolAction(`DELETE_VERSION:${version.id}`);
    try {
      await apiRequest<ToolVersion>(
        `/v1/admin/tools/${tool.id}/versions/${version.version}?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "DELETE" },
        adminKey,
      );
      setVersions((current) => ({
        ...current,
        [tool.id]: (current[tool.id] ?? []).filter((item) => item.id !== version.id),
      }));
      setVersionDeleteTarget(null);
      onMessage(`草稿版本 v${version.version} 已删除，版本号不会被复用。`);
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "草稿版本删除失败");
    } finally {
      setPendingToolAction(null);
    }
  }

  return (
    <section className={`workspace-panel governance-page tool-page ${tools.length ? "has-records" : ""}`} aria-labelledby="tools-title">
      <GovernanceSectionHeader
        title="工具与版本"
        titleId="tools-title"
        description="登记智能体可调用的工具，并管理接入方式、输入规则和风险等级。"
        actions={<><button type="button" onClick={() => document.getElementById("tool-registration")?.scrollIntoView({ behavior: "smooth" })}>注册新工具</button><button type="button" disabled={loading} onClick={() => void loadTools()}>{loading ? "正在刷新…" : "刷新注册表"}</button></>}
      />

      <div id="tool-registration" className="governance-subsection tool-registration">
        <div className="subsection-copy">
          <span className="step-kicker">第 1 步 · 创建工具身份</span>
          <h3>注册新工具</h3>
          <p>先建立稳定的工具身份，再为它创建和发布具体版本。</p>
        </div>
        <form className="tool-registration-form" onSubmit={createTool}>
          <ToolField
            id="tool-slug"
            label="工具标识"
            help="工具在接口、策略和审计记录中的稳定标识。创建后不应随显示名称变化；只能使用小写字母、数字、短横线或下划线，并以字母开头。"
            hint="示例：reservation-query"
          >
            <input id="tool-slug" aria-label="工具标识" placeholder="reservation-query" pattern="[a-z][a-z0-9_-]{2,99}" value={slug} onChange={(event) => setSlug(event.target.value)} required />
          </ToolField>
          <ToolField
            id="tool-name"
            label="显示名称"
            help="供管理员识别的中文名称，可以按业务习惯修改，不影响工具的稳定标识。"
            hint="示例：预订信息查询"
          >
            <input id="tool-name" aria-label="工具名称" placeholder="预订信息查询" maxLength={160} value={name} onChange={(event) => setName(event.target.value)} required />
          </ToolField>
          <button className="primary-button">注册工具</button>
        </form>
      </div>

      <div className="governance-list-heading"><div><h3>工具注册表</h3><p>{tools.length ? `已登记 ${tools.length} 个工具，选择一个工具管理其版本。` : "当前工作空间还没有登记工具。"}</p></div></div>
      {!tools.length ? (
        <div className="tool-onboarding-guide">
          <div className="tool-onboarding-heading">
            <span className="step-kicker">从这里开始</span>
            <h3>一个工具需要经过三个步骤</h3>
            <p>先使用上方表单登记工具。登记完成后，页面才会显示版本配置，避免在没有目标工具时填写无效参数。</p>
          </div>
          <ol>
            <li><span>1</span><div><strong>创建工具身份</strong><p>填写稳定标识和便于识别的名称。</p></div></li>
            <li><span>2</span><div><strong>配置首个版本</strong><p>选择接入方式，并定义参数、风险与恢复方式。</p></div></li>
            <li><span>3</span><div><strong>检查并发布</strong><p>发布后，智能体才能按策略发现和调用该版本。</p></div></li>
          </ol>
        </div>
      ) : (
        <div className="tool-workbench">
          <div className="tool-catalog">
            <div className="record-list governance-record-list">
              {tools.map((tool) => (
                <article className={`record-card tool-record ${selectedTool === tool.id ? "selected" : ""}`} key={tool.id}>
                  <div className="tool-record-heading">
                    <div><span className={`status-badge ${tool.status.toLowerCase()}`}>{toolStatusLabel(tool.status)}</span><h3>{tool.name}</h3><code>{tool.slug}</code></div>
                    <div className="tool-record-actions">
                      <button type="button" disabled={pendingToolAction === `LOAD:${tool.id}`} aria-busy={pendingToolAction === `LOAD:${tool.id}`} aria-expanded={expandedToolIds.includes(tool.id)} onClick={() => void toggleVersions(tool)}>{pendingToolAction === `LOAD:${tool.id}` ? "正在加载…" : expandedToolIds.includes(tool.id) ? "收起版本" : "查看版本"}</button>
                      {tool.status === "DRAFT" && <button type="button" className="danger-button" onClick={() => openLifecycleDialog(tool, "DELETE")}>删除草稿</button>}
                      {tool.status === "ACTIVE" && <button type="button" className="danger-button" onClick={() => openLifecycleDialog(tool, "DISABLE")}>停用工具</button>}
                      {tool.status === "DISABLED" && <button type="button" className="primary-button" disabled={pendingToolAction === `ENABLE:${tool.id}`} aria-busy={pendingToolAction === `ENABLE:${tool.id}`} onClick={() => void enableTool(tool)}>{pendingToolAction === `ENABLE:${tool.id}` ? "正在启用…" : "重新启用"}</button>}
                    </div>
                  </div>
                  {expandedToolIds.includes(tool.id) && (
                    <div className="tool-version-list">
                      <p>草稿版本可以删除；已发布版本属于治理记录，将永久保留。</p>
                      {(versions[tool.id] ?? []).map((version) => (
                        <div className="version-row" key={version.id}>
                          <span><strong>v{version.version}</strong><small>{adapterTypeLabel(version.adapter_type)} · {riskLevelLabel(version.risk_level)} · {versionStatusLabel(version.status)}</small></span>
                          <div className="version-row-actions">
                            {version.status === "DRAFT" && tool.status !== "DISABLED" && <button type="button" onClick={() => void publish(tool.id, version.version)}>发布</button>}
                            {version.status === "DRAFT" && <button type="button" className="danger-button" onClick={() => setVersionDeleteTarget({ tool, version })}>删除版本</button>}
                            {version.status === "PUBLISHED" && <span className="version-retention-note">审计保留</span>}
                          </div>
                        </div>
                      ))}
                      {!(versions[tool.id] ?? []).length && <p className="tool-version-empty">当前还没有版本。</p>}
                    </div>
                  )}
                </article>
              ))}
            </div>
          </div>

          {selectedToolRecord?.status === "DISABLED" ? (
            <section className="version-editor tool-disabled-panel" aria-label="工具已停用">
              <div className="version-editor-heading"><div><span className="step-kicker">工具已停用</span><h3>{selectedToolRecord.name}</h3><p>现有版本和历史记录均已保留，但智能体无法发现或调用该工具。</p></div><span className="status-badge disabled">已禁用</span></div>
              <div className="tool-disabled-message"><strong>版本配置暂不可用</strong><p>重新启用工具后，才能继续创建草稿版本或发布版本。</p><button type="button" className="primary-button" disabled={pendingToolAction === `ENABLE:${selectedToolRecord.id}`} aria-busy={pendingToolAction === `ENABLE:${selectedToolRecord.id}`} onClick={() => void enableTool(selectedToolRecord)}>{pendingToolAction === `ENABLE:${selectedToolRecord.id}` ? "正在启用…" : "重新启用工具"}</button></div>
            </section>
          ) : selectedToolRecord && (
            <form className="version-editor" onSubmit={createVersion}>
              <div className="version-editor-heading">
                <div><span className="step-kicker">第 2 步 · 配置版本</span><h3>配置工具版本</h3><p>正在为“{selectedToolRecord.name}”创建不可变版本；先保存草稿，确认后再发布。</p></div>
                <span className="step-badge">版本草稿</span>
              </div>
              <fieldset>
                <div className="version-basics">
                  <ToolField id="version-tool" label="所属工具" help="版本必须归属于一个稳定的工具身份。切换这里仅改变本次新版本的归属，不会修改已有版本。" hint="当前版本将保存到所选工具。" className="field-wide">
                    <SelectMenu id="version-tool" ariaLabel="版本所属工具" value={selectedTool} onChange={setSelectedTool} required options={tools.map((tool) => ({ value: tool.id, label: tool.name }))} />
                  </ToolField>
                  <ToolField id="adapter-type" label="适配器" help="决定 Praxis 如何执行工具：函数适配器调用内置函数；HTTP 服务请求接口；MCP 服务调用远端 MCP 工具；数据库事务执行受控原子操作。" hint={adapterHint(adapterType)}>
                    <SelectMenu id="adapter-type" ariaLabel="适配器类型" value={adapterType} onChange={changeAdapterType} options={[{ value: "FUNCTION", label: "函数适配器" }, { value: "HTTP", label: "HTTP 服务" }, { value: "MCP", label: "MCP 服务" }, { value: "DATABASE", label: "数据库事务" }]} />
                  </ToolField>
                  <ToolField id="risk-level" label="风险等级" help="R0/R1 是否放行由策略决定；R2 即使策略允许也必须人工审批；R3 始终拒绝调用。请按操作可能造成的业务影响选择。" hint={riskHint(riskLevel)}>
                    <SelectMenu id="risk-level" ariaLabel="风险等级" value={riskLevel} onChange={changeRiskLevel} options={[{ value: "R0", label: "R0 · 低风险" }, { value: "R1", label: "R1 · 一般风险" }, { value: "R2", label: "R2 · 强制审批" }, { value: "R3", label: "R3 · 禁止调用" }]} />
                  </ToolField>
                  <ToolField id="recovery-type" label="恢复语义" help="声明调用失败或需要撤销时如何处理。数据库适配器必须使用事务回滚；补偿操作会另行调用补偿工具；不可逆操作仅适用于 R2/R3。" hint={recoveryHint(recoveryType)}>
                    <SelectMenu id="recovery-type" ariaLabel="恢复类型" value={recoveryType} onChange={setRecoveryType} options={[
                      { value: "NONE", label: "无自动恢复", disabled: adapterType === "DATABASE" },
                      { value: "TRANSACTIONAL", label: "事务回滚（仅数据库）", disabled: adapterType !== "DATABASE" },
                      { value: "COMPENSATABLE", label: "补偿操作", disabled: adapterType === "DATABASE" },
                      { value: "IRREVERSIBLE", label: "不可逆操作", disabled: adapterType === "DATABASE" || (riskLevel !== "R2" && riskLevel !== "R3") },
                    ]} />
                  </ToolField>
                </div>
                <div className="configuration-grid">
                  <ToolField id="adapter-config" label="接入配置" help={adapterConfigHelp(adapterType)} hint="按示例填写接入参数；切换接入方式时会更新示例。">
                    <textarea id="adapter-config" className="code-input" aria-label="适配器配置" spellCheck={false} value={adapterConfig} onChange={(event) => setAdapterConfig(event.target.value)} />
                  </ToolField>
                  <details className="tool-schema-details"><summary>编辑输入规则（JSON Schema）</summary><p>默认示例接受简单参数；需要自定义字段时在这里编辑。</p><ToolField id="input-schema" label="输入规则" help="使用 JSON Schema 描述工具接受的参数。系统会据此校验智能体提交的输入；根节点必须是 object。" hint="字段说明可写在 description 中。">
                    <textarea id="input-schema" className="code-input" aria-label="输入规则" spellCheck={false} value={inputSchema} onChange={(event) => setInputSchema(event.target.value)} />
                  </ToolField></details>
                  {recoveryType === "COMPENSATABLE" && (
                    <ToolField id="compensation-config" label="补偿配置" help="指定撤销当前操作时调用的工具及参数。tool_id 是补偿工具 ID；arguments 是固定参数；result_mapping 使用 RFC 6901 JSON Pointer，把当前调用结果映射成补偿工具参数。" hint="例如将 /reservation/id 映射为补偿工具的 reservation_id。" className="field-span">
                      <textarea id="compensation-config" className="code-input" aria-label="补偿配置" spellCheck={false} value={compensationConfig} onChange={(event) => setCompensationConfig(event.target.value)} />
                    </ToolField>
                  )}
                </div>
                <p className="tool-guidance-note"><strong>下一步：</strong>创建草稿后，在左侧版本列表检查配置并发布；已发布版本不会被原地修改。</p>
                <div className="form-actions"><button className="primary-button">创建草稿版本</button></div>
              </fieldset>
            </form>
          )}
        </div>
      )}

      {lifecycleTarget && (
        <ModalDialog label={lifecycleTarget.action === "DELETE" ? "删除草稿工具" : "停用工具"} onClose={closeLifecycleDialog} closeOnEscape={!pendingToolAction}>
          <form className="modal-card archive-confirm-card tool-lifecycle-dialog" onSubmit={confirmLifecycleAction}>
            <header>
              <div><p className="section-label">{lifecycleTarget.action === "DELETE" ? "不可逆操作" : "影响工具调用"}</p><h2>{lifecycleTarget.action === "DELETE" ? `删除“${lifecycleTarget.tool.name}”` : `停用“${lifecycleTarget.tool.name}”`}</h2></div>
              <button type="button" className="modal-close-button" aria-label="关闭工具操作确认" onClick={closeLifecycleDialog}>×</button>
            </header>
            <p>{lifecycleTarget.action === "DELETE" ? "该工具尚未发布，可以永久删除。它的草稿版本也会一并删除，操作完成后无法恢复。" : "停用后，智能体将无法发现或调用该工具；已有版本、策略引用、调用记录和审计证据都会保留，之后可以重新启用。"}</p>
            {lifecycleTarget.action === "DELETE" && <label className="field"><span>输入工具标识 <code>{lifecycleTarget.tool.slug}</code> 以确认</span><input autoFocus value={lifecycleConfirmation} onChange={(event) => setLifecycleConfirmation(event.target.value)} placeholder={lifecycleTarget.tool.slug} /></label>}
            <div className="archive-confirm-actions">
              <button type="button" disabled={Boolean(pendingToolAction)} onClick={closeLifecycleDialog}>取消</button>
              <button className="danger-button" disabled={Boolean(pendingToolAction) || (lifecycleTarget.action === "DELETE" && lifecycleConfirmation !== lifecycleTarget.tool.slug)} aria-busy={Boolean(pendingToolAction)}>{pendingToolAction ? lifecycleTarget.action === "DELETE" ? "正在删除…" : "正在停用…" : lifecycleTarget.action === "DELETE" ? "确认永久删除" : "确认停用"}</button>
            </div>
          </form>
        </ModalDialog>
      )}
      {versionDeleteTarget && (
        <ModalDialog label="删除草稿版本" onClose={() => setVersionDeleteTarget(null)} closeOnEscape={!pendingToolAction}>
          <div className="modal-card archive-confirm-card tool-lifecycle-dialog">
            <header><div><p className="section-label">清理未发布版本</p><h2>删除“{versionDeleteTarget.tool.name}”的 v{versionDeleteTarget.version.version}</h2></div><button type="button" className="modal-close-button" aria-label="关闭版本删除确认" disabled={Boolean(pendingToolAction)} onClick={() => setVersionDeleteTarget(null)}>×</button></header>
            <p>该版本尚未发布，可以从版本列表中删除。系统会保留删除事件，且版本号不会再次使用。</p>
            <div className="archive-confirm-actions"><button type="button" disabled={Boolean(pendingToolAction)} onClick={() => setVersionDeleteTarget(null)}>取消</button><button type="button" className="danger-button" disabled={Boolean(pendingToolAction)} aria-busy={Boolean(pendingToolAction)} onClick={() => void deleteDraftVersion()}>{pendingToolAction ? "正在删除…" : "确认删除草稿版本"}</button></div>
          </div>
        </ModalDialog>
      )}
    </section>
  );
}

function ToolField({ id, label, help, hint, className = "", children }: { id: string; label: string; help: string; hint: string; className?: string; children: ReactNode }) {
  const helpId = `${id}-help`;
  return (
    <div className={`field tool-field ${className}`.trim()}>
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

function adapterHint(adapterType: string) {
  if (adapterType === "HTTP") return "适合调用已有的 REST/HTTP 接口。";
  if (adapterType === "MCP") return "适合调用支持 Streamable HTTP 的 MCP 服务。";
  if (adapterType === "DATABASE") return "仅执行系统允许的原子数据库操作。";
  return "适合调用 Praxis 内置的白名单函数。";
}

function adapterConfigHelp(adapterType: string) {
  if (adapterType === "HTTP") return "填写接口地址 url 和请求方法 method；页面已经预填了一个 POST 请求示例。";
  if (adapterType === "MCP") return "填写 MCP 服务地址 server、工具名 tool，可选 timeout_seconds（0.1–120 秒）。当前连接方式不携带凭据。";
  if (adapterType === "DATABASE") return "当前只允许受控操作 praxis.atomic_batch，因此 operation 应保持为该值。";
  return "填写白名单内置函数名。可用示例包括 praxis.echo、praxis.sum 和 praxis.format_message。";
}

function riskHint(riskLevel: string) {
  if (riskLevel === "R1") return "一般风险：是否审批或放行由策略决定。";
  if (riskLevel === "R2") return "高风险：每次调用都必须经过人工审批。";
  if (riskLevel === "R3") return "禁止级：系统始终拒绝调用。";
  return "低风险：是否放行由策略决定。";
}

function recoveryHint(recoveryType: string) {
  if (recoveryType === "TRANSACTIONAL") return "失败时由数据库事务自动回滚。";
  if (recoveryType === "COMPENSATABLE") return "需要在下方填写用于撤销操作的补偿配置。";
  if (recoveryType === "IRREVERSIBLE") return "无法自动撤销，仅可用于 R2 或 R3。";
  return "系统不会自动执行回滚或补偿动作。";
}

function toolStatusLabel(status: string) {
  if (status === "ACTIVE") return "可用";
  if (status === "DRAFT") return "草稿";
  if (status === "DISABLED") return "已禁用";
  return status;
}

function versionStatusLabel(status: string) {
  if (status === "DRAFT") return "草稿";
  if (status === "PUBLISHED") return "已发布";
  return status;
}

function adapterTypeLabel(adapterType: string) {
  if (adapterType === "FUNCTION") return "函数适配器";
  if (adapterType === "HTTP") return "HTTP 服务";
  if (adapterType === "MCP") return "MCP 服务";
  if (adapterType === "DATABASE") return "数据库事务";
  return adapterType;
}

function riskLevelLabel(riskLevel: string) {
  if (riskLevel === "R0") return "低风险（R0）";
  if (riskLevel === "R1") return "一般风险（R1）";
  if (riskLevel === "R2") return "强制审批（R2）";
  if (riskLevel === "R3") return "禁止调用（R3）";
  return riskLevel;
}
