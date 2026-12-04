# AI Video Studio｜公网部署与运维操作指南（Stage 1）

> 本文面向运维人员，目标是**稳妥上线而不产生真实费用**。当前所有外部能力默认 `mock`：`ARK_MODE=mock`、`PROMPT_*=mock`、`PUBLISHER_MODE=mock`。未经用户逐笔确认，不要改成 `live`。

---

## 0. 上线前必须知道的三条红线

1. **不擅自扣费**：`ARK_MODE` 保持 `mock` 时不会请求火山方舟。要开 `live`，必须由负责人逐笔确认具体模型、参数和费用，并填入服务端密钥。
2. **不擅自发布**：`PUBLISHER_MODE=mock` 时一键分发只写模拟记录，不会访问抖音/小红书/快手/视频号真实账号。
3. **密钥零泄露**：所有密钥通过服务端环境变量或 Docker Secret 注入；`.env.production`、`deploy/secrets/`、`deploy/nginx/certs/` 均被 Git 忽略，绝不提交、不打印。

---

## 1. 已具备 / 尚缺的部署条件

| 项目 | 当前状态 |
|---|---|
| FastAPI Web + 登录/会话/CSRF | 已有 |
| PostgreSQL 迁移（Alembic 0001–0008） | 已有；容器启动时自动执行 |
| ffmpeg / ffprobe 质检与抽帧 | 已有；已写入 Dockerfile 安装 |
| Vue/原生 HTML 三步工作台 | 已有；由 FastAPI 同源提供，不再用 `file://` |
| Docker 镜像 + Compose（web/db/nginx） | **本次新增** |
| Nginx 反向代理 / HTTPS 模板 | **本次新增** |
| 生产配置模板 `.env.production.example` | **本次新增** |
| Host 白名单 / 全局限流 / 请求体上限 / 安全响应头 | **本次新增** |
| 邀请制初始管理员 | **本次新增**（entrypoint 可选执行） |
| Redis / Celery 多进程共享限流与队列 | **尚未实现**；当前 `WEB_WORKERS=1`，扩容前必须改造 |

---

## 2. 目录里的部署文件

```text
Dockerfile                              # Python + ffmpeg 运行镜像，非 root 用户
docker-compose.yml                      # web + PostgreSQL + nginx
deploy/entrypoint.sh                    # 启动时执行 alembic upgrade head，可选预置管理员
deploy/nginx/conf.d/default.conf        # HTTP 反向代理与上传大小限制
deploy/nginx/conf.d/ssl.conf.example    # HTTPS 配置模板（复制后填写域名/证书）
.env.production.example                 # 生产环境变量模板（只有字段名，没有密钥）
docs/DEPLOYMENT.md                      # 本指南
```

---

## 3. 环境准备

1. 一台 Linux 服务器（建议 2 核 4G 起），已安装 Docker 20+ 与 Docker Compose v2。
2. 一个域名并解析到服务器公网 IP（先用 HTTP 验证，再配 HTTPS）。
3. 开放防火墙端口 80/443；数据库 5432 不要对公网开放。
4. 本地准备好项目目录：

```bash
cd /opt/ai-video-studio   # 或用你的部署目录
git clone <你的仓库地址> .   # 仓库中不应包含 .env.production 与真实密钥
```

---

## 4. 首次启动（HTTP，先做内网/本机验证）

```bash
# 1) 复制生产配置模板
cp .env.production.example .env.production

# 2) 编辑 .env.production：
#    - ALLOWED_HOSTS 改成你的域名或服务器 IP
#    - DATABASE_URL 中的占位密码要与下一步的 Secret 文件保持一致
#    - APP_ENV=production、SESSION_COOKIE_SECURE=true（HTTP 阶段浏览器可能不存 Cookie，见下方说明）
#    - 保持 ARK_MODE / PROMPT_* / PUBLISHER_MODE 为 mock

# 3) 写入数据库密码 Secret（只在本机，注意权限）
mkdir -p deploy/secrets deploy/nginx/certs deploy/nginx/conf.d
printf '%s' '你的数据库密码' > deploy/secrets/postgres_password.txt
chmod 600 deploy/secrets/postgres_password.txt

# 4) 如需预置第一个管理员，在 .env.production 中开启并设置
#    PROVISION_ENABLED=true、PROVISION_EMAIL、PROVISION_TENANT_ID
#    并通过安全方式传入 PROVISION_PASSWORD（不要写进文件）

# 5) 启动
docker compose up -d --build

# 6) 查看状态与日志
docker compose ps
docker compose logs -f web
```

> **HTTP 阶段的 Cookie 提醒**：`production` 强制 `Secure` Cookie，浏览器只在 HTTPS 下发送。因此**正式使用必须配 HTTPS**；若只在服务器本机用 curl 验证 API，可直接访问 `http://127.0.0.1:8000/health`，或用本地端口转发。

