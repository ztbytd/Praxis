import { FormEvent, useMemo, useState } from "react";

import { apiRequest } from "../api";
import { SchemaField } from "../schemaForm";
import { buildSchemaArguments, initialSchemaValue } from "../schemaValues";
import type { DiscoveryTool, ToolCall } from "../types";
import SelectMenu from "./SelectMenu";

type Props = { workspaceId: string; principalId: string; accessToken: string; onMessage: (value: string) => void };

export default function ExecutePanel({ workspaceId, principalId, accessToken, onMessage }: Props) {
  const [tools, setTools] = useState<DiscoveryTool[]>([]);
  const [toolId, setToolId] = useState("");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [call, setCall] = useState<ToolCall | null>(null);
  const selected = useMemo(() => tools.find((tool) => tool.id === toolId), [tools, toolId]);

  async function discover() {
    if (!principalId) { onMessage("请先填写调用主体 ID。"); return; }
    try {
      const response = await apiRequest<{ tools: DiscoveryTool[] }>(`/v1/tools/discovery?workspace_id=${encodeURIComponent(workspaceId)}&principal_id=${encodeURIComponent(principalId)}&environment=development`, {}, undefined, accessToken);
      const first = response.tools[0];
      setTools(response.tools);
      setToolId(first?.id ?? "");
      setValues(
        first
          ? initialSchemaValue(first.input_schema) as Record<string, unknown>
          : {},
      );
      onMessage(response.tools.length ? `发现 ${response.tools.length} 个可用工具。` : "当前主体没有可用工具。");
    } catch (error) { onMessage(error instanceof Error ? error.message : "工具发现失败"); }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!selected) return;
    const argumentsValue = buildSchemaArguments(selected.input_schema, values);
    try {
      const result = await apiRequest<ToolCall>("/v1/tool-calls", {
        method: "POST",
        headers: { "Idempotency-Key": `console-${crypto.randomUUID()}` },
        body: JSON.stringify({ workspace_id: workspaceId, principal_id: principalId, tool_id: selected.id, arguments: argumentsValue }),
      }, undefined, accessToken);
      setCall(result); onMessage(`调用状态：${result.status}，决策原因：${result.policy_reason_code ?? "-"}`);
    } catch (error) { onMessage(error instanceof Error ? error.message : "调用提交失败"); }
  }

  async function cancel() {
    if (!call) return;
    try {
      const result = await apiRequest<ToolCall>(
        `/v1/tool-calls/${call.id}/cancel?workspace_id=${encodeURIComponent(workspaceId)}`,
        {
          method: "POST",
          body: JSON.stringify({ reason: "Cancelled from governance console" }),
        },
        undefined,
        accessToken,
      );
      setCall(result);
      onMessage("待执行调用已取消，不会进入工具执行器。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "调用取消失败");
    }
  }

  return (
    <section className="workspace-panel" aria-labelledby="execute-title">
      <div className="panel-heading"><div><h2 id="execute-title">Schema 驱动调用</h2></div><button onClick={discover}>发现工具</button></div>
      <form className="stack-form" onSubmit={submit}>
        <SelectMenu ariaLabel="执行工具" value={toolId} options={[{ value: "", label: "选择工具" }, ...tools.map((tool) => ({ value: tool.id, label: `${tool.name} · ${tool.required_action}` }))]} onChange={(nextId) => {
          const nextTool = tools.find((tool) => tool.id === nextId);
          setToolId(nextId);
          setValues(
            nextTool
              ? initialSchemaValue(nextTool.input_schema) as Record<string, unknown>
              : {},
          );
        }} required />
        {selected && <SchemaField
          schema={selected.input_schema}
          value={values}
          label="调用参数"
          required
          onChange={(next) => setValues(next as Record<string, unknown>)}
        />}
        <button className="primary-button" disabled={!selected}>提交治理调用</button>
      </form>
      {call && <article className="result-card"><span className="risk-chip">{call.status}</span><h3>{call.id}</h3><p>Trace {call.trace_id}</p><pre>{JSON.stringify(call.result ?? call.error ?? call.arguments, null, 2)}</pre>{call.status === "PENDING_APPROVAL" && <button onClick={() => void cancel()}>取消待执行调用</button>}</article>}
    </section>
  );
}
