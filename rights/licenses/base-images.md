# 容器基础镜像许可说明

本仓库不打包再分发容器镜像；`starter/compose.yml` 与 `starter/deploy/Dockerfile.*` 在运行时按固定标签拉取以下上游官方镜像，其许可由各自项目提供：

| 镜像 | 版本 | 主要许可 | 上游 |
| --- | --- | --- | --- |
| postgres | 16-alpine | PostgreSQL License | https://www.postgresql.org/about/licence/ |
| redis | 7.2-alpine | BSD-3-Clause（Redis 7.2） | https://redis.io/docs/latest/develop/get-started/ |
| nats | 2.11-alpine | Apache-2.0 | https://github.com/nats-io/nats-server |
| nginx | 1.27-alpine | BSD-2-Clause | https://nginx.org/LICENSE |
| golang | 1.24-alpine | BSD-3-Clause | https://go.dev/LICENSE |
| node | 22-alpine | MIT | https://github.com/nodejs/node/blob/main/LICENSE |
| alpine | 3.20 | MIT（musl）、GPL-2.0 with exceptions（busybox） | https://alpinelinux.org/ |
| python（宿主 verifier） | 3.11 | PSF-2.0 | https://docs.python.org/3/license.html |

Python 测试依赖（httpx、playwright、nats-py）以宿主已安装环境使用，不随仓库分发其源码；版本见 `evidence/02-env.txt`，许可为各自项目公开许可（httpx BSD-3-Clause、playwright Apache-2.0、nats-py Apache-2.0）。
