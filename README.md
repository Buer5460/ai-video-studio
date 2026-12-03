# AI Video Studio — Stage 1 Core

独立于 `seedance-video-production` 的模块化单体核心服务。旧项目保持只读。

## 当前能力

- FastAPI 项目/视频任务/费用估算接口。
- SQLAlchemy + Alembic 迁移；默认 SQLite 本地运行，可通过 `DATABASE_URL` 使用 PostgreSQL。
- Prompt Assistant：简单提示词扩写、参考视频临时上传/关键帧抽取/改写、同租户已存作品选择。
- Prompt APIs 通过 tenant-bound API Key 哈希鉴权和每租户滑动窗口限流；Mock 默认，Ark 文本/视觉 Adapter fail-closed。
- Ark Provider 与 Mock Provider；默认 `ARK_MODE=mock`，不会触发真实供应商请求。
- 必须先创建任务报价，再通过独立确认端点提交；报价 ID 和确认金额必须匹配。
- 幂等键、用户自选单次/租户日月/项目预算策略、状态事件与确认审计。
- 确认时冻结租户额度；确定被拒时释放；超时未知保持冻结待对账；实际供应商成本经 reconciliation 后结算/退款。
- 超时/不确定结果进入 `submission_unknown`，禁止自动重提。
- Ark 请求令牌桶限流；429 标记 `provider_throttled`，保留冻结，允许同一已确认任务人工重试。
- 单片 Clip 与 Composition 分开持久化；成片计划只引用本租户/项目的已存片段，不覆盖 Clip 状态。
- TOS 私有桶检查、显式对象私有 ACL、内容哈希 Key、禁止覆盖、短期受控下载 URL。
- 供应商结果流式下载、体积上限、ffprobe 质检、TOS 转存；签名源 URL 不写入数据库或日志。

## 安全边界

当前版本**没有完整登录/RBAC/公开租户会话**；Prompt 辅助 API 另要求租户 API Key，但其他业务 API 仍是本地原型。仅供本机开发与演示，必须绑定 `127.0.0.1`，不可暴露公网、内网共享地址或反向代理。多租户 ID 仅用于数据模型隔离，不等于身份认证。Stage 3 前不得作为企业公网服务。

Ark 真实价格与现有估算公式尚未重新核实。系统不设默认单次/日/月硬上限；租户可通过预算策略自定义限额，字段 `null` 表示不限制。预算策略只作用户自选护栏，不代替额度/账单结算。无论是否设置预算，提交真实任务仍须逐次在确认接口显式接受费用。不会自动充值或切换收费 Provider。

## 安装与启动

```powershell
cd ai-video-studio
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env.local
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env.local
```

配置通过环境变量注入。不要把密钥填入已跟踪的 `.env.example`；若需要真实 Ark/TOS 环境，将秘密值放在本地未跟踪的环境文件或 Secret Manager。

## Prompt Assistant（Mock 默认）

- `POST /api/v1/prompt/enhance`：JSON `raw_prompt`，可选风格/时长，返回结构化提示词。
- `POST /api/v1/prompt/from-video`：`multipart/form-data`，上传短视频或传 `asset_id`，可选 `modify_instruction`；ffprobe 校验、FFmpeg 均匀抽取 3–5 帧，临时文件结束即清理。
- `GET /api/v1/prompt/reference-assets`：列出当前 API Key 所属租户的视频作品。
- 请求头用 `Authorization: Bearer <tenant prompt API key>`。API Key 数据库只存 SHA-256 哈希和 scope，不存明文。
- 本地签发 Prompt Token：先创建对应租户/项目，再运行 `python scripts/issue_prompt_api_key.py local-tenant --scope prompt:enhance --scope prompt:analyze`；原始 Token 只写一次到被 Git 忽略的 `.local-secrets/`，脚本不会打印它。复制到工作台 Prompt API Token 输入框（只在当前页面内存，不进入 localStorage）。
- `PROMPT_VISUAL_MODE=ark` / `PROMPT_TEXT_MODE=ark` 当前仍 fail-closed；须先核验官方模型/API/费用并获用户明确授权，开发联调默认保持 `mock`。
- 默认每租户每分钟 10 次；当前限流器为单进程内存实现，多 Worker/公网发布前须改为 Redis 共享限流。

## 创建项目并生成报价

```http
POST /api/v1/projects
Content-Type: application/json

{"tenant_id":"local-tenant","project_id":"demo","name":"Demo"}
```

```http
POST /api/v1/video/estimate-cost
Content-Type: application/json

{"tenant_id":"local-tenant","project_id":"demo","prompt":"山间古寺，晨雾缓缓升起","duration":5,"aspect_ratio":"9:16","resolution":"720p"}
```

再用 `POST /api/v1/video/tasks` 创建等待确认的报价，必须带 `Idempotency-Key` 请求头。该接口**不会**调用 Ark。只有用户看过返回的金额/模型/参数后，显式调用：

```http
POST /api/v1/video/tasks/{task_id}/confirm
Content-Type: application/json

{"tenant_id":"local-tenant","quote_id":"<quote_id from response>","accepted_cost_cny":"<exact quoted amount>"}
```

默认 Mock 模式只创建本地模拟任务。改成 `ARK_MODE=live` 需要在服务端配置密钥；确认调用会发起真实收费任务。不要在未核实当前费率、预算与 TOS 状态前切换 live。

租户预算由用户自行维护（全部 `null` 即无限制，不能理解为无需费用确认）：

```http
GET /api/v1/budget-policy/local-tenant
PUT /api/v1/budget-policy/local-tenant
Content-Type: application/json

{"max_single_task_cny":null,"daily_limit_cny":"100.00","monthly_limit_cny":null}
```

当前预算 API 以租户 ID 作为本地原型参数，**不是公网身份认证**。上线前必须由已登录的服务端身份推导租户 ID，禁止信任浏览器任填值。

成片计划使用独立接口，不会复用/覆盖 Clip 状态：

```http
POST /api/v1/video/compositions
Content-Type: application/json
Idempotency-Key: composition-request-0001

{"tenant_id":"local-tenant","project_id":"demo","title":"Campaign cut","clip_output_ids":["video-output-id"]}
```

新建后为 `draft`，通过 `POST /api/v1/video/compositions/{task_id}/validate` 可转为 `validated`。FFmpeg Composition Worker 尚未启用，本接口不会排队或收费。

Clip 任务另有 `GET /api/v1/video/tasks?tenant_id=...`、`POST /api/v1/video/tasks/{task_id}/cancel?tenant_id=...` 和 `GET /api/v1/billing/accounts/{tenant_id}`。已受理任务取消后仍需供应商账单对账，额度冻结不会提前释放。

## TOS 状态

`POST /api/v1/video/tasks/{task_id}/sync` 是人工触发的查询与结果交付操作：仅已确认且有供应商任务 ID 时执行；成功结果会下载、ffprobe 检查并上传私有 TOS。只读检查发现旧配置中的 Bucket 名不匹配；经授权从账号列表确认同 Region 私有 Bucket 后，已写入被 Git 忽略的 `.env.local`（只含 TOS 配置，`ARK_MODE=mock`）。ACL/Policy 私有已验证；尚未上传任何对象或运行真实付费任务。应用不会自动创建 Bucket 或更改权限。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

测试均使用临时 SQLite、Fake HTTP/TOS，不触达真实 Ark/TOS，不产生费用。
