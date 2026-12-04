# Render 环境变量填写指南

本文档说明 Render Web Service 需要填写的环境变量及其含义。**真实密钥仅在 Render Dashboard → 你的服务 → Environment 中填写，绝不要写进 GitHub、绝不要写进本文档。**

服务地址：`https://ai-video-studio-hzh0.onrender.com`  
Dashboard：`https://dashboard.render.com/web/srv-dc95uvp7lnhs73d1bs90`

---

## 一、当前已配置（保持不动）

| 变量名 | 值 | 说明 |
|---|---|---|
| `APP_ENV` | `production` | 生产模式，强制 Secure Cookie + Host 白名单 |
| `DEPLOY_PROFILE` | `public_demo` | 公网演示模式：SQLite + 全 Mock |
| `ALLOWED_HOSTS` | `ai-video-studio-hzh0.onrender.com` | 允许的 Host，多个用逗号分隔 |
| `DATABASE_URL` | `sqlite:///./public_demo.db` | 演示库；Render 免费层无持久磁盘，重启数据会丢 |
| `SESSION_TTL_SECONDS` | `43200` | 登录会话 12 小时 |
| `SESSION_COOKIE_SECURE` | `true` | HTTPS 专用 Cookie |
| `WEB_WORKERS` | `1` | 单进程（限流为内存实现） |
| `FORWARDED_ALLOW_IPS` | `0.0.0.0/0` | 信任 Render 反代头 |
| `ARK_MODE` | `mock` | 不调用真实视频生成模型 |
| `PROMPT_TEXT_MODE` | `mock` | 提示词扩写走 Mock 模板 |
| `PROMPT_VISUAL_MODE` | `mock` | 参考视频分析走 Mock 模板 |
| `PUBLISHER_MODE` | `mock` | 分发不真实发布 |
| `PROVISION_ENABLED` | `true` | 预置管理员账号 |
| `PROVISION_EMAIL` | `admin@ai-video-studio.local` | 管理员邮箱 |
| `PROVISION_TENANT_ID` | `demo-tenant` | 组织代码（登录时填写） |
| `PROVISION_TENANT_NAME` | `演示工作区` | 组织名称 |
| `PROVISION_PASSWORD` | （已注入，不显示） | 管理员密码，保存在本地 `.local-secrets/`，未入仓库 |

---

## 二、接入真实 AI 时新增（由你在 Render Dashboard 填写）

以下变量在**默认保持 Mock** 时无需填写。只有当你决定接入真实火山方舟模型时，才在 Render Dashboard 中逐条填写，并把对应的 `PROMPT_*_MODE` 从 `mock` 改为 `ark`。

| 变量名 | 是否必填 | 填写说明 |
|---|---|---|
| `ARK_API_KEY` | 切 ark 时必填 | 火山方舟控制台生成的 API Key；只填 Render Dashboard，不进 GitHub |
| `ARK_BASE_URL` | 可选 | 默认 `https://ark.cn-beijing.volces.com/api/v3` |
| `PROMPT_TEXT_MODEL` | ark 时必填 | 文本扩写模型 ID，建议 `doubao-seed-2-0-lite` |
| `PROMPT_VISUAL_MODEL` | ark 时必填 | 视觉多模态模型 ID，建议 `doubao-seed-1-8-251228` |
| `PROMPT_MAX_AI_COST_CNY` | ark 时必填 | 单次 AI 辅助最高可接受费用（元），超出拒绝调用，建议先填 `0.50` |
| `PROMPT_MAX_FRAME_COUNT` | 可选 | 参考视频抽帧上限，默认 `5` |

### 填写顺序（重要）

1. 在火山方舟控制台**开通模型**，并设置**模型用量上限**（防意外扣费）。
2. 在火山方舟控制台生成 `ARK_API_KEY`。
3. 在 Render Dashboard → 你的服务 → Environment 中填写上表变量。
4. 最后把 `PROMPT_TEXT_MODE` / `PROMPT_VISUAL_MODE` 从 `mock` 改为 `ark`，触发重新部署。
5. 前端「使用 AI 辅助」开关默认关闭，用户勾选并确认预估费用后才会调用真实模型。

---

## 三、安全边界（不可突破）

- 默认 Mock，界面明确标注"演示模式"，不调用任何收费接口。
- 真实调用前必须在前端展示预估费用，用户明确确认后才发起请求。
- 密钥仅通过服务端环境变量注入，前端无密钥输入框，不写 Git、不打印日志。
- `public_demo` 配置强制所有模式为 `mock`，无法切成 `ark`。
