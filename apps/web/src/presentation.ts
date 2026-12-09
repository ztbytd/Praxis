const statusLabels: Record<string, string> = {
  ACTIVE: "正常",
  DISABLED: "已禁用",
  ARCHIVED: "已归档",
  READY: "可接入",
  WARNING: "待完善",
  BLOCKED: "已阻断",
  ALLOW: "允许",
  REQUIRE_APPROVAL: "需要审批",
  DENY: "拒绝",
  RECEIVED: "已接收",
  VALIDATING: "校验中",
  PENDING: "待审批",
  PENDING_APPROVAL: "待审批",
  DENIED: "已拒绝",
  APPROVED: "已批准",
  REJECTED: "已拒绝",
  EXPIRED: "已过期",
  EXECUTING: "执行中",
  SUCCEEDED: "已成功",
  FAILED: "已失败",
  UNKNOWN: "结果未知",
  CANCELLED: "已取消",
  DRAFT: "草稿",
  PUBLISHED: "已发布",
};

const auditEventLabels: Record<string, string> = {
  AGENT_REGISTERED: "智能体已注册",
  AGENT_UPDATED: "智能体状态已更新",
  AGENT_ARCHIVED: "智能体已归档",
  AGENT_ROLES_REPLACED: "策略角色已更新",
  AGENT_APPROVERS_REPLACED: "审批人已更新",
  RESOURCE_LIMIT_PROFILE_UPDATED: "资源限额已更新",
  ACCESS_TOKEN_ISSUED: "访问令牌已签发",
  TOOL_DISABLED: "工具已停用",
  TOOL_ENABLED: "工具已启用",
  TOOL_DRAFT_DELETED: "工具草稿已删除",
  TOOL_VERSION_DRAFT_DISCARDED: "工具版本草稿已删除",
  POLICY_CREATED: "访问策略已创建",
  APPROVAL_APPROVED: "审批已批准",
  APPROVAL_REJECTED: "审批已拒绝",
  APPROVAL_EXPIRED: "审批已过期",
  CALL_RECEIVED: "调用已接收",
  CALL_VALIDATING: "调用校验中",
  CALL_PENDING_APPROVAL: "调用等待审批",
  CALL_EXECUTING: "调用执行中",
  CALL_DENIED: "调用已拒绝",
  CALL_CANCELLED: "调用已取消",
  EXECUTION_STARTED: "执行已开始",
  EXECUTION_SUCCEEDED: "执行成功",
  EXECUTION_FAILED: "执行失败",
  EXECUTION_RETRY_SCHEDULED: "已安排重试",
  RECOVERY_PLANNED: "已安排恢复",
  RECOVERY_SUCCEEDED: "恢复成功",
  RECOVERY_FAILED: "恢复失败",
  RECOVERY_MANUAL_REVIEW: "需要人工处理",
};

const reasonLabels: Record<string, string> = {
  POLICY_ALLOW: "策略允许",
  POLICY_APPROVAL_REQUIRED: "策略要求审批",
  POLICY_DENY: "策略拒绝",
  RISK_R2_APPROVAL_REQUIRED: "高风险操作需审批",
  APPROVAL_EXPIRED: "审批已过期",
  APPROVAL_REJECTED: "审批已拒绝",
  PRINCIPAL_RATE_LIMITED: "智能体调用频率已达上限",
  TOOL_RATE_LIMITED: "工具调用频率已达上限",
  WORKSPACE_RATE_LIMITED: "工作空间调用频率已达上限",
  REPEATED_CALL_LIMIT: "重复调用次数已达上限",
  RESOURCE_LIMIT_OK: "资源限额检查通过",
};

const sourceLabels: Record<string, string> = {
  api: "接口服务",
  "praxis-api": "治理接口服务",
  "praxis-worker": "后台任务服务",
  worker: "后台任务",
  system: "系统",
};

const relationLabels: Record<string, string> = {
  PARENT_CHILD: "父子调用",
};

const validationCheckLabels: Record<string, string> = {
  AGENT_ACTIVE: "智能体状态",
  ROLES_CONFIGURED: "策略角色",
  JWT_SIGNING_READY: "凭据签发",
  TOOLS_ACCESSIBLE: "工具权限",
};

export function statusLabel(value: string) {
  return statusLabels[value] ?? "其他状态";
}

export function auditEventLabel(value: string) {
  return auditEventLabels[value] ?? "其他治理事件";
}

export function reasonCodeLabel(value: string) {
  return reasonLabels[value] ?? "其他判定原因";
}

export const auditEventOptions = Object.entries(auditEventLabels).map(([value, label]) => ({ value, label }));

export function auditSourceLabel(value: string) {
  return sourceLabels[value.toLowerCase()] ?? "其他来源";
}

export function traceRelationLabel(value: string) {
  return relationLabels[value] ?? "其他关系";
}

export function callStatusLabel(status: string, environment?: string, reasonCode?: string | null) {
  if (environment === "recovery") return status === "SUCCEEDED" ? "补偿成功" : `补偿${statusLabel(status)}`;
  if (status === "DENIED" && reasonCode === "APPROVAL_EXPIRED") return "审批已过期";
  if (status === "DENIED" && reasonCode === "APPROVAL_REJECTED") return "审批已拒绝";
  return statusLabel(status);
}

export function callStatusTone(status: string, reasonCode?: string | null) {
  return status === "DENIED" && reasonCode === "APPROVAL_EXPIRED" ? "expired" : status.toLowerCase();
}

export function approvalReasonLabel(value: string) {
  return reasonCodeLabel(value);
}

export function validationCheckLabel(value: string) {
  return validationCheckLabels[value] ?? "接入条件";
}

export function localizeAgentTerm(value: string) {
  return value.replaceAll("Agent ", "智能体").replaceAll("Agent", "智能体").replaceAll("JWT 签发配置", "访问令牌签发配置");
}
