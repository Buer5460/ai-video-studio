# 免费公网域名与整套部署方案调研（2026-12-04）

> 核对方式：2026-12-04 联网检索官方文档与 2026 年评测文章。结论按"能不能真正跑本项目的 FastAPI + PostgreSQL + ffmpeg + 登录会话"筛选。

## 0. 先纠正一个概念

**域名本身不是开源软件**，没有"开源域名"这个类别。能免费拿到的是两类东西：

1. **免费动态 DNS / 子域名服务**：把名字免费指到你的服务器 IP。
2. **开源 DNS / 反向代理软件**：可以自己免费搭（如 Caddy、Nginx、DuckDNS 客户端）。

真正永久免费的顶级域名注册早已基本消失（Freenom 的 .tk/.ml 等已停止免费发放）。**想长期稳定，一个正经域名约 1 美元/月**；但用免费子域名做验证和试用完全可行。

---

## 1. 免费"域名"候选对比

| 服务 | 免费内容 | 是否需注册 | 适配本项目 | 主要限制 |
|---|---|---|---|---|
| **DuckDNS** | `你的名字.duckdns.org` 免费子域 + 动态更新 API | 需账号（免信用卡） | ✅ 推荐（配合 Caddy 自动 HTTPS） | 域名不是自有品牌；依赖免费服务 |
| **No-IP** | 1 个免费主机名（如 `.ddns.net`）+ DUC 客户端 | 需账号（免信用卡） | ✅ 可用 | 免费计划仅 1 个主机名；需定期确认账号活跃 |
| **Dynu / FreeDNS(afraid.org)** | 多个免费三级域名 + 动态更新 | 需账号 | ✅ 可用 | 界面较老，功能取舍不同 |
| **nip.io / sslip.io** | `app.1.2.3.4.nip.io` 直接解析到 IP，**无需账号** | 不需要 | ⚠️ 仅测试 | 官方明确说不适合生产；任何人都可造同名指向任意 IP，**不要用它承载登录 Cookie / 会话**；不支持通配符证书 |
| **Cloudflare DNS** | 免费权威 DNS + 免费证书/代理 | 需**已有域名** | ✅ 有域名时最佳 | 不免费送域名 |

**选择建议**：
- 验证阶段：`DuckDNS`（免费、稳定、可被 Caddy 自动签证书）。
- 只是临时预览：`nip.io` 最快，但**不要在上面做登录**。
- 正式产品：买个便宜域名 + Cloudflare，~1 美元/月。

---

## 2. 免费服务器 / 托管对比（针对本项目）

| 方案 | 免费额度 | 是否够跑本项目 | 致命限制 |
|---|---|---|---|
| **Oracle Cloud Always Free（推荐）** | ARM Ampere A1：官方当前为 **2 OCPU + 12GB 内存**（旧文章写 4/24 已过时），200GB 块存储，2 台 AMD 微型机 | ✅ 完全够：Docker Compose + PostgreSQL + ffmpeg + Caddy | 热门区域常 `Out of host capacity`，需换可用域/区域多试；7 天低利用率可能被回收；需信用卡验证但不扣费 |
| **Render Free** | 750 实例小时/月，512MB/0.1CPU，免费 Postgres | ⚠️ 仅演示 | 15 分钟无流量休眠、唤醒约 1 分钟；**无持久磁盘**（视频文件重启即丢）；免费 Postgres **30 天过期**；官方写明不适合生产 |
| **Railway** | 30 天 $5 试用，之后 $1/月额度 | ⚠️ 短期 | 额度用完即停；免费无自定义域名 |
| **Koyeb** | 1 个免费 Web 服务 | ⚠️ 受限 | 2026 年起需信用卡 $29 预授权；免费无 Worker/卷 |
| **Fly.io** | 2024-10 起无免费层 | ❌ | 试用 7 天后停止 |
| **Google Cloud Run** | 每月免费额度 | ⚠️ 改造成本高 | 无持久磁盘、需容器化+冷启动，不适合 ffmpeg 长任务 |

**结论**：唯一能"永久免费且完整运行本项目"的是 **Oracle Always Free ARM VM**。Render 等只适合临时演示，且视频文件会丢。

---

## 3. 推荐整套开源免费组合

```text
Oracle Cloud Always Free ARM VM (Ubuntu 24.04 ARM, 2 OCPU/12GB)
  └─ Docker Engine + Compose（本项目的 docker-compose.free.yml）
       ├─ web:      FastAPI + 三步工作台（非 root，自动迁移）
       ├─ db:       PostgreSQL 16（数据卷持久化）
       └─ caddy:    开源反向代理，自动 HTTP→HTTPS（Let's Encrypt）
  └─ DuckDNS 免费子域名 + 定时更新脚本（动态公网 IP）
  └─ 可选 Cloudflare：DNS 托管 / WAF / 隐藏源站 IP
```

全链路都是开源软件：Docker、PostgreSQL、Caddy、Nginx（备用）、FastAPI、Python。

---

## 4. 安全边界（沿用项目铁律）

- 免费方案上线后依然是 `ARK_MODE=mock`、`PROMPT_*=mock`、`PUBLISHER_MODE=mock`。
- 不自动充值、不切 live、不发布到真实社交账号。
- 密钥只通过服务端环境变量/Docker Secret 注入；`.env.free`、`deploy/secrets/`、`deploy/free/` 中被 Git 忽略。
- 用 DuckDNS 而非 nip.io 承载登录，因为 nip.io 的主机名可被任意人伪造指向，不适合 Cookie/会话作用域。

---

## 5. 已知坑（务必看）

1. Oracle ARM 免费容量紧张：创建实例报 `Out of host capacity` 时换 Availability Domain / 区域，或隔几天重试。
2. Oracle 会回收"7 天内 CPU/网络/内存均低于 20%"的空闲实例——部署后保持轻量访问即可。
3. 免费 DuckDNS 域名不是你的资产；产品化时换成自有域名 + Cloudflare。
4. Caddy 自动证书需要 80/443 端口对公网开放，且 DNS 已解析到机器。
5. 免费层不等于生产 SLA：务必按 `docs/DEPLOYMENT.md` 做数据库备份。
