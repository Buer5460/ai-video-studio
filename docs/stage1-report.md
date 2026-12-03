# Stage 1 交付报告 — 核心服务 MVP

日期：2026-12-03

状态：**核心代码与 Mock 验证已完成；真实 Ark→TOS 交付验收阻塞，不能标记 Stage 1 全部验收通过。**

## 已交付

- FastAPI 模块化单体核心骨架，支持 SQLite 开发与 PostgreSQL SQLAlchemy URL。
- Alembic 初始迁移：`tenants`、`projects`、`video_tasks`、`video_task_events`、`video_outputs`。
- Ark Provider + Mock Provider；默认 `ARK_MODE=mock`。
- 任务创建只生成报价，独立确认端点才会进入 Provider 提交。
- 单任务/项目/租户日预算/租户月预算服务端校验；费用用 Decimal；预算通过环境变量调整。
- 租户+幂等键唯一约束、请求参数哈希冲突检测、原子确认、防重复确认。
- Provider 超时进入 `submission_unknown`，不自动重提。
- 模型白名单、Seedance 2.0 最长 15 秒、标识符安全字符校验。
- Live 模式必须具备 Ark Key、TOS 凭证/Bucket、非零日/月预算；发起 Ark 请求前先只读确认 TOS 私有性。
- 人工触发任务同步；成功结果流程为受限域名下载、文件体积限制、ffprobe、SHA-256、TOS 私有 ACL 上传、只持久化对象 Key/元数据；受控下载链接有效期 15 分钟。
- 停滞任务 `cgt-20261124153828-64w4p` 已在 `docs/stalled-tasks.md` 本地标注为 `stalled / needs_manual_review`。没有查询或重新提交。
- 原项目备份：`G:\Users\何敬一\Documents\默认项目\backup\ai-video-studio\2026-12-03-stage1-baseline`。
- 原项目只读 Git 基线：`00930eb`。新工程独立 Git 提交：`a5d919c`。

## API

- `GET /health`
- `POST /api/v1/projects`
- `POST /api/v1/video/estimate-cost`
- `POST /api/v1/video/tasks`（必须有 `Idempotency-Key`；只报价，不提交）
- `POST /api/v1/video/tasks/{task_id}/confirm`（必须提交 quote ID 与精确接受金额）
- `GET /api/v1/video/tasks/{task_id}?tenant_id=...`
- `POST /api/v1/video/tasks/{task_id}/sync?tenant_id=...`（人工触发供应商查询及结果转存）
- `GET /api/v1/videos/{video_id}/download-url?tenant_id=...`

应用当前没有登录/RBAC/API Key 身份认证；README 明确要求只绑定 `127.0.0.1`，Stage 3 前不得暴露公网或共享网络。

## 验证结果

- 新工程测试：**19 passed**，全部是 Mock/Fake HTTP/Fake TOS/临时 SQLite，不产生真实费用、不访问 Ark/TOS。
- Python `compileall`：通过。
- Alembic SQLite `upgrade head/current`：通过，`0001_initial_core`。
- PostgreSQL Alembic 离线 DDL 生成：通过，6 张表；**未连接真实 PostgreSQL**。
- ffprobe 函数实测：临时 H.264 MP4 可解析，1 秒、1 视频流；临时视频已删除。
- 凭证格式扫描：新工程 0 命中；Git 索引不含 `.env`、SQLite 数据库、MP4。
- 测试警告：Starlette 提示 TestClient/httpx 未来兼容性警告，不影响 19 项通过。

## 未完成 / 阻塞项

1. **TOS 桶名错误已修复，转存仍未实测**：旧配置的 Bucket 名与账号列表不匹配，故原 HeadBucket 返回 404。经用户授权只读 ListBuckets 后发现同区域现有桶；其 HeadBucket、ACL、Policy 均确认私有。已在本机创建被 Git 忽略的 `.env.local`，只配置 TOS 凭证与正确桶名，`ARK_MODE=mock`，没有复制 Ark Key。没有创建桶、改权限或上传对象；真实视频转存闭环仍未验收。
2. **Ark 当前官方文档未复核**：agent-reach 的 `mcporter` CLI 与 Exa MCP 工具均不可用。当前实现参数沿用 Stage 0 对历史代码的静态审计，不声称已按当前官方文档确认。恢复官方文档访问后，应核对 Endpoint、模型 ID、限流、请求字段及费用。
3. **真实付费任务未运行**：没有对具体模型/时长/分辨率的单次费用确认；因此未调用真实 Ark，不可宣称生成/计费验收通过。
4. **计费估算仅为临时值**：沿用历史每秒估算系数；确认官方费率后再调整。默认单次 cap 为 ¥20；Live 模式要求设置非零 `DAILY_BUDGET_CNY` 和 `MONTHLY_BUDGET_CNY`。业务方尚未给出正式日/月预算数值。
5. **商业化权限未完成**：当前缺少用户认证、RBAC、API Key 管理、并发 Worker、Webhook、素材授权库；仅适合本地开发，不能作为多租户公网平台。

## Live 安全闸

- 默认 Mock 模式；真实 API 仅在本地服务端 `ARK_MODE=live` 且必需设置齐全时可能触发。
- 报价创建不会提交任务；逐次确认必须传入准确 quote ID 与金额。
- 若报价过期、金额变化、超出任一预算，或 TOS 私有性无法确认，服务端拒绝提交。
- 外部提交结果不确定时禁止自动重试。
- 不自动充值、不自动换模型、不把供应商临时 URL 作为永久作品地址。

## 下一步

1. 已完成 TOS 桶名修正与私有 ACL/Policy 只读核验；若后续控制台更改桶策略，应重新检查。
2. 恢复 agent-reach Exa 或提供官方 Ark 文档可访问路径，完成接口与费率核对。
3. 给出正式单次/日/月预算政策；当前日/月 cap 是用户可配置项，Live 模式不能留空或为零。
4. 将 Ark Key 安全配置在本地未跟踪的 `.env.local`（不要发到聊天）；逐次展示模型、参数与费用估算，收到该次具体费用的明确确认后，才可调用真实 Ark。
