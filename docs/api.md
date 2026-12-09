# Praxis API 使用基线

API 默认监听 `http://localhost:8000`。运行服务后，交互式 OpenAPI 位于 `/docs`，机器可读规范位于 `/openapi.json`；代码中的 FastAPI 模型是最终接口契约。

## 认证与公共请求头

账号注册先调用 `POST /v1/auth/register-code`（`{"email":"..."}`），收到六位邮箱验证码后调用 `POST /v1/auth/register`，在原有注册字段中增加 `verification_code`。验证码 10 分钟有效，连续输错 5 次失效，发送间隔至少 60 秒。`POST /v1/auth/login` 支持用户名或邮箱。`POST /v1/auth/forgot-password` 向已注册且启用的邮箱发送一次性**重置链接**，不是数字验证码；未注册邮箱返回 404 和“该邮箱未注册，请先注册账号”，已停用账号返回 403；链接提交至 `POST /v1/auth/reset-password`。邮件服务不可用时，发送入口返回 503。已有账号不因新注册校验配置而被锁定。

- `/v1/admin/*` 请求使用登录用户的短期 Bearer 会话并按空间成员角色授权；受信运维和自动化测试可使用 `X-Praxis-Admin-Key` 旁路；
- `POST /v1/tool-calls` 必须携带长度为 8–160 的 `Idempotency-Key`；同一次逻辑副作用调用应复用同一值；
- 执行、发现、审批和追溯接口必须携带 `Authorization: Bearer <token>`。令牌由管理接口为活动主体签发，服务端会将令牌身份与请求中的 `workspace_id`、`principal_id` 绑定校验；
- 管理密钥可作为受信运维旁路访问执行面，用于恢复和自动化测试；普通调用方不得持有该密钥；
- 查询接口使用显式 `workspace_id` 过滤，跨工作空间令牌请求返回拒绝。

## 控制面

| 接口 | 用途 |
|---|---|
| `POST /v1/admin/workspaces` | 创建工作空间 |
| `GET /v1/admin/workspaces` | 查询工作空间 |
| `GET/PATCH /v1/admin/workspaces/{workspace_id}` | 查询或更新工作空间 |
| `POST /v1/admin/workspaces/{workspace_id}/principals` | 创建显式 slug 的用户或其他主体 |
| `GET /v1/admin/principals` | 查询工作空间主体 |
| `POST /v1/admin/principals/{principal_id}/access-token` | 为活动主体签发短期 JWT |
| `POST /v1/admin/agents/register` | 原子注册 Agent、角色、可选限额并返回一次性 JWT |
| `GET/PATCH /v1/admin/agents/{agent_id}` | 查询或更新 Agent |
| `PUT /v1/admin/agents/{agent_id}/roles` | 替换 Agent 角色 |
| `GET /v1/admin/agents/{agent_id}/validation` | 无模型、无工具调用的接入校验 |
| `GET /v1/admin/agents/{agent_id}/permissions` | 查询 Agent 对已发布工具的有效权限 |
| `GET/PUT /v1/admin/agents/{agent_id}/limits` | 查询或覆盖 Agent 限额 |
| `GET/PUT /v1/admin/workspaces/{workspace_id}/limits` | 查询或覆盖工作空间默认限额 |
| `GET /v1/admin/agents/{agent_id}/tool-calls` | 查询 Agent 的受治理调用 |
| `GET/POST /v1/admin/tools` | 查询或注册工具 |
| `GET/POST /v1/admin/tools/{tool_id}/versions` | 查询或创建不可变版本 |
| `POST /v1/admin/tools/{tool_id}/versions/{version}/publish` | 发布版本 |
| `GET/POST /v1/admin/policies` | 查询或创建策略 |
| `POST /v1/admin/policy-decisions/evaluate` | 预览可解释策略决策 |
| `GET /v1/admin/audit-events` | 按主体、工具、状态、事件和时间检索审计 |
| `GET /v1/admin/audit-events/export` | 按时间窗口导出 Ed25519 签名的审计事件和链头 |
| `GET /v1/admin/recovery-actions` | 查询恢复与人工处置动作 |

管理密钥旁路在服务端未配置时不可用；用户会话按空间角色授权，跨空间访问拒绝。

签名导出接受必填 `workspace_id` 以及可选 `occurred_from`、`occurred_to`。未给出截止时间时，服务端在请求开始时固定 UTC 截止点。超过 `PRAXIS_AUDIT_EXPORT_MAX_EVENTS` 时返回 `422` 而不是截断结果；未配置 `PRAXIS_AUDIT_SIGNING_PRIVATE_KEY` 时返回 `503`。导出、验证、轮换和外部归档流程见 [签名审计导出](audit-exports.md)。

