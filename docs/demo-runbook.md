# 5–10 分钟演示流程

演示只通过治理台和公开 API 操作，不直接修改数据库。

## 准备

1. 启动 API、Worker 和 Web，确认 `/health/ready`；
2. 在治理台注册或登录管理员账号，创建工作空间并指定另一个登录账号为默认审批人；
3. 注册持有 `agent_operator` 角色的 Agent，保存一次性短期 JWT；审批账号使用自己的会话登录；
4. 注册并发布一个 R0 `praxis.sum` 函数工具；
5. 注册一个 R2 工具，并创建要求审批的策略；
6. 创建允许 R0 工具的策略。

## 演示顺序

1. **正常调用**：通过 SDK 使用 Agent JWT 发现 `praxis.sum` 并提交数字数组，展示 `SUCCEEDED` 与归一化结果；
2. **参数阻断**：删除必填字段再次提交，展示 Schema 错误且适配器未执行；
3. **越权阻断**：撤销 Agent 的工具角色并用原 JWT 再次调用，展示默认拒绝和 `policy_reason_code`；
4. **人工审批**：Agent 提交 R2 调用，展示 `PENDING_APPROVAL`；独立审批账号在“审批”页批准，展示调用继续执行；
5. **链路追溯**：运行 `praxis-demo-agent` 的两步任务，在 Agent“调用链”或“审计”页展示共同 `trace_id` 和父子边；
6. **审计**：打开调用详情，展示执行尝试、脱敏参数和有效审计哈希链；已配置签名私钥时可下载 Ed25519 签名导出并离线验签；
7. **事务回滚**：调用 `DATABASE` 原子批处理，让最后一个断言失败，展示此前写入全部回滚和 `TRANSACTION_ROLLED_BACK`；
8. **补偿恢复**：展示动态结果映射、逆序补偿和补偿失败转人工记录，解释原失败终态不被恢复动作覆盖。

演示智能体命令：

```powershell
.\.venv\Scripts\praxis-demo-agent `
  --workspace-id <workspace-id> --principal-id <principal-id> --access-token <token> `
  --first-tool-id <first-tool-id> --first-arguments '{"message":"hello"}' `
  --second-tool-id <second-tool-id> --second-arguments '{}' `
  --second-result-mapping '{"message":"/message"}'
```

演示智能体是验证客户端，支持顺序提交、父子调用上报和结果映射，但不宣称通用工作流编排或模型自主规划。
