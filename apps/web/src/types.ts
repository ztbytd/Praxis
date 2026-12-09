export type Tool = {
  id: string;
  slug: string;
  name: string;
  description: string;
  status: string;
};

export type Workspace = {
  id: string;
  slug: string;
  name: string;
  status: "ACTIVE" | "SUSPENDED";
  default_approver_account_ids: string[];
};

export type Account = {
  id: string;
  username: string;
  display_name: string;
  email: string;
  status: "ACTIVE" | "DISABLED";
  email_verified: boolean;
};

export type UserSession = {
  access_token: string;
  token_type: "bearer";
  expires_at: string;
  account: Account;
};

export type Agent = {
  id: string;
  workspace_id: string;
  slug: string;
  name: string;
  description: string;
  kind: "AGENT";
  status: "ACTIVE" | "DISABLED" | "ARCHIVED";
  roles: string[];
  account_id: string | null;
  approver_mode: "INHERIT" | "OVERRIDE" | "EXTEND";
  approver_account_ids: string[];
};

export type AgentRegistration = {
  agent: Agent;
  credential: {
    access_token: string;
    token_type: string;
    expires_at: string;
  };
};

export type EffectivePermission = {
  tool_id: string;
  tool_slug: string;
  tool_name: string;
  tool_version: number;
  outcome: "ALLOW" | "REQUIRE_APPROVAL" | "DENY";
  reason_code: string;
  matched_policy_version_ids: string[];
};

export type ResolvedLimits = {
  workspace_calls_per_minute: number;
  principal_calls_per_minute: number;
  tool_calls_per_minute: number;
  trace_call_budget: number;
  max_trace_depth: number;
  max_repeated_signature: number;
};

export type AgentValidation = {
  status: "READY" | "WARNING" | "BLOCKED";
  valid: boolean;
  checks: Array<{ code: string; passed: boolean; message: string }>;
  accessible_tool_count: number;
  recent_call_count: number;
  recent_denied_count: number;
  recent_failed_count: number;
  resolved_limits: ResolvedLimits;
};

export type ResourceLimitProfile = {
  calls_per_minute: number | null;
  trace_call_budget: number | null;
  max_trace_depth: number | null;
  max_repeated_signature: number | null;
};

export type ToolVersion = {
  id: string;
  version: number;
  status: string;
  adapter_type: "HTTP" | "FUNCTION" | "MCP" | "DATABASE";
  input_schema: JsonSchema;
  risk_level: string;
  recovery_type: string;
};

export type JsonSchema = {
  type?: "object" | "array" | "string" | "number" | "integer" | "boolean";
  title?: string;
  description?: string;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  enum?: unknown[];
  default?: unknown;
};

export type Policy = {
  id: string;
  name: string;
  status: string;
  effect: string;
  priority: number;
  subjects: Record<string, unknown>;
  resources: Record<string, unknown>;
  conditions: Record<string, unknown>;
};

export type Approval = {
  id: string;
  call_id: string;
  status: string;
  requested_by_principal_id: string;
  request_reason: string;
  expires_at: string;
  decided_at?: string | null;
  decision_comment?: string | null;
  tool_id?: string | null;
  tool_name?: string | null;
  requested_by_name?: string | null;
  decided_by_name?: string | null;
  call_arguments?: Record<string, unknown> | null;
};

export type ToolCall = {
  id: string;
  trace_id: string;
  parent_call_id: string | null;
  tool_id: string;
  environment?: string;
  created_at?: string;
  status: string;
  policy_reason_code: string | null;
  arguments: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: Record<string, unknown> | null;
  attempts?: Array<{
    attempt: number;
    status: string;
    duration_ms: number | null;
  }>;
};

export type Trace = {
  trace_id: string;
  calls: ToolCall[];
  edges: Array<{ from_call_id: string; to_call_id: string; relation: string }>;
};

export type AuditEvent = {
  id: string;
  aggregate_id: string;
  sequence: number;
  event_type: string;
  payload: Record<string, unknown>;
  occurred_at: string;
  source: string;
};

export type DiscoveryTool = Tool & {
  version: number;
  input_schema: JsonSchema;
  risk_level: string;
  required_action: string;
};
