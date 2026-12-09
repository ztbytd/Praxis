# Praxis

Praxis 是位于大语言模型智能体与外部工具之间的治理网关，用于统一完成工具注册、权限校验、风险控制、人工审批、受控执行、调用追溯和失败处置。

系统提供工作空间与智能体身份、工具不可变版本、JSON Schema校验、权限和风险策略、独立审批、幂等、资源限额、受控适配器、因果调用链、审计及恢复。React管理台用于配置工具、策略和审批人，并查看调用与审计事实。

论文主实验及离线复核方法见[论文实验与复核](docs/paper-experiments.md)。2026年10月4日冻结批次包含720例模型任务、2,048条机制观测、200组正式时延配对及720次并发请求。完整Praxis完成116/120、预定义违规0/120；中断审批框架组结果相同。结论限于该模型和受控任务条件。

## 项目结构

```text
apps/api/                   FastAPI 控制面与治理网关入口
apps/worker/                异步任务 Worker
apps/web/                   React 治理台
apps/demo_agent/            多步骤演示智能体
apps/evaluation/            隔离评测服务与模型判定
packages/praxis_core/       与框架无关的核心模块
migrations/                 Alembic 数据库迁移
tests/                      后端自动化测试
docs/                       架构、使用说明与实验协议
deploy/                     部署配置
```

## 本地开发

要求 Python 3.11+、Node.js 20.19+、PostgreSQL 和 Redis。

### 后端

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
.\.venv\Scripts\python -c "import secrets; print(secrets.token_urlsafe(48))"
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\uvicorn praxis_api.main:app --reload
```

API 默认地址为 `http://localhost:8000`，OpenAPI 文档位于 `/docs`。

将 Fernet 密钥以 `{"local-v1":"<fernet-key>"}` 写入 `.env` 的 `PRAXIS_PAYLOAD_ENCRYPTION_KEYS`，并将 `PRAXIS_PAYLOAD_ENCRYPTION_KEY_ID` 设为 `local-v1`。将随机字符串填入 `PRAXIS_AUTH_JWT_SECRET`，并为 `PRAXIS_ADMIN_API_KEY` 设置另一个高熵管理密钥。治理台使用注册账号和短期用户会话；管理密钥只保留为初始化、紧急运维与账号禁用通道。管理接口会按空间成员角色限制读写。审批加密密钥环没有默认值：需要审批的调用在密钥缺失时会安全拒绝。轮换时先发布同时包含新旧密钥的密钥环，再切换活动 ID，确认没有载荷引用旧 ID 后移除旧密钥。

找回密码通过 SMTP 发送一次性链接。部署时至少配置 `PRAXIS_SMTP_HOST`、`PRAXIS_SMTP_FROM_EMAIL` 和正确的 `PRAXIS_WEB_BASE_URL`；邮件服务未配置或发送失败时，接口会明确返回错误。

签名审计导出使用独立 Ed25519 私钥。将 base64 编码的 32 字节私钥写入 `PRAXIS_AUDIT_SIGNING_PRIVATE_KEY`，并用 `PRAXIS_AUDIT_SIGNING_KEY_ID` 标识轮换版本；私钥不得提交到仓库。未配置私钥时只有签名导出接口返回 `503`，其他 API 不受影响。生成、定期导出、离线验证与轮换步骤见 [签名审计导出](docs/audit-exports.md)。

### 核心接口

