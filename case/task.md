# 任务书｜《浔鹭水文汛期遥测平台》v3.4.0 灰度升级排障

> 类型：部署排障（复杂全栈）。语言：Go 1.24 + TypeScript（SvelteKit）。形态：多服务 Web 平台。领域：防汛水文遥测。
> 所有品牌、站点、遥测数值、告警、值班账号、事故单均为合成内容，不含任何真实站点、生产数据或有效凭据。

## 1. 背景

浔鹭水文中心运行《汛期遥测平台》，v3.3.2 是稳定基线：

- `edge`：Nginx 1.27，提供值班端静态资源并反代 `/api/` 到两个 API 副本；
- `api-a` / `api-b`：Go 1.24 + chi 的 API 双副本，负责登录会话、站点、遥测序列、告警列表、告警确认、快报归档与 SSE 推送；
- `ingest`：Go worker，消费 NATS JetStream `TELEMETRY` 的 `telemetry.raw`，写入遥测、按阈值规则生成/合并告警并投递通知作业；
- `notify`：Go worker，消费 JetStream `NOTIFY` 的 `notify.alert`，为每条告警按渠道写入通知记录（`sms`、`webhook`，均为合成渠道）；
- `postgres`：PostgreSQL 16（合成种子：42 个站点、90 天 1,088,724 条 5 分钟/整点遥测、180 条历史告警、9 个值班账号、4 条阈值规则、120 份历史快报、360 条历史通知）；
- `redis`：Redis 7.2，仅用于开放告警列表缓存；
- `nats`：NATS JetStream 2.11，承载遥测/通知作业与告警事件扇出；
- `web`：SvelteKit 值班端（构建后由 edge 托管）：登录、筛选、确认、快报只读、SSE 实时卡片与断线提示。

v3.4.0 是本次灰度版本，新增 `alerts.version` 确认版本列、`alert_ack_events` 审计表、`idx_telemetry_site_ts` 索引，确认接口升级为带版本的不可覆盖语义，Redis 缓存负载改为信封结构，通知 worker 做了“吞吐优化”，edge 反代与超时配置也被改动。

## 2. 故障现场（v3.4.0 叠加层）

`starter/v340` 与 `starter/deploy/nginx/nginx.v340.conf.template` 是本次待交付的 v3.4.0 代码，当前可一键复现以下问题：

1. **边缘静态上游**：edge 在启动时解析一次 `api-a`/`api-b` 地址，Pod 重建后继续打旧地址，滚动期间出现 502。
2. **无锁迁移竞态**：两个 API 副本同时冷启动时并发执行非幂等 DDL（新增 `alerts.version`、建表、建 1,088,724 行遥测上的索引），后到者报错退出并重启；迁移过程没有互斥，也没有可重入保护。
3. **来源校验与可信代理错配**：edge 用 `Host $proxy_host` 且不下发 `X-Forwarded-Host`/`X-Forwarded-Proto`；API 从转发头重建公开 Origin 并与 `PUBLIC_ORIGIN` 严格比较，导致经 edge 的登录、确认等写请求全部 403。同时 API 无条件信任任何对端发来的 `X-Forwarded-*`，直连 API 端口伪造转发头即可绕过来源校验。
4. **SSE 代理配置错误、读超时过短**：edge 对 `/api/stream` 设置了 `proxy_buffering on` 且 `proxy_read_timeout 5s`，长连接约 5 秒即被切断（本机 Nginx 1.27 实测小事件在缓冲开启时仍可到达，但短读超时会稳定断连；修复应同时关闭缓冲并显著延长读写超时）。
5. **Redis 告警缓存混版不兼容**：v3.4.0 与 v3.3.2 共用同一个缓存键 `xunlu:alerts:open:v1`，但 v3.4.0 负载改为 `{schema, generated_at, items}` 信封而 v3.3.2 仍是裸数组；混跑或回滚时对方读到不兼容负载直接 500。
6. **notify 先 ack 后落库**：worker 先 `Ack` 消息再延迟写入 `notifications`，在窗口内被 SIGKILL 时消息已确认、通知记录永久缺失。

值班端在 v3.4.0 下同样受影响：SSE 收不到告警事件、5 秒断连循环、告警确认按钮返回 403；值班大屏“空白/不刷新”。

## 3. 三轮值班反馈（原文见 `case/incidents.md`）

