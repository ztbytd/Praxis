# Praxis 系统架构基线

> 本文描述当前治理架构；研究实验与适用边界见[论文实验与复核](paper-experiments.md)。
> 目标：为智能体提供统一的工具注册、权限治理、执行控制、审批、追溯和失败处置能力。

## 1. 范围与假设

### 1.1 MVP 范围

Praxis 位于智能体和外部工具之间，所有受治理的工具调用都通过治理网关进入系统。MVP 覆盖：

- 工作空间级的数据隔离与身份认证；
- 工具注册、版本管理、JSON Schema 参数定义和风险分级；
- 调用前参数校验、权限策略匹配、配额检查和危险调用拦截；
- 高风险调用的人工审批、超时和拒绝；
- HTTP、内置函数和 MCP 三类工具适配器；
- 调用、审批、执行结果和审计事件的全过程留痕；
- 父子调用关系、任务链路和来源信息追溯；
- 幂等、限流、重复调用与简单循环检测；
- 事务回滚、补偿调用和不可逆操作人工处置三类失败策略；
- Agent 注册、一次性短期凭据、权限/限额/审批/调用链/审计一体化 React 治理管理台；
- 轻量演示智能体与 Python/LangGraph 接入工具包。

### 1.2 暂不纳入 MVP

- Prompt 编辑器或 Prompt 版本平台；
- 模型市场、模型路由或模型 API Key 管理；
- 拖拽式工作流编排器或自研智能体规划器；
- 文档知识库、Embedding、向量检索或 RAG；
- 多模型聊天界面；
- Agent 代码上传、容器启停和扩缩容等托管运行环境；
- 跨地域多活、超大规模多租户计费和复杂 ABAC 表达式语言；
- 对任意第三方工具承诺真正的“撤销”。外部操作只有在工具提供逆操作时才能补偿；
- 将模型思维链作为审计材料。系统只记录调用依据、结构化决策和执行事实。

## 2. 架构原则

1. **模块化单体优先。** 后端先以一个 FastAPI 应用加独立 Worker 交付，各模块保持清晰边界；出现真实扩展需求后再拆服务。
2. **默认拒绝。** 未注册工具、未绑定权限、参数不合法或风险无法判断时不执行。
3. **控制面与执行面分离。** 工具配置、策略和审批属于控制面；高频调用校验和工具执行属于执行面。
4. **审计先于执行。** 每个阶段先持久化状态或审计事实，再推进下一阶段；审计事件只追加、不原地覆盖。
5. **副作用调用必须幂等。** 没有幂等键或无法判断执行结果时，不自动重试高风险操作。
6. **策略可解释。** 每次允许、拒绝或转审批都要保存命中的规则、规则版本和原因码。
7. **同步主链路，异步做善后。** 校验和首轮执行保持同步；通知、超时、补偿、统计由 Worker 处理。

## 3. 系统上下文

```mermaid
flowchart LR
    Agent[演示智能体 / 第三方智能体] -->|Tool Call API| Gateway[Praxis 治理网关]
    Operator[管理员 / 审批人] -->|治理与审批| Console[React 治理台]
    Console --> API[FastAPI 控制面 API]
    API --> Gateway
    Gateway --> Policy[校验与策略引擎]
    Gateway --> Executor[受控执行器]
    Executor --> HTTP[HTTP API]
    Executor --> Func[内置函数]
    Executor --> MCP[MCP Server]
    Executor --> TDB[事务数据库工具]
    Gateway --> PG[(PostgreSQL)]
    API --> PG
    Gateway --> Redis[(Redis)]
    Worker[异步 Worker] --> PG
    Worker --> Redis
    Worker --> Executor
```

系统是工具执行的策略执行点，不负责替代智能体本身的规划与推理。智能体只能看到被授权工具的描述，并通过 Praxis 获得执行结果。

## 4. 逻辑模块