- `POST /v1/auth/register`、`POST /v1/auth/login`：注册账号并签发用户会话；
- `POST /v1/auth/forgot-password`、`POST /v1/auth/reset-password`：发送并消费一次性密码重置链接；
- `GET /v1/auth/me`、`POST /v1/auth/change-password`：读取当前账号和修改密码；
- `GET /v1/accounts`：为默认审批人和智能体审批人提供账号目录；
- `POST /v1/admin/workspaces`：创建工作空间；
- `PUT /v1/admin/workspaces/{workspace_id}/approvers`：替换空间默认审批人；
- `POST /v1/admin/agents/register`：原子注册 Agent、角色、可选限额并返回一次性短期 JWT；
- `GET/PATCH /v1/admin/agents/{agent_id}`：查询、启用或禁用 Agent；
- `POST /v1/admin/agents/{agent_id}/archive`：将 Agent 归档为不可恢复终态，并保留调用、审批与审计历史；
- `PUT /v1/admin/agents/{agent_id}/roles`：替换 Agent 角色；
- `PUT /v1/admin/agents/{agent_id}/approvers`：设置 Agent 审批人继承、覆盖或追加模式；
- `GET /v1/admin/agents/{agent_id}/validation`：执行不调用模型和工具的接入校验；
- `GET /v1/admin/agents/{agent_id}/permissions`：预览有效工具权限；
- `GET/PUT /v1/admin/agents/{agent_id}/limits`：查看或覆盖 Agent 限额；
- `GET/PUT /v1/admin/workspaces/{workspace_id}/limits`：查看或覆盖工作空间默认限额；
- `POST /v1/admin/workspaces/{workspace_id}/principals`：创建显式 slug 的人工审批人等主体；
- `POST /v1/admin/principals/{principal_id}/access-token`：为活动主体签发短期访问令牌；
- `POST /v1/admin/tools`：注册工具；
- `POST /v1/admin/tools/{tool_id}/versions`：创建并校验工具版本；
- `POST /v1/admin/tools/{tool_id}/versions/{version}/publish`：发布不可变版本；
- `POST /v1/admin/policies`：创建首版条件策略；
- `POST /v1/admin/policy-decisions/evaluate`：查看可解释决策；
- `GET /v1/tools/discovery`：获取当前主体可使用或可申请审批的工具。

### 核心接口

- `POST /v1/tool-calls`：提交受治理调用，必须携带 `Idempotency-Key`；
- `GET /v1/tool-calls/{call_id}`：查询调用、脱敏参数和执行尝试；
- `GET /v1/traces/{trace_id}`：查询同一任务的调用节点与父子边；
- `GET /v1/tool-calls/{call_id}/audit-events`：查询审计事件并校验哈希链。
- `GET /v1/admin/tool-calls/{call_id}`、`GET /v1/admin/traces/{trace_id}`、`GET /v1/admin/tool-calls/{call_id}/audit-events`：供工作空间管理员在用户会话下查看相同的脱敏追溯事实；Agent 运行时仍使用上面的运行时接口。

HTTP 执行器默认禁止非 HTTP(S) URL、URL 内嵌凭据、危险请求头、非公网目标地址、自动重定向和超限响应。工具敏感参数只以脱敏值落库，原始参数仅在当前执行内存中使用。

### 核心接口

- `GET /v1/approvals`：按工作空间和状态查询审批；
- `GET /v1/approvals/{approval_id}`：查询单个审批事实；
- `POST /v1/approvals/{approval_id}/approve`：复核当前策略后批准并恢复执行；
- `POST /v1/approvals/{approval_id}/reject`：拒绝调用并进入稳定终态。

审批身份直接来自当前登录账号，浏览器不能指定或冒充审批人。空间默认审批人可以被 Agent 继承；Agent 也可覆盖或追加指定审批人。审批人必须具备 `approval_reviewer` 基础角色并位于该次调用的有效审批人集合中，且不能审批自己发起的调用。拒绝必须填写意见。待审批原始参数使用 Fernet 加密暂存，并在批准执行、拒绝或过期后清除。Worker 会周期性将超时待办标记为 `EXPIRED`，对应调用标记为 `DENIED`。

### 恢复与资源保护

- `GET /v1/admin/recovery-actions`：按工作空间、触发调用和状态查询恢复动作；
- `GET /v1/admin/recovery-actions/{action_id}`：查询补偿调用关联、结果和错误。

`COMPENSATABLE` 工具版本必须配置补偿工具、可选版本和补偿参数。下游失败时，系统仅沿失败调用的祖先链逆序规划补偿，Worker 使用独立幂等键提交补偿调用；原失败调用的终态不会被恢复动作覆盖。结果未知、不可逆失败和补偿失败会进入人工处置。补偿参数既可包含版本中声明的静态对象，也可通过 `result_mapping` 使用 RFC 6901 JSON Pointer 从上游成功结果中受控提取；指针无法解析时系统不会执行不完整补偿，而是转入人工处置。

`DATABASE` 适配器只允许 `praxis.atomic_batch`，其 `set`、`delete`、`assert` 操作与幂等执行记录位于独立的同一数据库事务中；任一步失败会回滚全部业务写入，只有该适配器可声明 `TRANSACTIONAL`。HTTP、MCP 与函数适配器不能伪装为事务型工具。

