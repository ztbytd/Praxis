type CallSummary = { label: string; text: string };

const contentKeys = ["message", "content", "text", "prompt"];
const fieldLabels: Record<string, string> = {
  query: "查询词",
  search_query: "查询词",
  city: "城市",
  url: "地址",
  token: "令牌",
};

export function approvalCallSummary(argumentsValue: Record<string, unknown> | null | undefined): CallSummary {
  if (!argumentsValue) return { label: "调用参数", text: "暂不可用" };
  const entries = Object.entries(argumentsValue);
  if (!entries.length) return { label: "调用参数", text: "无需填写参数" };

  const content = contentKeys.find((key) => Object.hasOwn(argumentsValue, key));
  if (content) {
    const extraCount = entries.length - 1;
    return {
      label: "调用内容",
      text: `${formatValue(argumentsValue[content])}${extraCount ? ` · 另有 ${extraCount} 项参数` : ""}`,
    };
  }

  const visible = entries.slice(0, 2).map(([key, value]) => {
    const preview = /token|password|secret|authorization|api[_-]?key|credential/i.test(key) ? "已隐藏" : formatValue(value);
    const label = Object.hasOwn(fieldLabels, key) ? fieldLabels[key] : key;
    return `${label}：${preview}`;
  });
  const remaining = entries.length - visible.length;
  return {
    label: "参数摘要",
    text: `${visible.join("；")}${remaining ? `；另有 ${remaining} 项` : ""}`,
  };
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "未填写";
  if (typeof value === "string") {
    if (value === "***REDACTED***") return "已脱敏";
    const normalized = value.replace(/\s+/g, " ").trim();
    if (!normalized) return "未填写";
    const characters = Array.from(normalized);
    return characters.length > 56 ? `${characters.slice(0, 56).join("")}…` : normalized;
  }
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "number") return String(value);
  if (Array.isArray(value)) return `列表（${value.length} 项）`;
  if (typeof value === "object") return `对象（${Object.keys(value).length} 项）`;
  return "无法预览";
}