工具版本的 `adapter_type=DATABASE` 只接受 `adapter_config={"operation":"praxis.atomic_batch"}`，并且必须声明 `recovery_type=TRANSACTIONAL`。反向组合同样会在注册时拒绝；这是内置同数据库事务，不代表对 HTTP、MCP 或外部数据库提供分布式事务。

## 执行面

| 接口 | 用途 |
|---|---|
| `GET /v1/tools/discovery` | 返回主体可调用或可申请审批的已发布工具 |
| `POST /v1/tool-calls` | 提交受治理调用 |
| POST /v1/tool-calls/{call_id}/cancel | 取消尚未执行的调用；仅限原调用主体或管理旁路 |
| `GET /v1/tool-calls/{call_id}` | 查询脱敏调用详情与执行尝试 |
| `GET /v1/traces/{trace_id}` | 查询调用节点与父子边 |
| `GET /v1/tool-calls/{call_id}/audit-events` | 查询审计事件并验证哈希链 |
| `GET /v1/approvals` | 按状态和发起主体查询审批 |
| `POST /v1/approvals/{approval_id}/approve` | 批准并在复核策略后恢复执行 |
| `POST /v1/approvals/{approval_id}/reject` | 拒绝调用 |

`POST /v1/tool-calls` 可能返回：`200` 成功、`202` 待审批、`401` 未认证、`403` 身份范围或策略拒绝、`422` 请求或工具参数校验失败、`429` 资源限制、`502` 工具失败或结果未知。通过身份与工具版本检查后发生的工具 Schema 拒绝会返回带 `id` 的 `DENIED` 调用，`policy_reason_code=SCHEMA_VALIDATION_FAILED`；可按该 ID 查询无执行尝试的调用详情及 `CALL_SCHEMA_DENIED` 审计事件。API 请求体本身无效等更早阶段的 422 仍使用通用错误响应，不产生工具调用记录。响应中的状态和 `policy_reason_code` 比 HTTP 文本更适合自动化判断。

## 最小调用示例

```powershell
$tokenBody = @{ workspace_id = "<workspace-id>"; expires_in_seconds = 900 } | ConvertTo-Json
$token = Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/v1/admin/principals/<principal-id>/access-token `
  -Headers @{ "X-Praxis-Admin-Key" = "<admin-key>" } `
  -ContentType application/json -Body $tokenBody

$body = @{
  workspace_id = "<workspace-id>"
  principal_id = "<principal-id>"
  tool_id = "<tool-id>"
  arguments = @{ values = @(1, 2, 3) }
} | ConvertTo-Json -Depth 5

Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/tool-calls `
  -Headers @{ "Authorization" = "Bearer $($token.access_token)"; "Idempotency-Key" = "demo-sum-0001" } `
  -ContentType application/json -Body $body
```

错误响应统一包含 `code`、`message` 和可选 `details`，不会返回内部堆栈或适配器凭据。

## 动态补偿参数

`COMPENSATABLE` 工具版本的 `compensation_config` 支持静态参数和上游结果映射：

```json
{
  "tool_id": "<compensation-tool-id>",
  "tool_version": 1,
  "arguments": {"reason": "downstream_failed"},
  "result_mapping": {
    "reservation_id": "/reservation/id"
  }
}
```

`result_mapping` 的键是补偿工具的顶层参数名，值是指向上游成功调用 `result` 的 RFC 6901 JSON Pointer。静态参数与动态映射不得写入同一目标字段；指针无效、结果缺失或路径不存在时，恢复动作会以 `COMPENSATION_ARGUMENT_MAPPING_FAILED` 转入 `MANUAL_REVIEW`，不会提交参数不完整的补偿调用。
## 取消尚未执行的调用

调用主体可取消自己的 `RECEIVED` 或 `PENDING_APPROVAL` 调用：

```http
POST /v1/tool-calls/{call_id}/cancel?workspace_id={workspace_id}
Authorization: Bearer <requester-token>
Content-Type: application/json

{"reason":"request no longer needed"}
```

成功后调用进入 `CANCELLED`，加密暂存参数被清除，关联待审批记录关闭，并追加 `CALL_CANCELLED` 审计事件。已经进入 `EXECUTING` 或任一终态的调用返回 `409 CONFLICT`；同一幂等键再次提交时仍返回原 `CANCELLED` 调用，不会创建新副作用。