| 模块 | 核心职责 | 主要输入/输出 |
|---|---|---|
| 身份与工作空间 | 账号注册/登录/密码重置、Agent 凭据、成员角色、租户隔离 | 用户会话、Agent JWT、workspace_id、principal_id |
| 工具注册中心 | 工具元数据、版本、参数 Schema、凭据引用、风险标签 | ToolDefinition、ToolVersion |
| 策略引擎 | 主体、工具、动作、环境和风险的匹配与决策 | ALLOW / DENY / REQUIRE_APPROVAL |
| 治理网关 | 调用入口、幂等、状态编排、结果封装 | ToolCallRequest / ToolCallResponse |
| 审批中心 | 审批创建、领取、同意、拒绝、过期 | ApprovalDecision |
| 受控执行器 | 超时、适配器路由、结果归一化、凭据注入 | ExecutionResult |
| 追踪与审计 | 任务、调用、父子关系、状态事件、查询 | trace_id、call_id、AuditEvent |
| 失败处置 | 回滚、补偿任务、重试约束、人工处置 | RecoveryAction |
| 资源保护 | 配额、速率限制、预算、重复与循环检测 | LimitDecision |
| Agent 治理管理台 | 工作空间与 Agent 注册、一次性凭据、权限、限额、审批、调用链和审计 | 管理 API |

模块间通过应用服务接口交互，禁止路由层直接写其他模块的数据表。

## 5. 核心调用链路

```mermaid
sequenceDiagram
    participant A as Agent
    participant G as Gateway
    participant P as Policy Engine
    participant D as PostgreSQL
    participant R as Redis
    participant H as Human Approver
    participant E as Executor

    A->>G: POST /v1/tool-calls
    G->>G: 认证、工作空间隔离、工具版本与主体检查
    G->>D: 创建 call(RECEIVED) 与审计事件
    G->>G: Schema 校验
    alt 参数不符合 Schema
        G->>D: DENIED 与 CALL_SCHEMA_DENIED 审计事件
        G-->>A: 422 + call_id + reason_code
    else 参数有效
    G->>D: 原子限额预留、预算、循环检查
    G->>P: 主体 + 工具 + 参数 + 上下文
    P-->>G: ALLOW / DENY / REQUIRE_APPROVAL
    alt DENY
        G->>D: 记录 DENIED 与决策依据
        G-->>A: 拒绝 + reason_code
    else REQUIRE_APPROVAL
        G->>D: 创建审批，状态 PENDING_APPROVAL
        G-->>A: 202 + approval_id
        H->>G: 同意或拒绝
    else ALLOW/APPROVED
        G->>D: 状态 EXECUTING
        G->>E: 受控调用 + timeout + idempotency_key
        E-->>G: 标准化结果
        G->>D: 结果、状态与审计事件
        G-->>A: 调用结果
    end
    end
```

### 5.1 决策顺序

当前顺序为：身份认证 → 工作空间隔离 → 工具与版本、主体检查 → 幂等键检查与接收审计 → 参数 Schema 校验 → 配额/循环检查 → 权限策略 → 风险策略 → 人工审批 → 工具执行。Schema 拒绝也有调用 ID、无执行尝试和可查询审计链。

前置环节失败后立即短路。通过身份、工具版本与主体检查的调用会形成可查询的终态和 `reason_code`；API 请求体或认证本身无效时仍使用通用错误响应，不产生工具调用 ID。

### 5.2 调用状态机

```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> VALIDATING
    RECEIVED --> CANCELLED
    VALIDATING --> DENIED
    VALIDATING --> PENDING_APPROVAL
    VALIDATING --> EXECUTING
    PENDING_APPROVAL --> DENIED
    PENDING_APPROVAL --> CANCELLED
    PENDING_APPROVAL --> EXECUTING
    EXECUTING --> SUCCEEDED
    EXECUTING --> FAILED
    EXECUTING --> UNKNOWN
```

终态不能被覆盖。后续补偿通过新事件和恢复记录表达，不将原始失败改写成成功。

## 6. 风险与策略模型

### 6.1 工具风险等级

| 等级 | 含义 | 默认动作 | 示例 |
|---|---|---|---|
| R0 | 纯读取、无敏感数据 | 符合权限即可执行 | 查询公开天气 |
| R1 | 低影响、可逆副作用 | 策略允许且有幂等键时执行 | 创建草稿、写测试数据 |
| R2 | 高影响或涉及敏感数据 | 强制审批 | 发外部消息、修改生产配置 |
| R3 | 不可逆或禁止自动化 | 默认拒绝，仅人工流程 | 永久删除、真实资金转移 |

