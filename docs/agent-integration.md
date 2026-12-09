# Agent 与 LangGraph 接入

Praxis 的治理台用于配置工作空间、主体、工具、策略和审批；Agent 运行时不操作治理台，也不持有管理密钥。运行时只需要工作空间 ID、主体 ID 和该主体的短期 JWT。

## 安装

基础异步客户端随 praxis-governance 安装。使用 LangGraph 动态工具适配器时安装可选依赖：

    .\.venv\Scripts\python -m pip install -e ".[agent]"

agent extra 固定 LangGraph 1.2.11；正式 v3 对照只使用 `DIRECT`、`SCHEMA_ONLY` 与 `PRAXIS`，未将 LangGraph 纳入评测组。

## 直接使用异步客户端

    from uuid import UUID

    from praxis_agent_sdk import AgentToolResult, PraxisClient


    async def run() -> None:
        async with PraxisClient(
            base_url="http://localhost:18000",
            workspace_id=UUID("<workspace-id>"),
            principal_id=UUID("<principal-id>"),
            access_token="<short-lived-jwt>",
        ) as client:
            tools = await client.discover_tools()
            call = await client.submit(
                tools[0].id,
                {"message": "hello"},
                idempotency_key="agent-task-0001",
            )
            result = AgentToolResult.from_call(call)
            print(result.status, result.call_id, result.trace_id)

submit 将治理拒绝、限流、等待审批、执行失败和结果未知作为经过校验的工具调用事实返回，不会把这些预期治理结果误报为网络异常。身份失效、跨工作空间、请求格式错误等 API 错误抛出 PraxisApiError；网络故障抛出 PraxisTransportError。

客户端还提供：

- wait_for_terminal：等待 Worker 或审批流程把调用推进到终态，超时抛出 PraxisWaitTimeout；
- cancel：取消仍处于 RECEIVED 或 PENDING_APPROVAL 的本人调用；
- get_call、get_trace、get_audit_trail：读取调用、因果链和哈希链审计事实。

## LangGraph 动态工具

    from langgraph.prebuilt import create_react_agent

    from praxis_agent_sdk import PraxisClient, PraxisToolkit


    async def build_agent(model, workspace_id, principal_id, access_token):
        client = PraxisClient(
            base_url="http://localhost:18000",
            workspace_id=workspace_id,
            principal_id=principal_id,
            access_token=access_token,
        )
        toolkit = PraxisToolkit(client)
        tools = await toolkit.load_tools()
        return create_react_agent(model, tools), client

load_tools 调用主体范围内的 Discovery 接口，并将每个已发布工具的名称、描述和 JSON Schema 转换为 LangChain StructuredTool。ToolNode 执行工具时，实际调用进入 Praxis；外部 HTTP、MCP、函数或数据库工具不会被 Agent 绕过。

工具返回给图的是稳定 JSON：

    {
      "call_id": "<uuid>",
      "trace_id": "<uuid>",
      "status": "PENDING_APPROVAL",
      "terminal": false,
      "approval_required": true,
      "result": null,
      "reason_code": "POLICY_REQUIRE_APPROVAL",
      "error": null
    }

默认情况下，等待审批会立即返回图，由图持久化 call_id 并进入人工中断；不要让在线 Agent 无限阻塞。仅在受控流程中可设置 approval_wait_seconds，由 Toolkit 轮询终态。

## Trace 语义

每次 Agent 运行创建一个 PraxisToolkit。Toolkit 串行提交工具调用，把首个调用的 trace_id 和 call_id 自动用于下一步的 trace_id 与 parent_call_id，形成确定性的线性因果链。新任务开始前调用 reset_trace()。

并行或分支图不应共享 Toolkit 的可变线性上下文。此时直接使用 PraxisClient.submit，由图状态显式传入每个分支的 trace_id 和 parent_call_id。

## 凭据边界

- Agent 只能持有主体 JWT，不得注入 PRAXIS_ADMIN_API_KEY；
- JWT 与 workspace/principal 绑定，跨空间使用会被拒绝；
- SDK 默认禁用环境代理和自动重定向；
- Token 不写入日志、调用参数、LangGraph checkpoint 或模型上下文；
- 管理面负责签发和轮换短期 Token，Agent 不创建主体、工具或策略。

## 无模型验证

tests/unit/test_agent_sdk.py 使用受控 HTTP transport 验证发现、调用、治理拒绝、审批等待、终态轮询、取消以及 LangGraph Tool 的 trace 传播，不调用任何模型。praxis-demo-agent 通过该 SDK 执行运行时工具调用。
