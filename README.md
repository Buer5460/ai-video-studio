# AI Video Studio — Stage 1 Core

独立于 `seedance-video-production` 的模块化单体核心服务。旧项目保持只读。

## 当前能力

- FastAPI 项目/视频任务/费用估算接口。
- SQLAlchemy + Alembic 初始迁移；默认 SQLite 本地运行，可通过 `DATABASE_URL` 使用 PostgreSQL。
- Ark Provider 与 Mock Provider；默认 `ARK_MODE=mock`，不会触发真实供应商请求。
- 必须先创建任务报价，再通过独立确认端点提交；报价 ID 和确认金额必须匹配。
- 幂等键、租户日/月/项目/单任务预算校验、状态事件与确认审计。
- 超时/不确定结果进入 `submission_unknown`，禁止自动重提。
- TOS 私有桶检查、显式对象私有 ACL、内容哈希 Key、禁止覆盖、短期受控下载 URL。
- 供应商结果流式下载、体积上限、ffprobe 质检、TOS 转存；签名源 URL 不写入数据库或日志。

## 安全边界

当前版本**没有登录/RBAC/API Key 身份认证**，仅供本机开发与演示。必须绑定 `127.0.0.1`，不可暴露公网、内网共享地址或反向代理。多租户 ID 仅用于数据模型隔离，不等于身份认证。Stage 3 前不得作为企业公网服务。

Ark 真实价格与现有估算公式尚未重新核实。默认单次上限保留 ¥20；日/月预算 `0` 表示不启用，正式商用前需按财务策略设置非零值并核实官方费率。无论预算如何配置，提交真实任务仍须逐次在确认接口显式接受费用。不会自动充值或切换收费 Provider。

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

## TOS 状态

`POST /api/v1/video/tasks/{task_id}/sync` 是人工触发的查询与结果交付操作：仅已确认且有供应商任务 ID 时执行；成功结果会下载、ffprobe 检查并上传私有 TOS。只读检查发现旧配置中的 Bucket 名不匹配；经授权从账号列表确认同 Region 私有 Bucket 后，已写入被 Git 忽略的 `.env.local`（只含 TOS 配置，`ARK_MODE=mock`）。ACL/Policy 私有已验证；尚未上传任何对象或运行真实付费任务。应用不会自动创建 Bucket 或更改权限。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

测试均使用临时 SQLite、Fake HTTP/TOS，不触达真实 Ark/TOS，不产生费用。
