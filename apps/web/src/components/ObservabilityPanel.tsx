import { useEffect, useRef, useState, type FormEvent } from "react";

import { apiDownload, apiRequest } from "../api";
import { auditEventLabel, auditEventOptions, auditSourceLabel, callStatusLabel, callStatusTone, reasonCodeLabel, statusLabel } from "../presentation";
import type { AuditEvent, Tool, ToolCall, Trace } from "../types";
import { GovernanceEmptyState, GovernanceField, GovernanceSectionHeader } from "./GovernanceSurface";
import TraceDiagram from "./TraceDiagram";

type Props = { workspaceId: string; adminKey: string; onMessage: (value: string) => void };

export default function ObservabilityPanel({ workspaceId, adminKey, onMessage }: Props) {
  const [callId, setCallId] = useState("");
  const [traceId, setTraceId] = useState("");
  const [eventType, setEventType] = useState("");
  const [call, setCall] = useState<ToolCall | null>(null);
  const [trace, setTrace] = useState<Trace | null>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [recentCalls, setRecentCalls] = useState<AuditEvent[]>([]);
  const [recentDetails, setRecentDetails] = useState<Record<string, ToolCall>>({});
  const [tools, setTools] = useState<Tool[]>([]);
  const resultsRef = useRef<HTMLDivElement>(null);

  function revealResults() {
    if (window.matchMedia?.("(max-width: 680px)").matches) {
      window.requestAnimationFrame(() => resultsRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" }));
    }
  }

  useEffect(() => {
    let active = true;
    void apiRequest<Tool[]>(`/v1/admin/tools?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey)
      .then((records) => { if (active) setTools(records); })
      .catch(() => { if (active) setTools([]); });
    void apiRequest<AuditEvent[]>(`/v1/admin/audit-events?workspace_id=${encodeURIComponent(workspaceId)}&limit=100`, {}, adminKey)
      .then((recent) => {
        if (!active) return;
        const seen = new Set<string>();
        const selected = recent.filter((event) => {
          if (!/^(CALL_|EXECUTION_)/.test(event.event_type) || seen.has(event.aggregate_id)) return false;
          seen.add(event.aggregate_id);
          return true;
        }).slice(0, 8);
        setRecentCalls(selected);
        void Promise.allSettled(selected.map((event) => apiRequest<ToolCall>(`/v1/admin/tool-calls/${event.aggregate_id}?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey)))
          .then((results) => {
            if (!active) return;
            setRecentDetails(Object.fromEntries(results.flatMap((result, index) => result.status === "fulfilled" ? [[selected[index].aggregate_id, result.value]] : [])));
          });
      }).catch(() => { if (active) setRecentCalls([]); });
    return () => { active = false; };
  }, [workspaceId, adminKey]);

  async function loadCall(id: string) {
    try {
      const [detail, audit] = await Promise.all([
        apiRequest<ToolCall>(`/v1/admin/tool-calls/${id}?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey),
        apiRequest<{ events: AuditEvent[]; chain_valid: boolean }>(`/v1/admin/tool-calls/${id}/audit-events?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey),
      ]);
      setCall(detail); setEvents(audit.events); setTraceId(detail.trace_id);
      revealResults();
      onMessage(audit.chain_valid ? "调用详情已加载，审计哈希链有效。" : "警告：审计哈希链校验失败。");
    } catch (error) { onMessage(error instanceof Error ? error.message : "调用查询失败"); }
  }

  async function inspectCall(event: FormEvent) {
    event.preventDefault();
    await loadCall(callId);
  }

  async function inspectTrace() {
    try { const data = await apiRequest<Trace>(`/v1/admin/traces/${traceId}?workspace_id=${encodeURIComponent(workspaceId)}`, {}, adminKey); setTrace(data); revealResults(); onMessage(`因果链包含 ${data.calls.length} 个调用。`); }
    catch (error) { onMessage(error instanceof Error ? error.message : "链路查询失败"); }
  }

  async function searchAudit() {
    try {
      const suffix = eventType ? `&event_type=${encodeURIComponent(eventType)}` : "";
      const data = await apiRequest<AuditEvent[]>(`/v1/admin/audit-events?workspace_id=${encodeURIComponent(workspaceId)}${suffix}`, {}, adminKey);
      setEvents(data); revealResults(); onMessage(data.length ? `检索到 ${data.length} 条审计事件。` : "没有匹配的审计事件。");
    } catch (error) { onMessage(error instanceof Error ? error.message : "审计检索失败"); }
  }

  async function exportAudit() {
    try {
      const download = await apiDownload(`/v1/admin/audit-events/export?workspace_id=${encodeURIComponent(workspaceId)}`, adminKey);
      const url = URL.createObjectURL(download.blob);
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = download.filename; anchor.click(); URL.revokeObjectURL(url);
      onMessage(`签名审计已导出：${download.filename}`);
    } catch (error) { onMessage(error instanceof Error ? error.message : "签名审计导出失败"); }
  }

  const hasEvidence = Boolean(call || trace || events.length);
  const toolName = (toolId: string) => tools.find((tool) => tool.id === toolId)?.name || `工具 ${toolId.slice(0, 8)}`;

  return (
    <section className="workspace-panel governance-page observability-page" aria-labelledby="observe-title">
      <GovernanceSectionHeader
        title="证据检索"
        titleId="observe-title"
        description="按调用、因果链或事件类型定位治理证据，并验证执行过程是否完整可追溯。"
        actions={<button type="button" onClick={() => void exportAudit()}>导出签名审计</button>}
      />

      {!!recentCalls.length && <div className="recent-calls"><div><h3>最近调用</h3><p>选择一条记录即可查看详情，无需输入完整编号。</p></div><div className="recent-call-list">{recentCalls.map((event) => { const detail = recentDetails[event.aggregate_id]; return <button key={event.id} type="button" onClick={() => { setCallId(event.aggregate_id); void loadCall(event.aggregate_id); }}><strong>{detail ? toolName(detail.tool_id) : auditEventLabel(event.event_type)}</strong><span>{detail ? callStatusLabel(detail.status, detail.environment, detail.policy_reason_code) : auditEventLabel(event.event_type)} · {event.aggregate_id.slice(0, 8)} · {new Date(event.occurred_at).toLocaleString("zh-CN")}</span></button>; })}</div></div>}

      <div className="evidence-query-grid">
        <form className="evidence-query-card" onSubmit={inspectCall}>
          <span className="query-index">01</span>
          <div><h3>查询单次调用</h3><p>查看决策结果、脱敏参数、执行尝试及哈希链事件。</p></div>
          <GovernanceField id="evidence-call-id" label="调用编号" help="每次工具调用都会生成唯一编号，可从智能体调用记录、审批记录或接口响应中复制。" hint="粘贴完整编号即可查询。"><input id="evidence-call-id" aria-label="调用编号" placeholder="粘贴完整调用编号" value={callId} onChange={(event) => setCallId(event.target.value)} required /></GovernanceField>
          <button className="query-action-button">查询调用</button>
        </form>
        <form className="evidence-query-card" onSubmit={(event) => { event.preventDefault(); void inspectTrace(); }}>
          <span className="query-index">02</span>
          <div><h3>查看完整因果链</h3><p>还原同一调用链路下的父子、补偿和恢复关系。</p></div>
          <GovernanceField id="evidence-trace-id" label="调用链编号" help="同一任务中的父调用、子调用和补偿调用共享一个编号，用它可以还原完整因果关系。" hint="查询单次调用后会自动带入。"><input id="evidence-trace-id" aria-label="调用链编号" placeholder="粘贴完整调用链编号" value={traceId} onChange={(event) => setTraceId(event.target.value)} required /></GovernanceField>
          <button className="query-action-button">查看因果链</button>
        </form>
        <form className="evidence-query-card" onSubmit={(event) => { event.preventDefault(); void searchAudit(); }}>
          <span className="query-index">03</span>
          <div><h3>检索审计事件</h3><p>筛选当前工作空间中的治理动作与安全事件。</p></div>
          <GovernanceField id="evidence-event-type" label="事件类型" help="选择常见治理事件；全部事件会返回当前工作空间内的所有记录。" hint="不确定类型时选择“全部事件”。"><select id="evidence-event-type" aria-label="审计事件类型" value={auditEventOptions.some((option) => option.value === eventType) ? eventType : ""} onChange={(event) => setEventType(event.target.value)}><option value="">全部事件</option>{auditEventOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></GovernanceField>
          <details className="advanced-filter"><summary>按事件代码精确筛选</summary><label htmlFor="evidence-event-code">事件代码</label><input id="evidence-event-code" aria-label="事件代码" placeholder="例如 TOOL_DISABLED" value={eventType} onChange={(event) => setEventType(event.target.value)} /></details>
          <button className="query-action-button">检索事件</button>
        </form>
      </div>

      <div className="governance-list-heading evidence-heading"><div><h3>检索结果</h3><p>查询结果仅展示治理所需的脱敏信息。</p></div></div>
      <div className="evidence-results" ref={resultsRef}>
        {call && (
          <article className="result-card call-evidence">
            <div className="result-heading"><div><span className={`status-badge ${callStatusTone(call.status, call.policy_reason_code)}`} title={call.status}>{callStatusLabel(call.status, call.environment, call.policy_reason_code)}</span><h3>{toolName(call.tool_id)}</h3></div><span className="short-id" title={call.id}>调用 {call.id.slice(0, 8)}</span></div>
            <dl className="record-metadata"><div><dt>策略原因</dt><dd>{call.policy_reason_code ? reasonCodeLabel(call.policy_reason_code) : "无"}</dd></div><div><dt>执行尝试</dt><dd>{call.attempts?.map((attempt) => `第 ${attempt.attempt} 次：${statusLabel(attempt.status)} · ${attempt.duration_ms ?? "-"} 毫秒`).join("；") || "无"}</dd></div></dl>
            <details className="technical-details"><summary>查看完整编号与原始代码</summary><dl><div><dt>调用编号</dt><dd><code>{call.id}</code></dd></div><div><dt>调用链编号</dt><dd><code>{call.trace_id}</code></dd></div><div><dt>状态代码</dt><dd><code>{call.status}</code></dd></div>{call.policy_reason_code && <div><dt>判定代码</dt><dd><code>{call.policy_reason_code}</code></dd></div>}</dl></details>
            <div className="code-block"><span>脱敏输入</span><pre>{JSON.stringify(call.arguments, null, 2)}</pre></div>
          </article>
        )}
        {trace && (
          <article className="result-card trace-evidence">
            <div className="result-heading"><div><h3>因果链</h3><p>{trace.calls.length} 个调用节点 · {trace.edges.length} 条关系</p></div><span className="short-id" title={traceId}>编号 {traceId.slice(0, 8)}</span></div>
            <TraceDiagram trace={trace} tools={tools} />
          </article>
        )}
        {!!events.length && (
          <article className="result-card audit-evidence">
            <div className="result-heading"><div><h3>审计事件</h3><p>共检索到 {events.length} 条记录</p></div></div>
            <div className="timeline">{events.map((event) => <article key={event.id}><span>{event.sequence}</span><div><strong title={event.event_type}>{auditEventLabel(event.event_type)}</strong><small>{new Date(event.occurred_at).toLocaleString("zh-CN")} · 来源：{auditSourceLabel(event.source)}</small><details className="technical-details"><summary>事件代码</summary><code>{event.event_type}</code></details></div></article>)}</div>
          </article>
        )}
        {!hasEvidence && <GovernanceEmptyState title="等待检索治理证据" description="从上方选择一种检索方式。查询结果会在这里按调用、因果链和审计事件分组展示。" />}
      </div>
    </section>
  );
}
