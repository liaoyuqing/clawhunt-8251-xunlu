#!/usr/bin/env python3
"""Task-package completeness gate: structure, starter-broken state, rubric, variants.

Writes evidence/01-pack.txt and prints PACK_OK on success.
"""
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVID = REPO / "evidence"

REQUIRED = [
    "README.md", "Makefile", "case/task.md", "case/incidents.md", "case/contracts.md", "case/rubric.md",
    "starter/compose.yml", "starter/Makefile", "starter/scripts/release.py",
    "starter/deploy/Dockerfile.go", "starter/deploy/Dockerfile.edge", "starter/deploy/Dockerfile.sim",
    "starter/deploy/db/001-schema.sql", "starter/deploy/db/002-seed.sql",
    "starter/deploy/nginx/nginx.v332.conf.template", "starter/deploy/nginx/nginx.v340.conf.template",
    "starter/v332/cmd/api/main.go", "starter/v332/cmd/api/cache.go", "starter/v332/cmd/api/origin.go",
    "starter/v332/cmd/ingest/main.go", "starter/v332/cmd/notify/main.go",
    "starter/v340/cmd/api/main.go", "starter/v340/cmd/api/migrate.go", "starter/v340/cmd/api/cache.go", "starter/v340/cmd/api/origin.go",
    "starter/v340/cmd/ingest/main.go", "starter/v340/cmd/notify/main.go",
    "starter/tools/sim/main.go", "starter/web/package.json", "starter/web/src/routes/+page.svelte",
    "gold/apply.sh", "gold/v340/cmd/api/migrate.go", "gold/v340/cmd/api/origin.go", "gold/v340/cmd/api/cache.go",
    "gold/v340/cmd/notify/main.go", "gold/deploy/nginx/nginx.v340.conf.template",
    "broken/v340/cmd/api/migrate.go", "broken/v340/cmd/api/origin.go", "broken/v340/cmd/api/cache.go",
    "broken/v340/cmd/notify/main.go", "broken/deploy/nginx/nginx.v340.conf.template",
    "verifier/verify.py", "verifier/ops.py", "verifier/smoke.py", "verifier/inject.py", "verifier/httpc.py",
    "verifier/browser_checks.py", "verifier/variant_runner.py", "verifier/variant_probes.py",
    "verifier/pack_check.py", "verifier/rights_gate.py",
    "rights/register.csv", "rights/sbom.json", "rights/ORIGINAL-WORK-STATEMENT.md", "rights/NOTICE.md",
    "rights/THIRD-PARTY-NOTICES.md", "rights/licenses/base-images.md",
]


def main():
    EVID.mkdir(parents=True, exist_ok=True)
    lines = []
    failures = []
    def out(s):
        lines.append(s)
        print(s)
    out("== xunlu pack-check ==")
    missing = [p for p in REQUIRED if not (REPO / p).exists()]
    out("required-files: %d checked, %d missing" % (len(REQUIRED), len(missing)))
    if missing:
        failures.append("missing files: " + ", ".join(missing))
    # starter must hold the unsolved v3.4.0 overlay
    st = REPO / "starter"
    checks = [
        ("starter-migrate-unlocked", "pg_advisory_lock" not in (st / "v340/cmd/api/migrate.go").read_text(encoding="utf-8")),
        ("starter-origin-untrusted-boundary", "isTrusted" not in (st / "v340/cmd/api/origin.go").read_text(encoding="utf-8")),
        ("starter-cache-legacy-key", "xunlu:alerts:open:v1" in (st / "v340/cmd/api/cache.go").read_text(encoding="utf-8") and "xunlu:alerts:open:v340" not in (st / "v340/cmd/api/cache.go").read_text(encoding="utf-8")),
        ("starter-notify-ack-first", "msg.AckSync()" not in (st / "v340/cmd/notify/main.go").read_text(encoding="utf-8") and "msg.Ack()" in (st / "v340/cmd/notify/main.go").read_text(encoding="utf-8")),
        ("starter-nginx-static-buffered", not re.search(r"\bresolve\b", (st / "deploy/nginx/nginx.v340.conf.template").read_text(encoding="utf-8")) and "proxy_buffering on" in (st / "deploy/nginx/nginx.v340.conf.template").read_text(encoding="utf-8")),
        ("gold-has-lock", "pg_advisory_lock" in (REPO / "gold/v340/cmd/api/migrate.go").read_text(encoding="utf-8")),
        ("gold-has-trust-boundary", "isTrusted" in (REPO / "gold/v340/cmd/api/origin.go").read_text(encoding="utf-8")),
        ("gold-has-versioned-cache", "xunlu:alerts:open:v340" in (REPO / "gold/v340/cmd/api/cache.go").read_text(encoding="utf-8")),
        ("gold-notify-write-then-ack", "AckSync" in (REPO / "gold/v340/cmd/notify/main.go").read_text(encoding="utf-8")),
        ("gold-nginx-resolver-unbuffered", bool(re.search(r"\bresolve\b", (REPO / "gold/deploy/nginx/nginx.v340.conf.template").read_text(encoding="utf-8"))) and "proxy_buffering off" in (REPO / "gold/deploy/nginx/nginx.v340.conf.template").read_text(encoding="utf-8")),
    ]
    for name, ok in checks:
        out("%s: %s" % (name, "OK" if ok else "FAIL"))
        if not ok:
            failures.append(name)
    # rubric: binary yes/no items >= 50
    rubric = (REPO / "case/rubric.md").read_text(encoding="utf-8")
    items = re.findall(r'^\| (R\d+) \|', rubric, re.M)
    out("rubric-items: %d (unique %d)" % (len(items), len(set(items))))
    if len(set(items)) < 50:
        failures.append("rubric has fewer than 50 binary items")
    # variants
    vdir = REPO / "verifier/variants"
    metas = []
    for d in sorted(vdir.iterdir()) if vdir.exists() else []:
        vj = d / "variant.json"
        if vj.exists():
            metas.append(json.loads(vj.read_text(encoding="utf-8")))
    mutants = [m for m in metas if m["kind"] == "mutant"]
    eqs = [m for m in metas if m["kind"] == "equivalent"]
    out("variants: mutants=%d equivalents=%d" % (len(mutants), len(eqs)))
    if len(mutants) != 9 or len(eqs) != 2:
        failures.append("expected 9 mutants and 2 equivalents")
    # source tree stats
    files = [p for p in REPO.rglob("*") if p.is_file() and not any(x in p.parts for x in (".git", "node_modules", "vendor", ".runtime", "__pycache__"))]
    go_files = [p for p in files if p.suffix == ".go"]
    py_files = [p for p in files if p.suffix == ".py"]
    out("files: total=%d go=%d python=%d" % (len(files), len(go_files), len(py_files)))
    out("PACK_OK" if not failures else "PACK_FAILED: " + "; ".join(failures))
    (EVID / "01-pack.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()