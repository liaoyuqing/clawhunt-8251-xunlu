# 题包｜《浔鹭水文汛期遥测平台》v3.4.0 灰度升级排障

ClawHunt 订单 8251 交付（Silverpine）。**语言**：Go 1.24 + TypeScript（SvelteKit）；**形态**：多服务 Web 平台 + 独立 verifier；**领域**：防汛水文遥测（值班告警与快报）。

> 题目是“给定健康基线 v3.3.2 与带 6 类故障的 v3.4.0 叠加层，修复部署排障问题，使滚动、混跑、回滚与重启不丢已确认告警”。全部品牌、站点、遥测、告警、快报、账号与事故单均为合成内容。

## 目录结构

| 路径 | 内容 |
| --- | --- |
| [case/task.md](case/task.md) | 任务书（背景、6 类故障、三轮反馈、目标与约束、如何开始） |
| [case/incidents.md](case/incidents.md) | 6 份事故单与三轮值班反馈原文（合成） |
| [case/contracts.md](case/contracts.md) | API/DB/JetStream/Redis/前端契约 |
| [case/rubric.md](case/rubric.md) | 76 条二元（是/否）验收 rubric 与自动检查/证据定位 |
| [starter/](starter/) | 初始 workspace：v3.3.2 健康基线 + v3.4.0 故障叠加层（当前未修复） |
| [gold/](gold/) | 参考解（5 个独立文件，`make apply-gold` 应用） |
| [broken/](broken/) | 未修复的 v3.4.0 叠加层原始文件（`make restore-broken` 恢复） |
| [verifier/](verifier/) | 独立 verifier：HTTP/SSE/容器/DB/浏览器/压测 + 9 类坏修法 + 2 套等价实现 |
| [rights/](rights/) | 资产登记、原创声明、第三方许可原文、SBOM、NOTICE |
| [evidence/](evidence/) | 真实实测证据（结果 JSON、压测、浏览器截图与状态日志、变体日志） |
| [run-logs/](run-logs/) | 干净克隆复跑与最终实测原始日志 |

starter 内部：`v332/`（旧版，健康基线）、`v340/`（本次待修复版本）、`web/`（SvelteKit 值班端）、`deploy/`（Dockerfile、Nginx 双版本模板、DB schema 与种子、rollout 辅助）、`tools/sim/`（合成信号注入器）、`scripts/release.py`（纯 Python 生命周期命令）、`compose.yml`。

## 环境与依赖

已验证宿主环境（见 [evidence/02-env.txt](evidence/02-env.txt)）：Windows、Docker Desktop 29.10.1（Linux 容器）、Python 3.11.9（httpx 0.28.1、playwright、nats-py 2.x）、Playwright 自带 Chromium、`make`（GNU Make 或 Git 自带；命令不依赖 Unix shell）。

容器镜像（固定标签，首次启动需联网拉取）：`postgres:16-alpine`、`redis:7.2-alpine`、`nats:2.11-alpine`、`nginx:1.27-alpine`（实际 1.27.5）、`golang:1.24-alpine`、`node:22-alpine`、`alpine:3.20`。Go 依赖已 vendor，npm 依赖由 `starter/web/package-lock.json` 锁定并在镜像构建阶段 `npm ci`。

访问入口使用 `lvh.me` 子域（本机回环解析）：`http://xunlu.lvh.me:8080`（edge）、`api-a.lvh.me:18081`、`api-b.lvh.me:18082`、`nats.lvh.me:14222`。无需改 hosts；解析只用于把域名指向本机端口，不访问外网业务系统。

合成值班账号：`duty01`…`duty09`，演示口令 `duty-demo-2026`（仅合成演示，不是任何真实系统凭据）。数据库采用容器网络内 trust 认证，仓库不含任何平台密钥、令牌或真实口令。

## 快速开始（在仓库根目录）

```
make cold-up            # 启动 v3.3.2 基线并灌种子（首次约 90-180 秒，之后约 20 秒）
make baseline-smoke     # 16 项基线冒烟，预期输出 BASELINE_SMOKE OK (16/16)
make upgrade            # 滚动到 v3.4.0（当前 starter 未修复：会暴露故障）
make apply-gold         # 应用参考解到 starter（对照或自测参考解时）
make upgrade            # 重新滚动到修复后的 v3.4.0
make verify             # verifier 九套件（约 15 分钟，含 180 秒压测）
make rollback           # 回滚 v3.3.2
make restore-broken     # 恢复 starter 为未修复状态
make mutants            # 9 个坏修法必须被拦 + 2 套等价实现必须通过（约 30-45 分钟）
make pack-check         # -> PACK_OK
make rights-gate        # -> RIGHTS_OK
```

说明：`make verify` 需要当前 starter 是“修复后”的候选（参考解用 `make apply-gold`）。交付仓库中 starter 保持未修复状态（题目初始态），本地实测结果来自应用参考解后的运行，日志见 [run-logs/](run-logs/)。

## 判分方式

`verifier/verify.py` 的九套件：