打开浏览器访问 `http://你的域名/`，应跳转登录页；用预置管理员邮箱、组织代码、密码登录。

---

## 5. 配置 HTTPS

1. 申请证书（Let's Encrypt 或自有证书），放到：

```text
deploy/nginx/certs/fullchain.pem
deploy/nginx/certs/privkey.pem
```

2. 复制模板并修改域名与证书文件名：

```bash
cp deploy/nginx/conf.d/ssl.conf.example deploy/nginx/conf.d/ssl.conf
vim deploy/nginx/conf.d/ssl.conf     # 替换 example.com 为你的域名
```

3. 重载 Nginx：

```bash
docker compose exec nginx nginx -s reload
```

4. 浏览器访问 `https://你的域名/`，确认登录与三步工作台正常。

---

## 6. 日常运维

```bash
# 查看服务状态
docker compose ps

# 查看日志（Web / DB / Nginx）
docker compose logs -f web
docker compose logs --tail=200 db
docker compose logs --tail=200 nginx

# 重启单个服务
docker compose restart web

# 备份数据库（建议每天）
docker compose exec db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > backups/backup_$(date +%F).sql

# 手动执行迁移（通常 entrypoint 已自动执行）
docker compose exec web alembic upgrade head

# 查看当前迁移版本
docker compose exec web alembic current

# 停止（不删数据）
docker compose down

# 停止并删除数据库卷（危险！仅在明确要清空时使用）
docker compose down -v
```

产品数据（数据库、生成的视频、备份）位于 `pgdata` 卷与 `./storage`、`./backups` 目录。

---

## 7. 常见报错排查

| 现象 | 常见原因 | 处理 |
|---|---|---|
| 打不开页面 / 502 | web 容器还没起来、迁移失败 | `docker compose logs -f web`，看 `alembic upgrade head` 是否报错 |
| 登录失败 | 未预置账号、邮箱或组织代码写错 | 确认 `PROVISION_ENABLED=true` 且日志出现 `owner account created`；或运行 `python scripts/provision_user.py` |
| 登录后马上退出 / 反复跳登录 | HTTP 下 Secure Cookie 不发送 | 配置 HTTPS 后再试 |
| 上传视频报 413 | 超过 `PROMPT_MAX_VIDEO_BYTES` 或 Nginx `client_max_body_size` | 减小文件，或同步调整两处上限 |
| 请求太频繁 429 | 触发全局/登录/提示词限流 | 稍后再试；生产多实例需改 Redis 共享限流 |
| 提示 Host 不合法 400 | `ALLOWED_HOSTS` 没写当前域名 | 修改 `.env.production` 后 `docker compose up -d --force-recreate web` |
| 数据库连不上 | Secret 密码与 `DATABASE_URL` 占位不一致 | 重新写入 `deploy/secrets/postgres_password.txt` 并重建 db 容器 |
| 视频质检失败 | ffmpeg 缺失或文件损坏 | 镜像已安装 ffmpeg；检查上传视频本身 |

---

## 8. 安全回滚

1. **配置回滚**：保留上一版 `.env.production` 副本；出错时恢复并 `docker compose up -d --force-recreate web`。
2. **代码回滚**：使用 Git 提交号回退，例如 `git revert <commit>` 或切回上一稳定 tag 后重建镜像。
3. **数据回滚**：用 `backups/*.sql` 恢复：

```bash
docker compose exec -T db psql -U "$POSTGRES_USER" "$POSTGRES_DB" < backups/backup_日期.sql
```

4. **禁止的回滚方式**：不要在未备份的情况下 `docker compose down -v`（会删除数据库卷）。

---

## 9. 从 Mock 切到真实能力的流程（需逐笔确认）

1. 负责人先确认官方文档、费率与账号权限；在 `.env.production` 填入 `ARK_API_KEY` 等服务端密钥（**不要发到聊天**）。
2. 先用一条测试任务走完：`估价 → 用户确认 → 冻结额度 → 提交 → 转存 → 对账`，确认费用与预期一致。
3. `PUBLISHER_MODE` 只有在明确指定已授权账号并确认后才可切换；默认永远 `mock`。
4. 任何真实调用前，都要确认用户额度账户有足够余额；系统不会自动充值。

---

## 10. 当前公网可测试什么

- 登录/退出、预算设置、提示词库分类搜索/收藏/套用、简单提示词扩写、参考视频抽帧分析（Mock）、任务列表、成片列表（空）、渠道账号配置、分发记录（空）。
- **还不能做**：真实 Ark 生成、真实平台发布、多 Worker 扩容、Redis 共享限流、支付充值。

上线后建议先让一位测试用户登录，跑通"词库套用 → 估价 → 确认 → Mock 生成 → 记录查看"闭环，再决定是否进入真实接口验收。
