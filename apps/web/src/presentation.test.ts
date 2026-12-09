import { describe, expect, it } from "vitest";

import {
  auditEventLabel,
  auditSourceLabel,
  callStatusLabel,
  callStatusTone,
  localizeAgentTerm,
  reasonCodeLabel,
  statusLabel,
  traceRelationLabel,
  validationCheckLabel,
} from "./presentation";

describe("presentation labels", () => {
  it("translates governance statuses without exposing unknown codes as primary labels", () => {
    expect(statusLabel("READY")).toBe("可接入");
    expect(statusLabel("REQUIRE_APPROVAL")).toBe("需要审批");
    expect(statusLabel("CUSTOM_CODE")).toBe("其他状态");
    expect(callStatusLabel("DENIED", "development", "APPROVAL_EXPIRED")).toBe("审批已过期");
    expect(callStatusLabel("DENIED", "development", "APPROVAL_REJECTED")).toBe("审批已拒绝");
    expect(callStatusLabel("SUCCEEDED", "recovery")).toBe("补偿成功");
    expect(callStatusTone("DENIED", "APPROVAL_EXPIRED")).toBe("expired");
  });

  it("translates known audit sources and trace relations", () => {
    expect(auditSourceLabel("API")).toBe("接口服务");
    expect(auditSourceLabel("praxis-api")).toBe("治理接口服务");
    expect(traceRelationLabel("PARENT_CHILD")).toBe("父子调用");
  });

  it("uses Chinese labels for audit events and policy reasons", () => {
    expect(auditEventLabel("TOOL_DISABLED")).toBe("工具已停用");
    expect(auditEventLabel("NEW_EVENT")).toBe("其他治理事件");
    expect(reasonCodeLabel("POLICY_DENY")).toBe("策略拒绝");
  });

  it("uses readable names for validation checks", () => {
    expect(validationCheckLabel("AGENT_ACTIVE")).toBe("智能体状态");
    expect(validationCheckLabel("TOOLS_ACCESSIBLE")).toBe("工具权限");
  });

  it("localizes server messages that still use the domain term Agent", () => {
    expect(localizeAgentTerm("Agent 已启用")).toBe("智能体已启用");
  });
});
