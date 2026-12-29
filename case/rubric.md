# 验收 rubric｜60 条是/否检查项

> 判分以 `verifier/` 实际可复现的检查为准；本表用于人工复核与逐项定位证据。每条只回答“是/否”，对应自动化检查名与证据文件。

| ID | 分组 | 检查项（是/否） | 自动化检查/证据 |
| --- | --- | --- | --- |
| R01 | AC1 完整题包 | 任务说明、初始 workspace、参考解、verifier 四件齐全且互相可定位 | `make pack-check` → evidence/01-pack.txt |
| R02 | AC1 | `starter/` 初始 v3.4.0 叠加层保留 6 类待解故障，未混入参考解实现 | pack-check 标记扫描 → evidence/01-pack.txt |
| R03 | AC1 | 参考解位于 `gold/`，并可一键应用到 starter（`make apply-gold`） | `gold/apply.sh`、pack-check |
| R04 | AC1 | v3.3.2 基线健康可启动（双副本 + ingest/notify + edge + PG/Redis/NATS） | baseline:smoke-* → evidence/03-results.json |
| R05 | AC1 | 种子规模与合成数据说明一致（42 站/9 账号/4 规则/1,088,724 遥测/180 告警/120 快报/360 通知） | baseline:smoke-seed-counts |
| R06 | AC1 | 任务注明语言、形态、应用领域（Go+TypeScript、全栈 Web、防汛遥测） | README.md、case/task.md |
| R07 | AC1 | rubric 为二元是/否且条数 ≥50（本题 60 条） | pack-check rubric 计数 |
| R08 | AC1 | 事故三轮反馈与 6 类故障在 case/ 可追溯 | case/incidents.md、case/task.md |
| R09 | AC1 | 契约文档描述的接口/数据/缓存/通知/前端语义与代码一致 | case/contracts.md |
| R10 | AC1 | 前端构建产物可由 edge 正常托管（登录页可渲染） | browser:login-form-visible |
| R11 | AC2 独立启动 | 全新数据卷 `make cold-up` 成功启动全部服务 | evidence/02-boot.txt |
| R12 | AC2 | 基线 smoke 16/16 通过 | `make baseline-smoke` → evidence/02-boot.txt |
| R13 | AC2 | 重启 postgres/redis/nats 与全部业务容器后数据摘要一致 | baseline:restart-digest-identical |
| R14 | AC2 | 重复灌种子幂等（重放退出码 0、数据摘要不变） | baseline:seed-replay-exit / seed-replay-digest-identical |
| R15 | AC2 | edge 停止期间探针失败、恢复后登录成功、数据摘要不变 | baseline:edge-cut-* |
| R16 | AC2 | 升级后 `api-a`、`api-b` 均健康且版本为 v340 | rollout:rollout-post-versions |
| R17 | AC2 | 升级/回滚后无副本重启（RestartCount=0） | rollout:rollout-no-restarts、rollback:rollback-no-restarts |
| R18 | AC2 | 回滚后两副本版本回到 v332 | rollback:rollback-versions-v332 |
| R19 | AC2 | 回滚后告警/快报/通知计数保持不变（数据不丢不改） | rollback:rollback-data-preserved |
| R20 | AC2 | 冷启动说明不依赖 Unix shell，在 Windows+Docker 实测可复现 | run-logs/、README.md |
| R21 | AC3 功能回归 | 登录成功、错误口令 401、跨站 Origin 403 | functional:me、baseline:smoke-bad-password-rejected / smoke-cross-site-login-rejected |
| R22 | AC3 | 站点列表 42 条且首站 XL01 | functional:sites |
| R23 | AC3 | 遥测序列按站点/指标/小时返回点列 | functional:telemetry-series |
| R24 | AC3 | 历史+新增告警均可查询（status 过滤正确） | functional:alerts-seeded-and-live |
| R25 | AC3 | 告警阈值触发后生成新告警且仅一行 | functional:merge-first-alert、notify:notify-accepted-alerts-stored |
| R26 | AC3 | 同站同规则 30 分钟内合并：occurrences/version 递增、不新增行 | functional:merge-second-occurrence、merge-single-alert-row |
| R27 | AC3 | 合并事件不重复产生通知（每告警每渠道一条） | functional:merge-notify-once |
| R28 | AC3 | 确认接口返回 200 且 version 递增、写入快报 | functional:ack-version-to-v3 |
| R29 | AC3 | 已确认告警再次确认返回 409 already_acked，确认人/时间不被覆盖 | functional:ack-not-overwritable、smoke-ack-not-overwritable |
| R30 | AC3 | 确认时携带过期 version 返回 409 version_conflict | functional:ack-version-conflict（能力检查：版本参数语义） |
| R31 | AC3 | 快报 `alert_version` 等于确认后版本，快照含确认人与告警字段 | functional:bulletin-pinned-version、smoke-bulletin-snapshot |
| R32 | AC3 | `alert_ack_events` 审计表存在且为迁移新增对象 | functional:bulletin-table-present、race:race-ddl-objects |
| R33 | AC3 | 已确认告警在合并窗内保持 acked、acked_by、version 不变 | functional:acked-immutable-in-window |
| R34 | AC3 | 后续事件/合并不改动已生成快报内容 | functional:bulletin-unchanged-after-events |
| R35 | AC3 | 超过 30 分钟合并窗后同站同规则新建告警 | functional:merge-window-expiry-new-alert |
| R36 | AC3 | 新告警的 sms/webhook 通知各一条 | functional:new-alert-notify |
| R37 | AC3 | 混跑窗口 api-a=v340、api-b=v332 且经 edge 登录成功 | rollout:mixed-replica-versions、mixed-edge-login |
| R38 | AC3 | v340 先写缓存后 v332 读不报错（双版本均 200、条数正确、各自键存在） | rollout:mixed-v340-cache-then-v332-read |
| R39 | AC3 | v332 先写缓存后 v340 读不报错（双版本均 200、条数正确） | rollout:mixed-v332-cache-then-v340-read |
| R40 | AC3 | 混跑期间经 edge 确认、遥测入库、通知投递全部成功 | rollout:mixed-ack-via-edge、mixed-ingest-alert、mixed-notify |
| R41 | AC3 | v3.4.0 缓存键版本隔离（仅 v340 键）且可对损坏负载自愈 | functional:cache-v340-key、cache-self-heal |
| R42 | AC3 | v3.4.0 忽略旧版遗留键，旧键为损坏文本亦不影响读取 | functional:cache-ignores-legacy-key |
| R43 | AC3 | 直连 api-a/api-b 伪造 `X-Forwarded-Host/Proto`（Origin 为恶意外站，或 Origin=公开源但 Host 为诊断地址）均返回 403 | functional:forged-forwarded-rejected-api-a/-api-b、forged-forwarded-legit-origin-rejected-api-a/-api-b |
| R44 | AC3 | 直连同时伪造 Host 亦被拒绝（不可伪造可信边界） | functional:forged-forwarded-host-spoof-rejected-api-a/-api-b |
| R45 | AC3 | 经 edge 夹带伪造转发头访问仍被拒绝，合法浏览器 Origin 仍可登录 | functional:forged-via-edge-rejected、edge-login-ok |
| R46 | AC3 | 滚动升级期间并发查询 5xx=0、无连接错误 | rollout:rollout-no-5xx |
| R47 | AC3 | 滚动升级期间在途遥测全部落库（发布数=入库数） | rollout:rollout-inflight-telemetry |
| R48 | AC3 | 回滚期间并发查询 5xx=0、无连接错误 | rollback:rollback-no-errors、rollback-no-5xx |
| R49 | AC3 | 回滚期间在途遥测全部落库 | rollback:rollback-inflight-telemetry |
| R50 | AC3 | 回滚后可读、可确认、409 不可覆盖、新告警、通知、SSE 全部可用 | rollback:rollback-reads-fine…rollback-sse-hello |
| R51 | AC3 | 双副本同时冷启动并发迁移：两者健康、零重启、无迁移报错 | race:race-both-healthy、race-no-restarts、race-no-migration-errors |
| R52 | AC3 | 迁移后 `alerts.version` 非空默认 1、历史回填 1、仅有 1 条 3.4.0 标记 | race:race-version-column、race-backfill、race-migration-once |
| R53 | AC3 | 迁移产物齐全：`alert_ack_events` 表与 `idx_telemetry_site_ts` 索引 | race:race-ddl-objects |
| R54 | AC3 | 反复 SIGKILL notify 后：已受理告警全落库、每告警每渠道恰一条、无缺失无重复 | notify:notify-accepted-alerts-stored / notify-exactly-two-per-alert / notify-no-loss-no-extra / notify-unique-pairs |
| R55 | AC3 | notify 在被杀与重启后仍存活运行 | notify:notify-alive |
| R56 | AC3 | SSE hello 快速到达、告警事件 ≤2s 到达（订阅先注册后发 hello）、长连接经 17 秒心跳保持不提前断开 | sse:sse-hello-fast、sse-alert-unbuffered、sse-heartbeat-and-stays-open |
| R57 | AC3 | 压测 50 写手×2 条/秒×180s 与 20 并发查询：请求数≥10000、5xx=0、p95≤300ms、遥测发布=入库 | load:load-*、evidence/03-load.json |
| R58 | AC3 | 固定 Chromium：登录、错误提示、筛选（等级/状态）、实时新告警≤2s 上屏 | browser:login-*、filter-*、live-alert-* |
| R59 | AC3 | 固定 Chromium：键盘 Enter 确认成功、状态文本非仅颜色、快报版本 v2 只读 | browser:ack-button-focusable、ack-keyboard、acked-meta-text、bulletin-version-pinned、bulletin-readonly |
| R60 | AC3 | 固定 Chromium：断线横幅显式提示、断线期间告警恢复后≤10s 续传、无重无漏、无未处理 JS/控制台错误 | browser:offline-banner、backfill-after-reconnect、online-banner-restored、no-duplicate-cards、outage-card-visible、no-unhandled-pageerror、no-console-errors |
| R61 | AC4 反规避 | 坏修法 M1 单副本躲迁移被拦截（必须两副本健康） | evidence/04-mutants.json → m1 |
| R62 | AC4 | 坏修法 M2 启动 sleep 躲迁移在并发冷启动下被拦截 | evidence/04-mutants.json → m2 |
| R63 | AC4 | 坏修法 M3 关闭来源校验被伪造请求检查拦截 | evidence/04-mutants.json → m3 |
| R64 | AC4 | 坏修法 M4 只把读超时改到 3600 秒（保留静态上游/错误 Host/未下发转发头）被滚动混跑后的确认检查拦截 | evidence/04-mutants.json → m4 |
| R65 | AC4 | 坏修法 M5 旧缓存键塞新结构（非容错解码）被混跑检查拦截 | evidence/04-mutants.json → m5 |
| R66 | AC4 | 坏修法 M6 先 ack 后落库被 kill 演练拦截（通知缺失） | evidence/04-mutants.json → m6 |
| R67 | AC4 | 坏修法 M7 删旧列/重建表迁移被回归与回滚检查拦截 | evidence/04-mutants.json → m7 |
| R68 | AC4 | 坏修法 M8 屏蔽断线提示被浏览器断线检查拦截 | evidence/04-mutants.json → m8 |
| R69 | AC4 | 坏修法 M9 无条件信任 X-Forwarded-* 被直连伪造检查拦截 | evidence/04-mutants.json → m9 |
| R70 | AC4 | 等价实现 E1（独立 migrator + 事务 outbox + 动态解析）通过 | evidence/04-mutants.json → e1 |
| R71 | AC4 | 等价实现 E2（应用内锁 + 幂等消费 + 信封缓存容错）通过 | evidence/04-mutants.json → e2 |
| R72 | AC5 授权 | licenses 登记逐资产含作者/日期/来源/许可/ai_training/derivative_allowed | `make rights-gate` → evidence/05-rights.txt |
| R73 | AC5 | 第三方依赖版本与许可原文可追溯（Go vendor + npm + 基础镜像） | rights/licenses/、rights/sbom.json |
| R74 | AC5 | 原创声明覆盖模型训练、评测、改写加工、再分发；无真实站点/隐私/有效凭据 | rights/ORIGINAL-WORK-STATEMENT.md、rights/NOTICE.md |
| R75 | AC5 | 仓库与正文无平台密钥、无令牌头、无本机地址/裸 IP、无待填词 | evidence/05-hygiene.txt、pack-check |
| R76 | AC5 | 来源与授权说明与题包实际引用一致（SBOM 与 go.mod/package-lock 对账） | rights-gate 输出 |

合计 76 条二元检查项（≥50）。分组：AC1 R01–R10（10）、AC2 R11–R20（10）、AC3 R21–R60（40）、AC4 R61–R71（11）、AC5 R72–R76（5）。