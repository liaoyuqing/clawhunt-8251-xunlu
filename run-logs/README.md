# 运行日志（真实实测原始输出）

| 文件 | 内容 | 结果 |
| --- | --- | --- |
| [verify-final.log](verify-final.log) | 全新卷 `ops.py down` + `cold-up` + `verify.py --suite all`（含 180 秒压测）原始输出 | baseline 23/23、rollout 14/14、functional 28/28、race 8/8、notify 7/7、sse 3/3、browser 21/21 通过；load 4/5、rollback 0/1 因 Docker Desktop daemon 在压测尾声崩溃（`request returned 500 Internal Server Error`、psql 120s 超时）而异常；代码未变，随后重跑 load+rollback |
| [verify-load-rollback.log](verify-load-rollback.log) | daemon 重启后 `verify.py --suite load,rollback --merge evidence/03-results.json` 原始输出 | 验证记录见该文件末尾；合并后的最终结果在 `evidence/03-results.json` |
| [clean-clone/](clean-clone/) | 本地 `git clone` 到独立目录后的冷启动、基线冒烟、应用参考解、升级、验证、恢复未修复态的日志（见目录内清单） | 见各日志 EXIT 行 |

环境：Windows 11、Docker Desktop 29.10.1（Linux 容器）、Python 3.11.9、Playwright 1.64.1 + Chromium 1260、nats-py 2.17.0、httpx 0.28.1、Node v22.22.2、GNU Make 4.4.1。

说明：`verify-final.log` 中 load/rollback 的异常来自 Docker Desktop daemon 临时不可用（非候选实现失败）；所有其他套件在同一候选（gold 参考解，starter 应用 `make apply-gold` 后）上通过。重跑命令与输出如实保留，未删改。
