import { useCallback, useEffect, useState, type FormEvent } from "react";

import { apiRequest } from "../api";
import { approvalReasonLabel, statusLabel } from "../presentation";
import type { Account, Agent, Approval, Workspace } from "../types";
import { GovernanceEmptyState, GovernanceSectionHeader } from "./GovernanceSurface";
import ModalDialog from "./ModalDialog";
import SelectMenu from "./SelectMenu";
import { approvalCallSummary } from "./approvalCallSummary";

type Props = {
  workspaceId: string;
  adminKey: string;
  currentAccount: Account | null;
  workspace: Workspace | null;
  onMessage: (value: string) => void;
};
type Decision = { approval: Approval; action: "approve" | "reject" } | null;
const approvalStatusOptions = [
  { value: "", label: "全部状态" },
  { value: "PENDING", label: "待审批" },
  { value: "APPROVED", label: "已批准" },
  { value: "REJECTED", label: "已拒绝" },
  { value: "EXPIRED", label: "已过期" },
] as const;

export default function ApprovalPanel({
  workspaceId,
  adminKey,
  currentAccount,
  workspace,
  onMessage,
}: Props) {
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [status, setStatus] = useState("PENDING");
  const [decision, setDecision] = useState<Decision>(null);
  const [comment, setComment] = useState("");
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const decisionSummary = decision ? approvalCallSummary(decision.approval.call_arguments) : null;

  const load = useCallback(async (announce = true) => {
    setLoading(true);
    try {
      const suffix = status ? `&status=${status}` : "";
      const workspaceQuery = encodeURIComponent(workspaceId);
      const [records, agentRecords] = await Promise.all([
        apiRequest<Approval[]>(`/v1/approvals?workspace_id=${workspaceQuery}${suffix}`, {}, adminKey),
        apiRequest<Agent[]>(`/v1/admin/agents?workspace_id=${workspaceQuery}&include_archived=true`, {}, adminKey),
      ]);
      setApprovals(records);
      setAgents(agentRecords);
      if (announce) onMessage(records.length ? `已加载 ${records.length} 条审批记录。` : "当前筛选条件下没有审批记录。");
    } catch (error) {
      setApprovals([]);
      onMessage(error instanceof Error ? error.message : "审批加载失败");
    } finally {
      setLoading(false);
    }
  }, [adminKey, onMessage, status, workspaceId]);

  useEffect(() => {
    void load(false);
  }, [load]);

  function canReview(approval: Approval) {
    if (!currentAccount || !workspace) return false;
    const agent = agents.find((item) => item.id === approval.requested_by_principal_id);
    if (!agent) return false;
    const inherited = workspace.default_approver_account_ids.includes(currentAccount.id);
    const assigned = agent.approver_account_ids.includes(currentAccount.id);
    if (agent.approver_mode === "OVERRIDE") return assigned;
    if (agent.approver_mode === "EXTEND") return inherited || assigned;
    return inherited;
  }

  function openDecision(approval: Approval, action: "approve" | "reject") {
    setComment("");
    setDecision({ approval, action });
  }

  async function submitDecision(event: FormEvent) {
    event.preventDefault();
    if (!decision || submitting) return;
    if (decision.action === "reject" && !comment.trim()) {
      onMessage("拒绝调用时必须填写审批意见。");
      return;
    }
    setSubmitting(true);
    try {
      await apiRequest(
        `/v1/approvals/${decision.approval.id}/${decision.action}?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: "POST", body: JSON.stringify({ comment: comment.trim() }) },
        adminKey,
      );
      const action = decision.action;
      setDecision(null);
      setComment("");
      await load(false);
      onMessage(action === "approve" ? "调用已批准并恢复执行。" : "调用已拒绝。");
    } catch (error) {
      onMessage(error instanceof Error ? error.message : "审批操作失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="workspace-panel governance-page approval-page" aria-labelledby="approval-title">
      <GovernanceSectionHeader
        title="审批队列"
        titleId="approval-title"
        description="审批身份来自当前登录账号；只有空间或智能体授权的审批人可以作出决定。"
      />

      <div className="governance-toolbar approval-filter-toolbar">
        <div className="field approval-status-field"><span>记录状态</span><SelectMenu ariaLabel="记录状态" value={status} options={approvalStatusOptions} onChange={setStatus} /></div>
        <button type="button" disabled={loading} aria-busy={loading} onClick={() => void load()}>{loading ? "正在刷新…" : "刷新记录"}</button>
      </div>

      <div className="governance-list-heading"><h3>审批记录</h3><span className="approval-record-count">共 {approvals.length} 条</span></div>
      <div className="record-list governance-record-list">
        {approvals.map((approval) => {
          const allowed = canReview(approval);
          const summary = approvalCallSummary(approval.call_arguments);
          return (
            <article className="record-card approval-record" key={approval.id}>
              <div className="record-main">
                <span className={`status-badge ${approval.status.toLowerCase()}`}>{approvalStatusLabel(approval.status)}</span>
                <h3>{approval.tool_name || "未命名工具"}</h3>
                <p className="approval-record-subtitle">{approval.requested_by_name || "未知申请方"} · {approvalReasonLabel(approval.request_reason)}</p>
                <p className="approval-operation-preview"><strong>{summary.label}：</strong>{summary.text}</p>
                <dl className="record-metadata"><div><dt>调用编号</dt><dd title={approval.call_id}>{approval.call_id.slice(0, 8)}</dd></div><div><dt>{approval.status === "PENDING" ? "到期时间" : approval.status === "EXPIRED" ? "过期时间" : "决定时间"}</dt><dd>{new Date(approval.status === "PENDING" || approval.status === "EXPIRED" ? approval.expires_at : approval.decided_at || approval.expires_at).toLocaleString("zh-CN")}</dd></div>{approval.decided_by_name && <div><dt>审批人</dt><dd>{approval.decided_by_name}</dd></div>}</dl>
                {approval.status === "EXPIRED" ? <p className="approval-decision-comment">审批超时，未作决定</p> : approval.decision_comment && <p className="approval-decision-comment">审批意见：{approval.decision_comment}</p>}
                <details className="technical-details"><summary aria-label={`查看调用 ${approval.call_id.slice(0, 8)} 的完整编号`}>查看完整编号</summary><dl><div><dt>调用编号</dt><dd><code>{approval.call_id}</code></dd></div><div><dt>申请主体</dt><dd><code>{approval.requested_by_principal_id}</code></dd></div></dl></details>
              </div>
              {approval.status === "PENDING" && (allowed
                ? <div className="decision-actions"><button type="button" aria-label={`拒绝调用 ${approval.call_id.slice(0, 8)}：${approval.tool_name || "未命名工具"}`} onClick={() => openDecision(approval, "reject")}>拒绝</button><button type="button" className="primary-button" aria-label={`批准调用 ${approval.call_id.slice(0, 8)}：${approval.tool_name || "未命名工具"}`} onClick={() => openDecision(approval, "approve")}>批准</button></div>
                : <p className="approval-readonly-note">当前账号不是该智能体的审批人，仅可查看。</p>)}
            </article>
          );
        })}
        {!approvals.length && !loading && <GovernanceEmptyState title="当前没有审批记录" description="新的受控调用触发人工审批后，会出现在这里；也可以切换状态查看历史记录。" />}
      </div>

      {decision && (
        <ModalDialog label={decision.action === "approve" ? "批准调用" : "拒绝调用"} onClose={() => setDecision(null)} closeOnEscape={!submitting}>
          <form className="modal-card approval-decision-modal" onSubmit={submitDecision}>
            <header><div><p className="section-label">审批决定</p><h2>{decision.action === "approve" ? "批准调用" : "拒绝调用"}</h2></div><button type="button" className="modal-close-button" aria-label="关闭审批窗口" disabled={submitting} onClick={() => setDecision(null)}>×</button></header>
            <dl className="approval-decision-context">
              <div><dt>调用工具</dt><dd>{decision.approval.tool_name || "未命名工具"}</dd></div>
              <div><dt>申请方</dt><dd>{decision.approval.requested_by_name || "未知申请方"}</dd></div>
              <div><dt>审批原因</dt><dd>{approvalReasonLabel(decision.approval.request_reason)}</dd></div>
              <div><dt>本次审批人</dt><dd>{currentAccount?.display_name} · {currentAccount?.username}</dd></div>
            </dl>
            <p className="approval-operation-summary"><strong>{decisionSummary?.label}：</strong>{decisionSummary?.text}</p>
            <details className="technical-details approval-operation-details"><summary>查看脱敏参数与完整编号</summary><pre>{JSON.stringify(decision.approval.call_arguments || {}, null, 2)}</pre><code>{decision.approval.call_id}</code></details>
            <label className="field">本次审批意见<textarea rows={4} required={decision.action === "reject"} value={comment} onChange={(event) => setComment(event.target.value)} placeholder={decision.action === "reject" ? "拒绝时必须说明原因" : "批准意见可选"} /></label>
            <div className="approval-decision-actions"><button type="button" disabled={submitting} onClick={() => setDecision(null)}>取消</button><button className={decision.action === "approve" ? "primary-button" : "danger-button"} disabled={submitting || (decision.action === "reject" && !comment.trim())} aria-busy={submitting}>{submitting ? "正在提交…" : decision.action === "approve" ? "确认批准" : "确认拒绝"}</button></div>
          </form>
        </ModalDialog>
      )}
    </section>
  );
}

function approvalStatusLabel(status: string) {
  return statusLabel(status);
}
