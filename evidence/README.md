# 证据索引

| 文件 | 说明 |
| --- | --- |
| [01-pack.txt](01-pack.txt) | `make pack-check` 输出（题目包完整性、starter 未修复态、rubric 76 条、9+2 变体） |
| [02-env.txt](02-env.txt) | 实测环境（OS、Docker、Python、Playwright、nats-py、镜像与版本） |
| [02-boot.txt](02-boot.txt) | 全新卷冷启动与 baseline 摘要证据摘录 |
| [03-results.json](03-results.json) | verifier 九套件逐项检查（最终合并结果；checks 含 suite/name/ok/detail） |
| [03-load.json](03-load.json) | 180 秒压测实测：50 写手×2 条/秒、20 并发查询、p50/p95/p99、5xx、发布=入库 |
| [ac-states.log](ac-states.log) | 浏览器检查的固定字段状态日志（AC/状态项/期望值/实测值/证据文件） |
| [browser/](browser/) | 固定 Chromium 截图：登录、值班台、键盘确认后、断线提示、恢复续传 |
| [04-mutants.json](04-mutants.json) | 9 类坏修法 + 2 套等价实现的判定、失败检查名、退出码与耗时 |
| [04-equivalents.json](04-equivalents.json) | 等价实现单独重跑结果（如执行了 `make equivalents`） |
| [variant-logs/](variant-logs/) | 每个变体的完整构建/运行/验证原始日志 |
| [05-rights.txt](05-rights.txt) | `make rights-gate` 输出（register/SBOM/许可文件/声明检查） |
| [05-hygiene.txt](05-hygiene.txt) | 仓库密钥/本机地址/裸 IP/待填词卫生扫描结果 |

复跑：`make verify`（需先 `make apply-gold` 应用参考解）、`make mutants`、`make pack-check`、`make rights-gate`。证据文件可由命令再生成。