# Agent 治理管理台

管理台提供工作空间、智能体、工具、策略、审批、调用链与审计操作，基于单一React前端和后端权威状态。

## 1. 定位与边界

Praxis 是 Agent 工具调用治理网关，不是通用 Agent 开发或托管平台。管理台负责控制面操作；Agent 仍运行在接入方自己的进程、服务或容器中，通过 `PraxisClient` / `PraxisToolkit` 进入调用面。

管理台范围：

- 注册、登录、修改密码和邮件找回密码；
- 创建和选择工作空间；
- 配置空间默认审批人和 Agent 指定审批人；
- 注册、启用、禁用和归档 Agent；
- 一次性签发短期 JWT；
- 配置角色、工具权限、策略和资源限额；
- 查看接入校验、审批、调用链、恢复动作和审计事实。


以下能力不属于当前范围，不增加页面、接口、表或占位菜单：

- Prompt 编辑器或 Prompt 版本平台；
- 模型市场、模型路由或模型 API Key 管理；
- 拖拽式工作流编排器或自研 Agent 规划器；
- 文档知识库、Embedding、向量检索或 RAG；
- 多模型聊天界面；
- Agent 代码上传、容器启停、扩缩容等托管运行环境。

固定模型和提示词仍可作为正式评测配置存在；LangGraph 仍作为接入与对照框架存在。这不构成面向用户的模型市场、Prompt 平台或工作流编排产品。

## 2. 领域模型

人类登录身份由全局 `UserAccount` 表达。账号加入工作空间时会创建一个绑定该账号的 `Principal(kind=USER)`，因此同一账号可以进入多个空间，同时继续复用现有工作空间角色与审计主体模型。密码修改、重置和账号禁用都会撤销已有用户会话。

不创建重复 Agent 表。`Principal(kind=AGENT)` 就是唯一 Agent 身份：

- `Principal.id` 同时是 Agent ID 和运行时 `principal_id`；
- `Principal.workspace_id` 是隔离边界；
- `WorkspaceMembership` 保存角色；
- `Principal.status` 使用 `ACTIVE` / `DISABLED` / `ARCHIVED`；归档是保留治理证据的不可恢复终态；
- `Principal.approver_mode` 使用 `INHERIT` / `OVERRIDE` / `EXTEND`，分别表示继承空间默认审批人、仅用指定审批人或合并两组审批人；
- 工具权限由版本化策略表达，不新增绕过策略引擎的白名单。

界面统一显示“Agent / Principal ID”，接入配置使用 `PRAXIS_PRINCIPAL_ID`，不生成含义相同的第二个 UUID。

在最新单一数据库基线上补充：

- `user_accounts` 与 `password_reset_tokens`：登录账号、密码摘要、会话版本和一次性重置凭据；
- `workspace_approvers` 与 `agent_approvers`：空间默认和 Agent 指定审批关系；
- `principals.slug`：工作空间内唯一的可读标识；
- `principals.description`：可选说明；
- `resource_limit_profiles`：工作空间或主体级限额覆盖，包含每分钟调用数、trace 预算、最大深度和最大重复签名次数；
- 必要索引和唯一约束。

限额优先级固定为：

```text
主体专属配置 > 工作空间配置 > 环境变量系统默认值
```

短期 JWT 明文不入库。注册或重新签发时只返回一次；数据库和审计只保存签发事实、不可逆 `jti` 摘要、签发时间和过期时间。最近活跃时间从调用事实聚合，接入校验实时计算，不保存第二份权威状态。

## 3. 控制面 API

工作空间：

- `GET /v1/admin/workspaces`；
- `GET /v1/admin/workspaces/{workspace_id}`；
- `POST /v1/admin/workspaces`；
- `PATCH /v1/admin/workspaces/{workspace_id}`。
- `PUT /v1/admin/workspaces/{workspace_id}/approvers`。

Agent：

- `POST /v1/admin/agents/register`：在指定工作空间内原子创建 Agent、角色、可选限额并签发 JWT；
- `GET /v1/admin/agents`：按工作空间、状态和关键字分页查询；
- `GET /v1/admin/agents/{agent_id}`；
- `PATCH /v1/admin/agents/{agent_id}`：修改名称、描述和状态；
- `POST /v1/admin/agents/{agent_id}/archive`：不可恢复地归档 Agent，关闭其待审批调用并保留历史证据；
- `PUT /v1/admin/agents/{agent_id}/roles`；
- `PUT /v1/admin/agents/{agent_id}/approvers`；
- `POST /v1/admin/principals/{agent_id}/access-token`；
- `GET /v1/admin/agents/{agent_id}/validation`；
- `GET/PUT /v1/admin/agents/{agent_id}/limits`。
- `GET/PUT /v1/admin/workspaces/{workspace_id}/limits`。