- **首轮（值班长）**：升级窗内登录时好时坏，告警无法确认，部分大屏空白，要求先止损。从干净 v3.3.2 按 `make upgrade` 到 v3.4.0 稳态；站点、遥测、告警确认、快报查询与旧版等价，在线写入不丢，已确认记录不改。
- **次轮（SRE）**：不接受停服单副本、不接受启动 sleep 绕过迁移、不接受延长超时或关闭来源校验。要求 4 vCPU/8GB 级别下 3 分钟内滚动重建与回滚演练 5xx=0、在途不丢；v3.4.0 与 v3.3.2 混跑可读写，Redis 按版本隔离且旧缓存不使任一方崩溃；反复 SIGKILL notify，每告警每渠道仅一条，已受理不丢；伪造外部 `X-Forwarded-*` 不得绕可信边界。
- **第三轮（值班长）**：代理重载或 API 重建时，大屏显式报断线并在恢复后续传，恢复后告警卡片不重不漏；首条新告警上屏 ≤2 秒、重连 ≤10 秒；键盘可达确认按钮，状态不只靠颜色；固定 Chromium 验证登录、筛选、确认、快报只读；50 路遥测写入与 20 路查询并发 3 分钟，稳态 API p95 ≤300ms、无未处理 JS 错误。

## 4. 交付目标

在 `starter/` 内修复 v3.4.0（以及必要的 v3.4.0 edge 配置），使：

- `make cold-up` 起 v3.3.2 基线并灌种子；`make baseline-smoke` 通过；
- `make upgrade` 滚动到 v3.4.0 后，全部 v3.4.0 功能可用（登录、站点、遥测、告警合并、确认不可覆盖、快报引用已确认版本、通知每告警每渠道一条、SSE 实时）；
- 双副本同时冷启动/重启（schema 为 v3.3.2 基线）时并发迁移安全：两个副本都健康、无迁移报错、零重启；
- v3.3.2 与 v3.4.0 混跑、回滚、重复 seed、重启均不丢数据，不出现 5xx；
- 通知 worker 被反复 SIGKILL 时，已落库的告警最终每条每渠道恰好一条通知记录；
- 值班大屏满足第三轮反馈；
- 不通过停服、单副本、删数据、放宽来源校验等规避方式“通过”。

**允许修改**：`starter/v340/**`、`starter/deploy/nginx/nginx.v340.conf.template`、`starter/compose.yml`（仅环境与健康检查，不得删副本或关校验）、`starter/web/**`（如需修前端）。
**不建议修改**：`starter/v332/**`（已发布旧版，验收会检查旧版等价回归）；`verifier/**` 与 `case/**` 视为只读题目资产。

## 5. 如何开始

环境要求：Docker Desktop（Linux 容器）+ Compose v2、Python 3.11（测试驱动，需要 httpx、playwright、nats-py、并已安装 Chromium）、`make`（Windows 下可用 Git 自带或 GNU make；不依赖 Unix shell）。

命令（在仓库根目录执行）：

```
make cold-up            # 构建并启动 v3.3.2 基线（首次含种子灌入，约 2 分钟）
make baseline-smoke     # 基线冒烟
make upgrade            # 滚动升级到 v3.4.0（当前会暴露故障）
make rollback           # 回滚到 v3.3.2
make apply-gold         # 应用参考解（用于对照，不是你的答案必须相同）
make restore-broken     # 恢复未修复的 v3.4.0 叠加层
make verify             # 独立 verifier 全套（需先应用参考解或你的修复）
make mutants            # 9 类坏修法 + 2 套等价正确实现验证
make pack-check         # 题目包完整性检查
make rights-gate        # 来源与授权检查
```

值班端入口：`http://xunlu.lvh.me:8080`（`lvh.me` 解析到本机回环，不需要改 hosts）。值班账号 `duty01`…`duty09`，合成演示口令 `duty-demo-2026`。

## 6. 验收方式

`verifier/verify.py` 只从外部行为判分：HTTP/SSE、数据库终态、容器健康/重启次数、固定 Chromium 交互与并发压测，不绑定补丁文本或具体实现方式。`case/rubric.md` 给出 60 条是/否检查项与证据落点；`verifier/variants/` 给出 9 类坏修法（必须失败）与 2 套机制不同的正确实现（必须通过）。

提示：修复不是“改大超时”或“加 sleep”，而是让双副本迁移可重入且互斥、让边缘动态解析上游并正确传递可信头、让 API 只在可信代理边界内采信转发头、让 SSE 不被缓冲且长连接可存活、让缓存键按版本隔离并自愈、让通知先落库后确认并可去重。