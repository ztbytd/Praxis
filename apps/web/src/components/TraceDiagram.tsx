import { callStatusLabel, callStatusTone, traceRelationLabel } from "../presentation";
import type { Tool, Trace } from "../types";

export default function TraceDiagram({ trace, tools }: { trace: Trace; tools: Tool[] }) {
  const names = new Map(tools.map((tool) => [tool.id, tool.name]));
  const calls = new Map(trace.calls.map((call) => [call.id, call]));
  return (
    <div className="trace-graph">
      {trace.calls.map((call) => (
        <article className={call.environment === "recovery" ? "trace-recovery-node" : ""} key={call.id}>
          <span className={`status-badge ${callStatusTone(call.status, call.policy_reason_code)}`}>{callStatusLabel(call.status, call.environment, call.policy_reason_code)}</span>
          <strong>{names.get(call.tool_id) || `工具 ${call.tool_id.slice(0, 8)}`}</strong>
          <small>调用 {call.id.slice(0, 8)}</small>
          {call.parent_call_id && <small>{call.environment === "recovery" ? "补偿触发" : "父调用"} {call.parent_call_id.slice(0, 8)}</small>}
        </article>
      ))}
      <div className="trace-edges" aria-label="调用关系">
        {trace.edges.map((edge) => (
          <span key={`${edge.from_call_id}-${edge.to_call_id}`}>
            {edge.from_call_id.slice(0, 8)} → {edge.to_call_id.slice(0, 8)} · {calls.get(edge.to_call_id)?.environment === "recovery" ? "补偿调用" : traceRelationLabel(edge.relation)}
          </span>
        ))}
      </div>
    </div>
  );
}