安全重试仅适用于结果确定、适配器声明可重试、风险等级为 R0 且恢复类型为 `NONE` 的调用；其他调用不会自动重放。资源限额由 PostgreSQL 行锁、唯一计数器和每调用预留记录原子执行，覆盖工作空间、主体、工具分钟额度，以及单链调用预算、最大深度、重复签名和祖先循环检测；协调数据库不可用时安全拒绝，不依赖 Redis 放宽限制。

### 治理台与多适配器

- 提供开发者侧 PraxisClient，封装工具发现、调用提交、终态等待、取消、trace 与审计读取；治理拒绝和等待审批作为结构化状态返回，传输/API 错误使用独立异常；
- 提供 PraxisToolkit，按主体 Discovery 结果动态生成 LangGraph StructuredTool，自动维护顺序调用的 trace_id 与 parent_call_id；分支图通过客户端显式传递因果关系；
- Agent 运行时只持有 workspace/principal 绑定的短期 JWT，不持有管理密钥；完整接入、审批中断和 trace 语义见 [Agent 与 LangGraph 接入](docs/agent-integration.md)；
- 内置函数适配器只允许注册 `praxis.echo`、`praxis.sum` 和 `praxis.format_message`，不接受任意 Python 导入路径；
- MCP 适配器使用 Streamable HTTP 客户端，注册时只接受无内嵌凭据的 HTTP(S) 服务地址，并复用公网目标校验、禁用代理与自动重定向；
- 管理读取接口增加 `GET /v1/admin/principals`、`GET /v1/admin/tools/{tool_id}/versions`、`GET /v1/admin/policies`、`GET /v1/admin/audit-events` 和 `GET /v1/admin/audit-events/export`；
- 治理台提供账号注册、登录、找回密码、空间默认审批人、Agent 指定审批人、工具及版本、策略、审批、Schema 基础表单调用、调用详情、链路图和审计检索；用户会话只保存在当前浏览器标签页；
- 演示智能体按顺序提交两个受治理调用，在第二步上报首步的 `trace_id` 与 `parent_call_id`，并可通过 RFC 6901 JSON Pointer 将首步结果映射到第二步参数。

演示智能体示例：

```powershell
.\.venv\Scripts\praxis-demo-agent `
  --workspace-id <workspace-id> --principal-id <principal-id> --access-token <token> `
  --first-tool-id <tool-id> --first-arguments '{"message":"hello"}' `
  --second-tool-id <tool-id> --second-arguments '{"values":[1,2,3]}' `
  --second-result-mapping '{"message":"/message"}'
```

### 论文实验

隔离研究服务、正式配置、原始数据目录和在线运行步骤见[论文实验与复核](docs/paper-experiments.md)。代码仓库保存协议、评测程序和独立核验器；密钥、论文中的个人材料与原始数据保存在本地。

### Worker

```powershell
.\.venv\Scripts\praxis-worker
```

### 前端

```powershell
Set-Location apps/web
npm install
npm run dev
```

治理台默认地址为 `http://localhost:5173`。用户注册或登录后，只能看到自己所属的工作空间；创建空间时必须选择至少一个默认审批人，创建 Agent 时可继承、覆盖或追加审批人。登录会话只保存在当前浏览器标签页。

## 质量检查

```powershell
.\.venv\Scripts\ruff check .
.\.venv\Scripts\mypy
.\.venv\Scripts\pytest
Set-Location apps/web
npm run lint
npm run test
npm run build
```

## Docker Compose

仓库只保留最新单一数据库迁移基线，不兼容开发期旧卷。安装 Docker 后复制 `.env.example` 为 `.env` 并配置密钥；若本地卷来自旧迁移链，应由用户确认后手工删除旧卷，再构建：

```powershell
docker compose up --build
```

默认入口为 API http://localhost:18000、Web http://localhost:18080。启动、健康检查及备份恢复步骤见[部署与运维基线](docs/deployment.md)，当前研究结果见[论文实验与复核](docs/paper-experiments.md)。

## 文档

- [系统架构](docs/architecture.md)
- [架构决策记录](docs/adr/0001-modular-monolith.md)
- [API 使用基线](docs/api.md)
- [Agent 治理管理台](docs/agent-management-console.md)
- [部署与运维](docs/deployment.md)
- [演示流程](docs/demo-runbook.md)
- [已知限制](docs/known-limitations.md)
- [论文实验与复核](docs/paper-experiments.md)
