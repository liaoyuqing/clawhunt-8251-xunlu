#!/usr/bin/env python3
"""Standalone lifecycle helper for the xunlu starter stack.

Commands: cold-up | upgrade | rollback | down | ps | seed | apply-gold | restore-broken
Environment overrides: XUNLU_PROJECT, XUNLU_EDGE_PORT, XUNLU_API_A_PORT,
XUNLU_API_B_PORT, XUNLU_NATS_PORT.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
PROFILE_ENV = RUNTIME / "profile.env"


def cfg(key, default):
    return os.environ.get(key, default)


def edge_url():
    return "http://xunlu.lvh.me:" + cfg("XUNLU_EDGE_PORT", "8080")


def set_profile(profile):
    RUNTIME.mkdir(parents=True, exist_ok=True)
    lines = [
        "XUNLU_PROFILE=" + profile,
        "XUNLU_PROJECT=" + cfg("XUNLU_PROJECT", "xunlu"),
        "XUNLU_EDGE_PORT=" + cfg("XUNLU_EDGE_PORT", "8080"),
        "XUNLU_API_A_PORT=" + cfg("XUNLU_API_A_PORT", "18081"),
        "XUNLU_API_B_PORT=" + cfg("XUNLU_API_B_PORT", "18082"),
        "XUNLU_NATS_PORT=" + cfg("XUNLU_NATS_PORT", "14222"),
    ]
    PROFILE_ENV.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    tpl = ROOT / "deploy" / "nginx" / ("nginx." + profile + ".conf.template")
    if tpl.exists():
        (RUNTIME / "nginx.conf.template").write_bytes(tpl.read_bytes())


def compose(args, check=True, timeout=1800):
    cmd = ["docker", "compose", "--env-file", str(PROFILE_ENV), "-f", str(ROOT / "compose.yml")] + list(args)
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if check and proc.returncode != 0:
        sys.stderr.write((proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:])
        raise RuntimeError("compose failed: " + " ".join(args))
    return proc


def health_of(service):
    proc = compose(["ps", "-q", service], check=False, timeout=60)
    ids = [x.strip() for x in (proc.stdout or "").splitlines() if x.strip()]
    if not ids:
        return "missing"
    ins = subprocess.run(["docker", "inspect", ids[0]], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if ins.returncode != 0:
        return "missing"
    import json
    info = json.loads(ins.stdout)[0]
    state = info.get("State", {})
    return (state.get("Health") or {}).get("Status") or state.get("Status") or "unknown"


def wait_healthy(service, timeout=240):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = health_of(service)
        if last == "healthy":
            return
        time.sleep(1.0)
    raise RuntimeError("timeout waiting for %s (last=%s)" % (service, last))


def reload_edge():
    proc = compose(["exec", "-T", "edge", "sh", "-c", "/docker-entrypoint.d/40-xunlu-config.sh && nginx -t && nginx -s reload"], check=False, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("edge reload failed: " + ((proc.stderr or "") + (proc.stdout or ""))[-1500:])
    time.sleep(2.0)


def build(services=None):
    compose(["build"] + list(services or []), timeout=1800)


def up(services=None, no_deps=False, wait=True):
    args = ["up", "-d"]
    if no_deps:
        args.append("--no-deps")
    if services:
        args += list(services)
    compose(args, timeout=600)
    if wait:
        for svc in (services or []):
            if svc in ("ingest", "notify", "sim"):
                continue
            wait_healthy(svc, 180)


def cold_up():
    set_profile("v332")
    build()
    up()
    for svc in ("postgres", "api-a", "api-b", "edge"):
        wait_healthy(svc, 240)
    print("cold-up complete: v3.3.2 baseline is serving on " + edge_url())


def switch_profile(profile, label):
    set_profile(profile)
    build(["api-a", "api-b", "ingest", "notify"])
    up(["api-a"], no_deps=True)
    up(["api-b"], no_deps=True)
    up(["ingest", "notify"], no_deps=True, wait=False)
    reload_edge()
    print(label + " complete: " + profile + " is serving on " + edge_url())


def down():
    compose(["down", "-v", "--remove-orphans"], check=False, timeout=300)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ps"
    if cmd == "cold-up":
        cold_up()
    elif cmd == "upgrade":
        switch_profile("v340", "upgrade")
    elif cmd == "rollback":
        switch_profile("v332", "rollback")
    elif cmd == "down":
        down()
    elif cmd == "ps":
        print(compose(["ps"], check=False).stdout)
    elif cmd == "seed":
        seed = ROOT / "deploy" / "db" / "002-seed.sql"
        cmd2 = ["docker", "compose", "--env-file", str(PROFILE_ENV), "-f", str(ROOT / "compose.yml"), "exec", "-T", "postgres", "psql", "-U", "xunlu", "-d", "xunlu", "-v", "ON_ERROR_STOP=1"]
        with open(seed, "rb") as fh:
            p = subprocess.run(cmd2, cwd=str(ROOT), stdin=fh, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        if p.returncode != 0:
            sys.stderr.write((p.stderr or "")[-2000:])
            raise SystemExit(1)
        print("seed re-applied (idempotent)")
    elif cmd in ("apply-gold", "restore-broken"):
        repo = ROOT.parent
        src_root = repo / ("gold" if cmd == "apply-gold" else "broken")
        pairs = [
            ("v340/cmd/api/migrate.go", "v340/cmd/api/migrate.go"),
            ("v340/cmd/api/origin.go", "v340/cmd/api/origin.go"),
            ("v340/cmd/api/cache.go", "v340/cmd/api/cache.go"),
            ("v340/cmd/notify/main.go", "v340/cmd/notify/main.go"),
            ("deploy/nginx/nginx.v340.conf.template", "deploy/nginx/nginx.v340.conf.template"),
        ]
        for src, dst in pairs:
            shutil.copyfile(src_root / src, ROOT / dst)
        print(cmd + ": files copied into starter/")
        print("note: rebuild with 'make upgrade' (or 'make cold-up' for the baseline)")
    else:
        raise SystemExit("unknown command: " + cmd)


if __name__ == "__main__":
    main()