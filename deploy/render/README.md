# Render 部署适配说明

Render 免费层与本地 Docker Compose 的差异：

1. **只部署 Web 服务**，不跑 docker-compose。Postgres 用 Render 托管实例，连接串通过环境变量注入。
2. **无持久磁盘**：上传的视频/临时帧不会长期保留；当前 Mock 阶段不产生真实成片，影响可控。
3. **15 分钟无流量休眠**：首次访问可能等待约 1 分钟。
4. **免费 Postgres 30 天过期**，且每个 workspace 只能有一个免费实例；如果你已有免费数据库用于别的项目，请改用 Neon/Supabase 免费层或升级 Render 数据库。

## 部署步骤（Render Dashboard，GitHub 登录，无需手机验证码）

1. 把项目推到你的 GitHub（例如 `https://github.com/<你的账号>/ai-video-studio`）。
2. Render Dashboard → New → Web Service，选择该仓库。
3. 配置：
   - Runtime: `Docker`
   - Dockerfile Path: `./Dockerfile`（已包含 ffmpeg）
   - Plan: `Free`
   - Region: `Singapore`（离国内较近）
   - Health Check Path: `/health`
4. 环境变量（不要写进仓库）：
   - `APP_ENV=production`
   - `DATABASE_URL=<Render Postgres 连接串>`
   - `ALLOWED_HOSTS=<你的服务名>.onrender.com`
   - `SESSION_COOKIE_SECURE=true`
   - `ARK_MODE=mock`、`PROMPT_VISUAL_MODE=mock`、`PROMPT_TEXT_MODE=mock`、`PUBLISHER_MODE=mock`
   - `PROVISION_ENABLED=true` + `PROVISION_EMAIL` / `PROVISION_TENANT_ID` + `PROVISION_PASSWORD`（管理员密码，单独注入）
5. 数据库：New → PostgreSQL，免费层；把 Internal Database URL 填到 `DATABASE_URL`。
6. 应用启动时 `deploy/entrypoint.sh` 会自动执行 `alembic upgrade head`。

## 重要提醒

- 免费层不适合生产；正式商用请升级到付费计划并配置持久磁盘与自定义域名。
- 保持所有 `*_MODE=mock`，未经逐笔确认不要切 `live`。
- 不要把任何密钥写进 GitHub 仓库或本文。
