# Stage 1 交付报告 — 核心服务 MVP

日期：2026-12-03

状态：**Stage 1 核心服务与本地工作台已实现；Mock 验证通过。真实 Ark→TOS 付费验收尚未执行，不能标记 Stage 1 全部验收通过。**

## 已交付

- FastAPI 模块化单体核心骨架，支持 SQLite 开发与 PostgreSQL SQLAlchemy URL。
- Alembic 迁移 0001–0006：租户/项目/可选用户预算、Clip 任务/事件、Composition 任务/事件、额度/usage ledger、视频输出/质检报告、租户 API Key 哈希。
- Ark Provider + Mock Provider；默认 `ARK_MODE=mock`。
- 任务创建只生成报价，独立确认端点才会进入 Provider 提交。
- 用户可选的单任务/项目/租户日/月预算服务端校验；未配置为 unlimited；费用用 Decimal；预算策略保存在租户表。
- 报价确认时冻结租户额度；确定被拒时释放；`submission_unknown` 保持冻结；账务 reconciliation 可记录实际供应商成本、客户价、毛利、结算和部分退款。
- 租户+幂等键唯一约束、请求参数哈希冲突检测、原子确认、防重复确认。
- Provider 超时进入 `submission_unknown`，不自动重提；429 令牌桶限流后转 `provider_throttled`，保留原确认与冻结额度，可同 key 人工重试。
- 单片 Clip 与 CompositionTask 分表/分事件；Composition API 校验引用同租户已存 Clip，`draft→validated` 骨架不触发供应商。
- 本地中文 HTML 工作台：项目/参数/估价/预算/余额/任务列表；不含密钥字段，生产前仍须身份认证与租户上下文。
- Prompt 助手区：参考视频拖入/选择、元信息预览、修改要求、Prompt 扩写/撤销；后端使用租户哈希 API Key、scope 和每租户限流，Mock 默认，不连接实时模型。
- 成片结果经 ffprobe/FFmpeg 检查视频流、时长、可选音轨、近乎全黑内容；质量报告落库后才可上传私有 TOS。
- 模型白名单、Seedance 2.0 最长 15 秒、标识符安全字符校验。
- Live 模式必须具备 Ark Key、TOS 凭证/Bucket；发起 Ark 请求前先只读确认 TOS 私有性。预算上限由租户自选，无系统默认硬上限；逐次费用确认仍强制。
- 人工触发任务同步；成功结果流程为受限域名下载、文件体积限制、ffprobe、SHA-256、TOS 私有 ACL 上传、只持久化对象 Key/元数据；受控下载链接有效期 15 分钟。
- 停滞任务 `cgt-20261124153828-64w4p` 已在 `docs/stalled-tasks.md` 本地标注为 `stalled / needs_manual_review`。没有查询或重新提交。
- 原项目备份：`G:\Users\何敬一\Documents\默认项目\backup\ai-video-studio\2026-12-03-stage1-baseline`。
- 原项目只读 Git 基线：`00930eb`。新工程独立 Git 提交：`a5d919c`。

## API

- `GET /health`
- `POST /api/v1/projects`
- `GET /api/v1/budget-policy/{tenant_id}` / `PUT /api/v1/budget-policy/{tenant_id}` (nullable user-defined limits)
- `GET /api/v1/billing/accounts/{tenant_id}`
- `GET /api/v1/prompt/reference-assets?project_id=...`
- `POST /api/v1/prompt/enhance`（Bearer tenant Prompt API key）
- `POST /api/v1/prompt/from-video`（multipart upload 或同租户/项目 `asset_id`）
- `POST /api/v1/video/estimate-cost`
- `POST /api/v1/video/tasks`（必须有 `Idempotency-Key`；只报价，不提交）
- `POST /api/v1/video/tasks/{task_id}/confirm`（必须提交 quote ID 与精确接受金额）
- `GET /api/v1/video/tasks/{task_id}?tenant_id=...`
- `GET /api/v1/video/tasks?tenant_id=...`
- `POST /api/v1/video/tasks/{task_id}/cancel?tenant_id=...`
- `POST /api/v1/video/tasks/{task_id}/sync?tenant_id=...`（人工触发供应商查询及结果转存）
- `POST /api/v1/video/compositions` / `POST /api/v1/video/compositions/{task_id}/validate` / `GET /api/v1/video/compositions/{task_id}`
- `GET /api/v1/videos/{video_id}/download-url?tenant_id=...`