注册响应由 `agent` 和只显示一次的 `credential` 组成：

```json
{
  "agent": {
    "id": "<principal-uuid>",
    "workspace_id": "<workspace-uuid>",
    "slug": "report-agent",
    "name": "报告 Agent",
    "description": "生成受治理报告",
    "status": "ACTIVE",
    "roles": ["agent_operator"]
  },
  "credential": {
    "access_token": "<display-once>",
    "token_type": "bearer",
    "expires_at": "<utc-time>"
  }
}
```

Agent、角色或限额任一步失败时，注册事务整体回滚。工作空间创建保持独立显式操作，避免注册请求隐式制造隔离边界。

权限、审批和追溯：

- 权限编辑器继续使用 `subjects.principal_ids`、角色、`resources.tool_ids` 和风险等级，创建不可变策略版本；
- 增加 Agent 有效权限预览，返回工具、最终效果、原因码和命中策略版本；
- 审批列表增加发起主体、状态和时间筛选，并提供工作空间全部审批视图；
- 增加管理调用列表，按工作空间、主体、状态、trace 和时间分页查询；
- 调用列表按 `trace_id` 聚合，复用现有 Trace API 绘制因果图；
- Agent 审计页复用管理审计接口并固定主体筛选。

“完整因果链”只表示 Praxis 受理的工具调用、审批、执行和恢复事实，不记录模型隐藏思维链。

## 4. 接入校验

`GET /v1/admin/agents/{agent_id}/validation` 不调用模型、不执行真实工具，返回 `READY`、`WARNING` 或 `BLOCKED` 以及逐项原因。当前实现覆盖：

- 工作空间和 Agent 是否激活；
- 是否至少有一个角色；
- 是否能发现可用或可申请审批的工具；
- 限额配置是否可解析；
- JWT 签发配置是否可用；
- 最近调用、拒绝和失败事实摘要。

## 5. 管理台信息架构

当前实现的首次进入页面使用账号注册或登录；管理密钥保留给受信运维和自动化测试，不出现在日常治理台登录流程。登录后不再在所有页面顶部显示 workspace、principal、JWT、admin key 四个原始输入框。

一级导航固定为：

```text
Agent | 审批 | 工具 | 策略 | 审计 | 系统状态
```

Agent 列表展示名称、slug、工作空间、状态、角色、有效工具数量、待审批数量、最近调用和校验状态，支持筛选、详情和注册。

注册表单集中录入身份、初始角色、可选限额和 JWT 有效期。成功后的一次性凭据弹窗提供：复制 Agent / Principal ID、Workspace ID、JWT 和完整环境变量模板，以及“我已保存并关闭”。

关闭弹窗立即清除前端内存中的 JWT。详情页只显示签发和过期时间，原令牌不能找回，只能重新签发。

固定提示：

> 访问令牌只在本次签发后显示。关闭后无法再次查看原令牌；如遗失，请重新签发。请将其注入 Agent 运行环境，不要写入源码、日志或模型上下文。

Agent 详情标签固定为：

```text
概览 | 接入校验 | 工具权限 | 策略 | 限额 | 审批 | 调用链 | 审计
```

调用链先列任务，再按 `trace_id` 打开因果图。节点展示工具、版本、状态、持续时间、策略、审批和恢复标记；详情抽屉展示脱敏参数、执行尝试和审计事件。

## 6. 安全语义

- Agent 运行时只持有短期 JWT，不持有管理密钥；
- 管理台不把 JWT、管理密钥或模型密钥发送给模型；
- 禁用 Agent 后，现有未过期 JWT 的下一次请求也必须失败；当前认证依赖已每次读取主体状态；
- 归档 Agent 后不可重新启用、签发凭据或修改角色与限额；默认列表隐藏归档项，但可通过状态筛选查阅其调用、审批和审计历史；
- 角色、策略和限额从权威数据库读取，修改对下一次请求生效；
- 注册、签发、状态、角色、权限和限额变更全部追加审计事件；
- 所有接口强制工作空间过滤；
- JWT、管理密钥和适配器凭据不得进入审计载荷。

## 7. 实现验证

工作空间和智能体身份、一次性JWT、启停与角色、资源限额、接入校验、审批和追溯流程均已实现。当前研究实验及适用边界见[论文实验与复核](paper-experiments.md)。
