import { describe, expect, it } from "vitest";

import { approvalCallSummary } from "./approvalCallSummary";

describe("approvalCallSummary", () => {
  it("shows a single message as readable call content", () => {
    expect(approvalCallSummary({ message: "长列表卡片排版样本 08" })).toEqual({
      label: "调用内容",
      text: "长列表卡片排版样本 08",
    });
  });

  it("keeps other argument shapes concise without exposing credentials", () => {
    expect(approvalCallSummary({ city: "Shenzhen", token: "secret-value" })).toEqual({
      label: "参数摘要",
      text: "城市：Shenzhen；令牌：已隐藏",
    });
    expect(approvalCallSummary({ payload: { id: 1 }, items: [1, 2], enabled: false })).toEqual({
      label: "参数摘要",
      text: "payload：对象（1 项）；items：列表（2 项）；另有 1 项",
    });
    expect(approvalCallSummary({ message: "  发布\n申请  ", enabled: true })).toEqual({
      label: "调用内容",
      text: "发布 申请 · 另有 1 项参数",
    });
    expect(approvalCallSummary(JSON.parse('{"__proto__":"自定义字段"}') as Record<string, unknown>)).toEqual({
      label: "参数摘要",
      text: "__proto__：自定义字段",
    });
  });

  it("distinguishes unavailable, empty and blank values", () => {
    expect(approvalCallSummary(null)).toEqual({ label: "调用参数", text: "暂不可用" });
    expect(approvalCallSummary({})).toEqual({ label: "调用参数", text: "无需填写参数" });
    expect(approvalCallSummary({ message: "  " })).toEqual({ label: "调用内容", text: "未填写" });
    expect(approvalCallSummary({ message: "***REDACTED***" })).toEqual({ label: "调用内容", text: "已脱敏" });
  });

  it("truncates long text by characters", () => {
    const summary = approvalCallSummary({ message: "测".repeat(60) });
    expect(summary.text).toBe(`${"测".repeat(56)}…`);
  });
});
