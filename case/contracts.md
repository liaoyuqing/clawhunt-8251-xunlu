# 契约｜API、数据、事件与交付语义

> 本文件是 v3.3.2 基线既有行为的书面化；v3.4.0 必须保持兼容并补齐新增语义。

## 1. 运行时拓扑

| 服务 | 镜像 | 说明 |
| --- | --- | --- |
| postgres | postgres:16-alpine | 库 `xunlu`，用户 `xunlu`，容器网络内 trust 认证（演示用，无口令） |
| redis | redis:7.2-alpine | 仅告警开放列表缓存 |
| nats | nats:2.11-alpine | 开启 JetStream，流 `TELEMETRY`（`telemetry.raw`）、`NOTIFY`（`notify.alert`） |
| api-a / api-b | xunlu-api:${XUNLU_PROFILE} | 同一镜像双副本，分别发布本机端口 18081/18082 仅用于诊断 |
| ingest | xunlu-ingest:${XUNLU_PROFILE} | durable 消费者 `ingest-worker` |
| notify | xunlu-notify:${XUNLU_PROFILE} | durable 消费者 `notify-worker` |
| edge | xunlu-edge:${XUNLU_PROFILE} | Nginx 1.27，静态值班端 + `/api/` 反代，发布 8080 |
| sim | xunlu-sim:local | 合成信号注入器（`publish`/`load`/`hold`） |

公开入口（Origin）：`http://xunlu.lvh.me:8080`（由 `PUBLIC_ORIGIN` 注入）。内部 API 端口经 `api-a.lvh.me` / `api-b.lvh.me` 访问，仅作诊断与安全反例测试。

## 2. HTTP 契约

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 存活探针，返回 `{status, version}`（version 为 `v332` 或 `v340`） |
| GET | `/readyz` | 就绪探针：DB 可用且当前版本迁移标记已写入，否则 503 |
| POST | `/api/login` | body `{username,password}`；校验 Origin；成功下发 HttpOnly Cookie `xunlu_session`，返回用户信息 |
| POST | `/api/logout` | 校验 Origin；清 Cookie |
| GET | `/api/me` | 当前会话用户 |
| GET | `/api/sites` | 42 个站点与最新水位/雨量 |
| GET | `/api/sites/{id}/telemetry?metric=&hours=` | 返回 `{site_id, metric, anchor, points:[{ts,value}]}`，以该站该指标最新时间为锚点，最多 600 点抽样 |
| GET | `/api/alerts?status=open\|acked\|all&site_id=&nocache=1` | 告警列表（含站点、规则、版本、确认信息），`status=open` 且未过滤站点时走 Redis 缓存 |
| POST | `/api/alerts/{id}/ack` | 确认告警；body 可带 `version`；不可覆盖已确认告警（409 `already_acked`）；版本不匹配 409 `version_conflict`；同事务写快报 |
| GET | `/api/bulletins`、`GET /api/bulletins/{id}` | 快报归档（只读），含 `alert_version` 与快照 `body` |
| GET | `/api/stream` | SSE：首帧 `retry`、`event: hello`；之后 `event: alert` 推送 `{type, alert}`；空闲每 15 秒 `: keep-alive` |

除 `/healthz`、`/readyz`、`/api/login` 外，所有 `/api/*` 需要有效会话 Cookie。所有写方法（POST）必须通过 Origin 校验：请求 `Origin` 必须等于部署的公开 Origin，否则 403 `origin_rejected`。

### 2.1 来源校验与可信代理边界（v3.4.0 新增）

- API 依据 `Host` 与（仅当对端是 edge 时）`X-Forwarded-Host`/`X-Forwarded-Proto` 重建请求公开 Origin，要求同时等于 `Origin` 和 `PUBLIC_ORIGIN`。
- edge 必须下发 `Host: $http_host`、`X-Forwarded-Host: $http_host`、`X-Forwarded-Proto: $scheme`、`X-Forwarded-For`。
- API 只可采信来自 edge 的转发头（可通过解析服务名 `edge` 的地址或等价方式判定）；直连 API 端口的请求所带 `X-Forwarded-*` 必须被忽略。

## 3. 数据契约（PostgreSQL）

v3.3.2 表：`schema_migrations(version)`、`duty_users`、`sites`、`rules`、`telemetry`、`alerts`、`bulletins`、`notifications`。

v3.4.0 增量（必须向后兼容）：

