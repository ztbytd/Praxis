# 签名审计导出

Praxis 可将一个工作空间在固定时间窗口内的审计事件导出为 JSON，并使用 Ed25519 对规范化后的完整载荷签名。导出包包含事件、各聚合链的起止序号、链头、窗口是否从链首开始以及链段校验结果。该能力不需要数据库迁移。

## 配置签名密钥

生成独立的 32 字节 Ed25519 私钥，并将输出写入部署密钥系统或本地 `.env`，不要提交到 Git：

```powershell
.\.venv\Scripts\python -c "import base64; from cryptography.hazmat.primitives import serialization; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; key=Ed25519PrivateKey.generate(); print(base64.b64encode(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode())"
```

```dotenv
PRAXIS_AUDIT_SIGNING_PRIVATE_KEY=<base64-private-key>
PRAXIS_AUDIT_SIGNING_KEY_ID=audit-2026-q3
PRAXIS_AUDIT_EXPORT_MAX_EVENTS=10000
```

事件数超过上限时接口返回 `422`，调用方必须缩小时间窗口，系统不会静默截断证据。

## 定期导出

管理任务应记录上次成功窗口的截止时间，使用不重叠且连续的 UTC 窗口调用：

```http
GET /v1/admin/audit-events/export?workspace_id=<workspace-id>&occurred_from=<utc>&occurred_to=<utc>
X-Praxis-Admin-Key: <admin-key>
```

响应使用 `Content-Disposition` 给出建议文件名。只有在文件已写入数据库之外的受限只读归档并完成验证后，才能推进下一个窗口。定时器和外部归档凭据不放在 Praxis API 内，以缩小服务端权限范围。

## 离线验证

首次部署时应通过独立可信渠道固定公钥或其 SHA-256 指纹，不能把导出包内自带的公钥当作唯一信任根。验证时显式传入已固定的公钥：

```powershell
.\.venv\Scripts\python scripts\verify_audit_export.py `
  artifacts\audit\praxis-audit-<workspace>-<time>.json `
  --trusted-public-key <base64-public-key>
```

验证脚本校验规范化载荷的 SHA-256 摘要、Ed25519 签名和可信公钥指纹。退出码 `0` 表示通过，`1` 表示签名或信任校验失败，`2` 表示文件不可读或 JSON 格式错误。

## 密钥轮换与能力边界

轮换时先在外部信任库登记新公钥和新的 key ID，再切换 API 私钥；历史导出继续使用对应历史公钥验证。私钥应由部署密钥系统提供，生产环境宜进一步接入 KMS/HSM。

签名导出能证明归档后的内容未变化，并用连续时间窗口与链头暴露后续数据库重写。它不提供外部可信时间戳，也不能在攻击者可同时替换私钥、可信公钥和所有外部归档时单独证明历史真实性。