Prompt Assistant API 需要租户 API Key 哈希与 scope；其他业务 API 仍没有完整登录/RBAC，会信任客户端提供的 tenant_id。README 明确要求只绑定 `127.0.0.1`，Stage 3 前不得暴露公网或共享网络。

## 验证结果

- 新工程测试：**40 passed**，全部是 Mock/Fake HTTP/Fake TOS/临时 SQLite，不产生真实费用、不访问 Ark/TOS。
- Python `compileall`：通过。
- Alembic SQLite 从空库完整 `upgrade head/current`：通过，当前 `0006_tenant_prompt_api_keys`；覆盖信用账本、预算、Composition、质检与 API Key 哈希表。
- PostgreSQL Alembic 离线 DDL：升至 0006 的完整离线 DDL 已生成通过；**未连接真实 PostgreSQL**。
- ffprobe/FFmpeg 实测：临时蓝色 H.264 片段通过；全黑片段被识别并拒绝；临时视频已删除。
- 凭证格式扫描：新工程 0 命中；Git 索引不含 `.env`、SQLite 数据库、MP4。
- Prompt API Key 只保存 SHA-256 哈希和 scope；本地签发脚本将一次性明文写入 Git 忽略的 `.local-secrets/`，脚本不打印密钥。Prompt 文本/关键帧不入业务库或日志；Mock 明确声明未做真实视觉理解。
- 测试警告：Starlette 提示 TestClient/httpx 未来兼容性警告，不影响 40 项通过。

## 未完成 / 阻塞项

1. **TOS 桶名错误已修复，转存仍未实测**：旧配置的 Bucket 名与账号列表不匹配，故原 HeadBucket 返回 404。经用户授权只读 ListBuckets 后发现同区域现有桶；其 HeadBucket、ACL、Policy 均确认私有。已在本机创建被 Git 忽略的 `.env.local`，只配置 TOS 凭证与正确桶名，`ARK_MODE=mock`，没有复制 Ark Key。没有创建桶、改权限或上传对象；真实视频转存闭环仍未验收。
2. **Ark 当前官方文档未复核**：agent-reach 的 `mcporter` CLI 与 Exa MCP 工具均不可用。当前实现参数沿用 Stage 0 对历史代码的静态审计，不声称已按当前官方文档确认。恢复官方文档访问后，应核对 Endpoint、模型 ID、限流、请求字段及费用。
3. **真实付费任务未运行**：没有对具体模型/时长/分辨率的单次费用确认；因此未调用真实 Ark，不可宣称生成/计费验收通过。
4. **计费估算仅为临时值**：沿用历史每秒估算系数；确认官方费率和客户价目表后再调整。系统不设置单次/日/月默认 cap；用户未配置 nullable 限额即不限。当前 quote 暂按估价 1:1 作为原型客户价，不可视为正式商业价目。
5. **商业化权限未完成**：当前缺少用户认证、RBAC、API Key 管理、Redis/Celery 多进程队列/共享限流、Webhook、素材授权库；仅适合本地开发，不能作为多租户公网平台。

## Live 安全闸

- 默认 Mock 模式；真实 API 仅在本地服务端 `ARK_MODE=live` 且必需设置齐全时可能触发。
- 报价创建不会提交任务；逐次确认必须传入准确 quote ID 与金额。
- 若报价过期、金额变化、超出用户自设预算、额度不足或 TOS 私有性无法确认，服务端拒绝提交。
- 外部提交结果不确定时禁止自动重试。
- 不自动充值、不自动换模型、不把供应商临时 URL 作为永久作品地址。

## 下一步

1. 已完成 TOS 桶名修正与私有 ACL/Policy 只读核验；若后续控制台更改桶策略，应重新检查。
2. 恢复 agent-reach Exa 或提供官方 Ark 文档可访问路径，完成接口与费率核对。
3. 用户可选择配置单次/日/月预算；所有限额都可留空，留空不取消逐次确认要求。额度账户必须由已批准的支付/运营机制充值；当前没有支付渠道或公网充值接口。
4. 将 Ark Key 安全配置在本地未跟踪的 `.env.local`（不要发到聊天）；逐次展示模型、参数与费用估算，收到该次具体费用的明确确认后，才可调用真实 Ark。