- `alerts.version integer NOT NULL DEFAULT 1`（非空表上新增，必须有默认值，旧版 INSERT 不受影响）；
- `alert_ack_events(id, alert_id, actor, action, version, created_at)`；
- `idx_telemetry_site_ts ON telemetry(site_id, ts DESC)`；
- `schema_migrations` 恰好一条 `'3.4.0'`。

关键唯一约束/索引：`telemetry(site_id, metric, ts)` 唯一；`notifications(alert_id, channel)` 唯一；`sites.id`/`rules.id` 主键。

种子数据（`starter/deploy/db/002-seed.sql`，幂等）：42 站点、9 值班账号（`duty01`…`duty09`，合成演示口令 `duty-demo-2026`）、4 规则、1,088,724 条遥测（`source='seed'`，90 天 × 42 站 × 2 指标 × 10 分钟步长，含首尾锚点）、180 标注历史告警（id ≤ 180，120 已确认 + 60 未确认）、120 份快报、360 条历史通知。

## 4. 业务规则

1. **阈值告警**：`value >= threshold` 的每条规则均触发；规则见种子（降雨 30/50、水位 12.5/15，severity 为中文 `橙色预警`/`红色预警`）。
2. **30 分钟合并**：同站点、同规则、`raised_at` 在本次事件时间前 30 分钟内的告警合并：未确认告警 `occurrences+1`、`last_seen`/`value`/`message` 更新，v3.4.0 同时 `version+1`，不发新通知、不产生新行；已确认告警保持不变（确认不可覆盖），合并窗内也不新建告警；超过合窗后新建告警。
3. **快报引用已确认版本**：确认事务内写入 `bulletins`，`alert_version` 等于确认后的告警版本（v3.3.2 恒为 1；v3.4.0 为 `version+1`），`body` 为确认时快照；后续合并/事件不得改动已写快报。
4. **通知**：每条新建告警对 `sms`、`webhook` 两个合成渠道各产生恰好一条 `notifications` 行（`UNIQUE(alert_id, channel)` 兜底）；合并/确认不新增通知作业。

## 5. JetStream 与缓存契约

- `TELEMETRY`/`telemetry.raw`：消息体 `{site_id, metric, value, ts, source}`；`ingest-worker` 显式 ack，重复投递由遥测唯一键幂等吸收；处理成功后才 ack。
- `NOTIFY`/`notify.alert`：消息体 `{alert_id, channels, site_code, rule_code, severity}`；`notify-worker` 必须“先写库（含唯一冲突去重）后 ack”，收到 SIGKILL 时只允许重投，不允许丢失。
- `alerts.events`（core NATS）：`{type: alert.created|alert.updated|alert.acked, alert:{...}}`，供 API 的 SSE 扇出。
- Redis 缓存：v3.3.2 键 `xunlu:alerts:open:v1`（裸数组）；v3.4.0 必须使用隔离键（如 `xunlu:alerts:open:v340`）或等价互不干扰方案，且对损坏负载可自愈（删除并回源 DB），不得 500。

## 6. 值班端契约（SvelteKit，构建产物由 edge 托管）

- 登录页：`#username`、`#password`、`#login-btn`；错误提示 `[data-testid=login-error]` 可见文本。
- 连接横幅 `[data-testid=conn-banner]`：在线 `实时连接正常`、断开 `连接中断，正在自动重连…`、恢复后短暂 `已重连，已重新同步告警` 再回到在线。
- 告警卡片 `[data-testid=alert-card]`：`data-alert-id`、`data-status`、`data-severity`；等级以中文文本徽标呈现（非仅颜色）；状态文本 `未确认`/`已确认`；确认按钮 `[data-testid=ack-btn]` 可键盘聚焦并 Enter 触发；已确认显示 `[data-testid=acked-meta]`（含确认人）。
- 筛选：`#filter-status`（open/acked/all）、`#filter-severity`（all/橙色预警/红色预警）、`#filter-site`。
- 快报区 `[data-testid=bulletin-panel]` 只读（无可编辑控件）；条目 `[data-testid=bulletin-item]` 带 `data-alert-version`，文本含快照版本 `v{n}`。
- SSE：`EventSource('/api/stream')`，服务端先注册 `alerts.events` 订阅并 `Flush`，再下发 `retry: 1500` 与 `event: hello`（避免事件丢失竞态）；`onerror` 切换为断线文本；`onopen`（非首次）重新拉取 `GET /api/alerts?status=all&nocache=1` 与快报并按 `id` 去重合并；页面级未捕获异常为 0。