- `baseline`：重启/重放种子/停边恢复后的数据摘要一致、smoke 16 项；
- `rollout`：并发查询与遥测写入下滚动升级（api-a → 混跑检查 → api-b → ingest/notify → edge reload），5xx=0、零重启、在途遥测全部入库；
- `functional`：30 分钟合并、确认不可覆盖与版本 409、快报引用已确认版本且不变、通知每告警每渠道一条、缓存版本隔离与自愈、伪造 `X-Forwarded-*` 拒绝；
- `race`：把 schema 重置到 v3.3.2 后同时强建两副本，要求两者健康、零重启、无迁移报错、产物齐全、只有一条 3.4.0 标记；
- `notify`：反复 SIGKILL/start notify 期间发布 8 条新告警，最终每条每渠道恰一条通知；
- `sse`：经 edge 的 SSE hello 快、告警事件 ≤2 秒、心跳长连接不断；
- `browser`：固定 Chromium 登录/筛选/键盘确认/快报只读/实时上屏/停边断线提示与 ≤10 秒续传/无重复/无 JS 与控制台错误；
- `load`：50 写手 × 2 条/秒 × 180 秒 + 20 并发查询，要求请求 ≥10000、5xx=0、p95 ≤300ms、遥测发布=入库；
- `rollback`：带载回滚到 v3.3.2，要求无 5xx、数据不丢、读/确认/409/新告警/通知/SSE 均可用。

`verifier/variant_runner.py` 在系统临时目录复制仓库、用独立 compose 项目名与端口逐个运行变体，不触碰主栈：9 个 mutant 必须触发对应检查失败（KILLED），2 个等价实现必须全过（PASSED），输出 `MUTANTS_KILLED 9/9; EQUIVALENTS_PASS 2/2`。

## 验收标准对照

| AC | 产物与证据 |
| --- | --- |
| AC1 一道完整的题 | 本 README、[case/task.md](case/task.md)、starter、[gold/](gold/)、verifier、[case/rubric.md](case/rubric.md)（76 条）；`make pack-check` → [evidence/01-pack.txt](evidence/01-pack.txt) |
| AC2 独立启动稳定复现 | `make cold-up` → [evidence/02-boot.txt](evidence/02-boot.txt)；基线重启/种子重放/停边恢复摘要一致 → [evidence/03-results.json](evidence/03-results.json) 的 baseline 套件 |
| AC3 独立 verifier | [verifier/verify.py](verifier/verify.py) 九套件；实测 104/104 通过 → [evidence/03-results.json](evidence/03-results.json)、压测 [evidence/03-load.json](evidence/03-load.json)、浏览器截图与 [evidence/ac-states.log](evidence/ac-states.log) |
| AC4 反规避 | `make mutants`：9 类坏修法全部被拦、2 套机制不同的等价实现全部通过 → [evidence/04-mutants.json](evidence/04-mutants.json)、逐变体日志 [evidence/variant-logs/](evidence/variant-logs/) |
| AC5 来源与授权 | [rights/register.csv](rights/register.csv)、[rights/ORIGINAL-WORK-STATEMENT.md](rights/ORIGINAL-WORK-STATEMENT.md)、[rights/NOTICE.md](rights/NOTICE.md)、[rights/THIRD-PARTY-NOTICES.md](rights/THIRD-PARTY-NOTICES.md)、[rights/sbom.json](rights/sbom.json)、[rights/licenses/](rights/licenses/)；`make rights-gate` → [evidence/05-rights.txt](evidence/05-rights.txt) 与 [evidence/05-hygiene.txt](evidence/05-hygiene.txt) |

## 已知边界与如实差异

- 本单实际制作周期约 3 天（截止 2026-12-31T10:00:23Z），与投标承诺的 15 天不同；范围按 AC 与提案承诺交付，未包含真实水文站接入、值守硬件、云上运维、原生端或商业件。
- 实测在 Windows 11 + Docker Desktop（Linux 容器）上完成，未在 Linux 原生主机或受限 4 vCPU/8GB 配额下单独测量；压测 p95/5xx 为实测值（见 [evidence/03-load.json](evidence/03-load.json)），资源上限声明以该环境为准。
- `sms` 与 `webhook` 渠道为合成投递：worker 写入 `notifications` 表（每告警每渠道唯一），不调用真实短信/邮件/HTTP 外发服务。
- 使用 `lvh.me` 通配子域解析到本机回环；若运行环境无外网 DNS，需在本地 DNS/hosts 将 `*.lvh.me` 指向本机（README 不写裸地址，故不提供具体记录值）。
- `edge` 的零停机切换依赖 Nginx 1.27.3+ 的 upstream `resolve` 能力（1.27-alpine 实测 1.27.5）；Docker 嵌入式 DNS 由容器内 entrypoint 从 `/etc/resolv.conf` 读取，仓库不硬编码地址。
- 等价实现 E1/E2 的边缘配置与 gold 采用同一类动态解析方案（差异集中在迁移、通知投递与缓存内部机制）；E1/E2 的压测仅跑 30 秒用于功能/性能冒烟，完整 180 秒压测只在 gold 上执行。
- `verifier` 不校验补丁文本或具体实现方式；`case/rubric.md` 是结构化人工复核表，最终判定以 `verifier` 实际输出为准。

## 来源与授权

原创部分（任务书、事故、基线、故障叠加层、参考解、verifier、变体、合成种子、rubric）授权用于 AI 模型训练、评测、改写加工与再分发，详见 [rights/ORIGINAL-WORK-STATEMENT.md](rights/ORIGINAL-WORK-STATEMENT.md)。第三方依赖许可与版本清单见 [rights/sbom.json](rights/sbom.json)。