风险等级是工具版本的属性；策略可根据参数、环境、数据敏感度和调用主体将风险上调，但不能无依据地下调。

### 6.2 MVP 策略结构

策略采用结构化条件而不是在第一版引入通用脚本语言：

```json
{
  "effect": "REQUIRE_APPROVAL",
  "subjects": {"roles": ["agent_operator"]},
  "resources": {"tool_ids": ["tool_x"], "risk_levels": ["R2"]},
  "conditions": {"environment": ["production"]},
  "priority": 100
}
```

同优先级冲突时 `DENY > REQUIRE_APPROVAL > ALLOW`；决策记录保存策略 ID、不可变版本和命中条件。

## 7. 数据架构

### 7.1 PostgreSQL 核心实体

| 实体 | 关键字段 | 说明 |
|---|---|---|
| workspaces | id, name, status | 租户边界 |
| user_accounts / password_reset_tokens | username, email, password_hash, session_version | 人类登录身份与一次性重置凭据 |
| principals / memberships | user_or_service, role, workspace_id | 人和智能体服务账号 |
| workspace_approvers / agent_approvers | workspace_id, agent_id, principal_id | 空间默认审批人与 Agent 指定审批人 |
| tools | id, workspace_id, name, status | 工具稳定身份 |
| tool_versions | tool_id, version, schema, adapter, risk_level | 发布后不可变 |
| policies / policy_versions | effect, priority, conditions | 可审计的策略版本 |
| tool_calls | call_id, trace_id, parent_call_id, status, arguments_hash | 调用主记录 |
| approvals | call_id, status, approver, expires_at, comment | 审批事实 |
| execution_attempts | call_id, attempt, request_meta, result_meta, timings | 执行尝试 |
| trace_edges | trace_id, from_call_id, to_call_id, relation | 调用因果边 |
| recovery_actions | trigger_call_id, type, status, compensation_call_id | 回滚、补偿与人工处置 |
| audit_events | event_id, aggregate_id, event_type, payload, occurred_at | 只追加审计流 |
| transactional_records / transactional_executions | tool_id, key, idempotency_key | 事务型业务状态与同事务幂等事实 |
| resource_counters / resource_reservations | scope, window, count, call_id | 多实例原子限额预留 |

所有业务表都显式包含或可可靠关联到 `workspace_id`。敏感参数和结果采用字段级脱敏；完整载荷只在确有需要时加密保存，并设置保留期限。

### 7.2 PostgreSQL 与 Redis 分工

PostgreSQL 是身份、策略、幂等、审计、限额和恢复的权威事实源。多实例限额通过唯一计数器、确定性加锁顺序、`SELECT FOR UPDATE` 与每调用预留记录在同一事务内提交；任何阈值超限会回滚整组计数，数据库故障时返回 `RESOURCE_COORDINATION_UNAVAILABLE` 并安全拒绝。Redis 仅用于健康依赖与 Worker 协调，不参与允许/拒绝的权威判定，因此 Redis 丢失不会放宽权限或额度。

### Agent 运行时接入

治理台属于管理面；Agent 通过 PraxisClient 进入调用面。客户端使用绑定 workspace/principal 的短期 JWT 完成工具发现、调用、取消、终态等待、trace 和审计读取。PraxisToolkit 将 Discovery 返回的 JSON Schema 动态转换为 LangGraph StructuredTool，ToolNode 的实际执行目标始终是 Praxis，而不是外部工具本身。等待审批、拒绝、限流、未知结果和人工复核均以结构化调用状态进入 Agent 图状态。

顺序图每次运行使用独立 Toolkit，自动形成线性父子链；并行或分支图显式携带 trace_id 与 parent_call_id，避免共享可变上下文产生错误因果边。SDK 不接受管理密钥，主体创建、工具注册和策略配置仍留在管理面。

