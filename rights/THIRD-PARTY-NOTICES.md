# 第三方组件清单与许可摘要

完整机器可读清单见 `sbom.json`；许可原文副本位于 `licenses/go/`（18 个 Go 模块）与 `licenses/npm/`（44 个 npm 包许可原文）。

## Go 模块（vendored，`starter/*/vendor`）

| 模块 | 版本 | 许可原文 |
| --- | --- | --- |
| github.com/go-chi/chi/v5 | v5.2.1 | licenses/go/github.com_go-chi_chi_v5-v5.2.1.txt |
| github.com/jackc/pgx/v5 | v5.7.5 | licenses/go/github.com_jackc_pgx_v5-v5.7.15.txt |
| github.com/nats-io/nats.go | v1.39.1 | licenses/go/github.com_nats-io_nats.go-v1.39.1.txt |
| github.com/redis/go-redis/v9 | v9.7.3 | licenses/go/github.com_redis_go-redis_v9-v9.7.3.txt |
| 其余传递依赖（pgpassfile、pgservicefile、puddle、x/crypto、x/sync、x/sys、klauspost/compress、nkeys、nuid、xxhash、go-rendezvous） | 见 sbom.json | licenses/go/ |

实际文件名以 `licenses/go/` 目录为准（模块版本中的 `+incompatible` 与大小写见 sbom.json 的 `license_text` 字段）。

## npm 包（`starter/web/package-lock.json` 锁定）

直接依赖：`svelte`、`@sveltejs/kit`、`@sveltejs/adapter-static`、`@sveltejs/vite-plugin-svelte`、`vite`。
传递依赖共 99 个包（含平台特定可选二进制包 `@esbuild/*`、`@rollup/*`、`fsevents` 等），许可字段来自 package-lock：MIT、ISC、BSD-3-Clause、Apache-2.0。
未在 Windows 宿主安装的平台包（`@esbuild/*` 非 win32 等）没有本地许可原文副本，其许可在 package-lock 的 `license` 字段中登记，属于未随仓库分发的可选依赖。

## 容器与测试运行时

见 `licenses/base-images.md`。
