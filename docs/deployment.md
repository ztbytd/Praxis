# 部署与运维基线

## 配置

复制 `.env.example` 为 `.env`，至少设置：

- `PRAXIS_ADMIN_API_KEY`：高熵控制面管理密钥；
- `PRAXIS_AUTH_JWT_SECRET`：至少 32 字节的高熵 JWT 签名密钥；
- `PRAXIS_PAYLOAD_ENCRYPTION_KEY_ID`：活动密钥标识；
- `PRAXIS_PAYLOAD_ENCRYPTION_KEYS`：JSON 对象形式的密钥环，例如 `{"approval-v1":"<old-fernet>","approval-v2":"<new-fernet>"}`；
- 目标 PostgreSQL、Redis 地址和允许的 CORS 来源。
- `PRAXIS_SMTP_HOST`、`PRAXIS_SMTP_FROM_EMAIL` 及邮件服务凭据：注册验证码和找回密码邮件需要可用的 SMTP。注册邮箱验证默认开启；邮件服务不可用时相关入口返回 503，不会提示已发送。

不要提交 `.env`。管理密钥和 JWT 签名密钥只提供给 API，不应注入 Worker 或 Web 静态镜像。审批加密密钥环需要同时提供给 API 和 Worker。轮换采用两阶段：先将新旧密钥都加入 `PRAXIS_PAYLOAD_ENCRYPTION_KEYS` 并滚动发布全部实例；再把 `PRAXIS_PAYLOAD_ENCRYPTION_KEY_ID` 切换到新 ID 并再次滚动发布。只有确认数据库中不再存在引用旧 ID 的待审批或待恢复载荷后，才能在后续发布中移除旧密钥。

## 本地进程方式

```powershell
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\praxis-api
.\.venv\Scripts\praxis-worker

Set-Location apps/web
npm run dev
```

上线前依次检查 `/health/live` 与 `/health/ready`。前者仅证明进程存活，后者检查 PostgreSQL 和 Redis 连通性。

## Compose 基线

```powershell
docker compose config
docker compose up --build -d
docker compose ps
```

Compose 包含 PostgreSQL、Redis、API、Worker 和 Web。API 容器启动时执行 `alembic upgrade head`；Worker 和 Web 等待 API 健康。默认宿主入口为 API `http://localhost:18000` 和 Web `http://localhost:18080`，可通过 `PRAXIS_COMPOSE_API_PORT` 与 `PRAXIS_COMPOSE_WEB_PORT` 修改。数据库和 Redis 默认不暴露宿主端口。

部署后检查健康接口、Worker 状态及一条完整的工具调用链。研究实验的运行入口、环境记录和复核步骤见[论文实验与复核](paper-experiments.md)。

## 迁移、备份与恢复检查表

在隔离恢复库执行以下流程，并按实际备份间隔和故障时刻测量 RTO、RPO。生产环境需要常驻备份调度、告警和定期恢复演练；历史本机耗时不能作为生产保证。

1. 执行 `alembic upgrade head`，确认版本为 `0002_registration_codes`；该迁移在现有库上新增注册验证码表，发布前先备份并在隔离库演练；
2. 记录 `alembic current`，创建最小工作空间和工具调用数据；
3. 使用组织批准的 PostgreSQL 工具完成一致性备份；
4. 恢复到隔离数据库，检查行数、关键关联、审批密文和审计哈希链；
5. 在恢复实例执行只读查询和一条 R0 测试调用；
6. 记录 RTO、RPO、备份大小、恢复耗时和失败信息；
7. 清理隔离环境前确认没有生产凭据或个人数据残留。

## 发布与回退

- 发布前保存当前镜像摘要、迁移版本、配置键清单和测试报告；
- 数据库迁移先在恢复副本演练，再进入维护窗口；
- 当前仍处开发期，只维护最新空库基线，不提供旧开发数据迁移或应用回退兼容；功能冻结后新增结构变更才使用前向迁移；
- 监控拒绝率、待审批积压、`UNKNOWN`、`MANUAL_REVIEW`、补偿失败和审计写入错误；
- PostgreSQL 是事实来源，Redis 故障不得放宽权限或删除审计事实。