Agent 管理控制台不负责运行 Agent。`Principal(kind=AGENT)` 是唯一 Agent 身份，主体 UUID 同时作为 Agent ID；控制台围绕该身份提供注册、短期 JWT 一次性签发、启停、不可恢复归档、角色、策略、限额、审批、调用链和审计视图。归档只终止身份与关闭待审批请求，不物理删除历史事实。详细数据与接口契约见 [Agent 治理管理台开发方案](agent-management-console.md)。

## 8. 对外接口基线

### 8.1 执行面

- `POST /v1/tool-calls`：提交调用；支持同步结果或返回待审批状态；
- `GET /v1/tool-calls/{call_id}`：查询状态与脱敏结果；
- `POST /v1/tool-calls/{call_id}/cancel`：仅允许原调用主体或管理旁路取消尚未开始执行的 `RECEIVED` / `PENDING_APPROVAL` 调用；待审批记录同步关闭，执行中与终态调用拒绝取消；
- `GET /v1/traces/{trace_id}`：查询调用链；
- `GET /v1/tools/discovery`：返回当前主体可见的工具描述。

调用请求必须携带 `Idempotency-Key`、`trace_id`；子调用另带 `parent_call_id`。服务端生成的 ID 作为最终权威值。

### 8.2 控制面

- `/v1/auth/*`：账号注册、登录、当前身份、修改与找回密码；
- `/v1/accounts`：选择空间默认审批人与 Agent 指定审批人的账号目录；
- `/v1/admin/tools`、`/versions`：工具注册、版本发布和停用；
- `/v1/admin/policies`：策略创建、验证、发布和回滚版本；
- `/v1/approvals`：待办查询、同意、拒绝；
- `/v1/admin/audit-events`：按主体、工具、状态和时间检索；
- `/v1/admin/recovery-actions`：查看和触发允许的恢复动作。

接口以 OpenAPI 作为契约，统一错误格式：`code`、`message`、`reason_code`、`call_id`、`details`。

## 9. 工具适配器与失败处置

执行器按已发布版本的适配器类型统一路由，并将成功、业务失败、超时、传输失败和结果未知归一化为稳定结果。HTTP 适配器统一控制超时、响应大小和目标地址，禁用自动重定向与环境代理。内置函数适配器只允许固定注册表中的 `praxis.echo`、`praxis.sum`、`praxis.format_message`，不加载注册配置给出的任意模块。MCP 适配器采用官方 Python SDK 的 Streamable HTTP 客户端，完成会话初始化后调用工具；服务地址复用 HTTP 适配器的 HTTP(S)、无内嵌凭据和公网目标校验。当前版本仅允许 `server`、`tool`、`timeout_seconds` 与 `allow_private_network` 配置，拒绝 headers/token/oauth 等凭据或未知字段，并禁用环境代理与自动重定向。

失败处置按工具版本声明：

1. **TRANSACTIONAL**：仅适用于 `DATABASE` 适配器的 `praxis.atomic_batch`。业务写入、断言和幂等结果位于与治理会话分离的同一数据库事务；任一步失败全部回滚并记录 `TRANSACTION_ROLLED_BACK`，提交或回滚结果无法确认时进入人工处置；
2. **COMPENSATABLE**：成功步骤记录结果，按工具版本声明的静态参数和 RFC 6901 JSON Pointer 受控生成补偿参数，后续按逆序调用补偿工具；映射失败则转人工处置；
3. **IRREVERSIBLE**：执行前强制审批，失败或结果未知时进入人工处置；
4. **NONE**：无副作用读取，无需恢复。

自动重试仅适用于明确幂等的调用。网络超时且无法确认远端结果时标记为 `UNKNOWN`/人工核查，不盲目重放。

## 10. 安全设计

- 人类操作者通过账号密码登录，密码使用带随机盐的 scrypt 派生后保存；用户会话包含账号与会话版本，禁用账号、修改或重置密码会递增版本并立即撤销旧会话；
- 管理读取按空间成员身份隔离，变更操作要求 `workspace_admin`；`workspace_auditor` 可读取治理事实，`approval_reviewer` 只读取审批所需的 Agent 上下文；
- `X-Praxis-Admin-Key` 仅保留为初始化、紧急运维和全局账号禁用旁路，并继续使用常量时间比较；
- Agent 短期 JWT 只在签发响应中显示一次，服务端不保存可重放明文；遗失时重新签发；
- 工具凭据通过环境变量或密钥服务引用，在执行瞬间注入；
- 查询始终带工作空间过滤，关键表可进一步启用 PostgreSQL RLS；
- HTTP 适配器实施目标域白名单，阻止环回、链路本地和内网元数据地址，防止 SSRF；
- 参数、响应、日志和错误按字段规则脱敏，禁止记录令牌和 Authorization 头；
- 审批人身份只能来自当前登录会话，不能由浏览器指定；有效审批人由空间默认集合和 Agent 的 `INHERIT` / `OVERRIDE` / `EXTEND` 模式计算，请求发起人不能审批自己的调用；
- 工具 Schema、风险级别、策略和适配器配置的变更全部审计；
- 审计事件使用单调序号和前一事件哈希提供篡改线索，定期导出只读归档。

## 11. 部署架构

首版采用 Docker Compose：

- `web`：React 静态资源；
- `api`：FastAPI 控制面与治理网关；
- `worker`：审批超时、通知、补偿与统计任务；
- `postgres`：主数据与审计事实；
- `redis`：健康依赖与 Worker 协调；权威限额判定在 PostgreSQL；
- `demo-agent`：测试客户端与演示场景。

生产化演进时，可先横向扩展无状态 API/Worker，再依据压测结果拆分执行器或审计写入；不预先按微服务增加部署复杂度。

## 12. 建议代码结构

```text
Praxis/
├─ apps/
│  ├─ api/                 # FastAPI 入口、路由和依赖注入
│  ├─ worker/              # 异步任务入口
│  ├─ web/                 # React 治理台
│  └─ demo-agent/          # 演示客户端
├─ packages/
│  └─ praxis_core/
│     ├─ identity/
│     ├─ registry/
│     ├─ policy/
│     ├─ gateway/
│     ├─ approvals/
│     ├─ execution/
│     │  └─ adapters/
│     ├─ tracing/
│     ├─ recovery/
│     └─ audit/
├─ migrations/
├─ tests/
│  ├─ unit/
│  ├─ integration/
│  ├─ contract/
│  ├─ security/
│  └─ evaluation/
├─ deploy/
├─ docs/
└─ pyproject.toml
```

领域模块不依赖 FastAPI 路由对象；适配器不直接访问策略和审批表；审计通过统一端口写入，便于测试与替换。

## 13. 质量目标与验收基线

| 目标 | MVP 基线 |
|---|---|
| 危险调用拦截率 | 预置危险样本中达到 100% |
| 越权调用阻断率 | 权限测试集中达到 100% |
| 执行可追溯率 | 已受理调用的必要事件完整率达到 100% |
| 补偿/回滚成功率 | 对声明为可恢复且故障注入覆盖的样本达到 95% 以上 |
| 治理延迟 | 不含审批等待和外部工具时间，p95 增量不高于 100 ms（本地基准环境） |
| 租户隔离 | 自动化越权测试零数据泄露 |
| 任务完成率 | 完整 Praxis 相比无治理基线不出现不可解释的大幅下降 |

这些数值是项目验收目标，不是未经测试的性能承诺；最终论文需同时记录硬件、数据集、样本量、模型和测试配置。

## 14. 关键架构决策

| 决策 | 选择 | 原因 |
|---|---|---|
| 服务形态 | 模块化单体 + Worker | 适合个人毕业设计，降低分布式复杂度且保留拆分边界 |
| 权限模型 | RBAC 基础 + 条件策略 | 比纯 RBAC 细，且比通用策略语言更易实现和解释 |
| 审计模型 | 主记录 + 只追加事件 | 兼顾高效查询与事实追溯 |
| 恢复模型 | 事务/补偿/人工分级 | 如实处理外部副作用，避免伪“万能回滚” |
| 消息协调 | Redis 队列，PostgreSQL 为事实源 | 满足 MVP 异步任务，不引入额外消息中间件 |
| 工具版本 | 发布后不可变 | 保证调用、策略和审计可复现 |

后续若改变上述决策，应在 `docs/adr/` 新增 ADR，而不是直接删除历史理由。
