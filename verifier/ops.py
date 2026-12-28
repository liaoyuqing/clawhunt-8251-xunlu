#!/usr/bin/env python3
"""xunlu lifecycle operations (compose wrapper shared by the verifier and drills)."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STARTER = REPO_ROOT / "starter"
RUNTIME = STARTER / ".runtime"
PROFILE_ENV = RUNTIME / "profile.env"


def cfg(key, default):
    return os.environ.get(key, default)


def project_name():
    return cfg("XUNLU_PROJECT", "xunlu")


def edge_url():
    return "http://xunlu.lvh.me:" + cfg("XUNLU_EDGE_PORT", "8080")


def api_a_url():
    return "http://api-a.lvh.me:" + cfg("XUNLU_API_A_PORT", "18081")


def api_b_url():
    return "http://api-b.lvh.me:" + cfg("XUNLU_API_B_PORT", "18082")


def nats_url():
    return "nats://nats.lvh.me:" + cfg("XUNLU_NATS_PORT", "14222")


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
    tpl = STARTER / "deploy" / "nginx" / ("nginx." + profile + ".conf.template")
    if tpl.exists():
        (RUNTIME / "nginx.conf.template").write_bytes(tpl.read_bytes())


def ensure_profile():
    if not PROFILE_ENV.exists():
        set_profile("v332")


def compose(args, check=True, timeout=1800, capture=True):
    ensure_profile()
    cmd = ["docker", "compose", "--env-file", str(PROFILE_ENV), "-f", str(STARTER / "compose.yml")] + list(args)
    proc = subprocess.run(cmd, cwd=str(STARTER), capture_output=capture, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError("compose failed (%d): %s\n%s\n%s" % (proc.returncode, " ".join(args), (proc.stdout or "")[-3000:], (proc.stderr or "")[-3000:]))
    return proc


def container_id(service):
    proc = compose(["ps", "-q", service], check=False, timeout=60)
    ids = [x.strip() for x in (proc.stdout or "").splitlines() if x.strip()]
    return ids[0] if ids else None


def inspect_container(cid):
    proc = subprocess.run(["docker", "inspect", cid], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if proc.returncode != 0:
        return None
    data = json.loads(proc.stdout)
    return data[0] if data else None


def health_of(service):
    cid = container_id(service)
    if not cid:
        return "missing"
    info = inspect_container(cid)
    if not info:
        return "missing"
    state = info.get("State", {})
    health = state.get("Health") or {}
    return health.get("Status") or state.get("Status") or "unknown"


def restart_count(service):
    cid = container_id(service)
    if not cid:
        return -1
    info = inspect_container(cid)
    if not info:
        return -1
    return int(info.get("RestartCount", 0))


def wait_healthy(service, timeout=180):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = health_of(service)
        if last == "healthy":
            return True
        time.sleep(1.0)
    raise RuntimeError("timeout waiting for %s (last=%s)" % (service, last))


def reload_edge():
    proc = compose(["exec", "-T", "edge", "sh", "-c", "/docker-entrypoint.d/40-xunlu-config.sh && nginx -t && nginx -s reload"], check=False, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("edge reload failed: " + ((proc.stderr or "") + (proc.stdout or ""))[-1500:])
    time.sleep(2.0)


def build(services=None):
    args = ["build"] + list(services or [])
    compose(args, timeout=1800)


def up(services=None, no_deps=False, force_recreate=False, wait=True):
    args = ["up", "-d"]
    if no_deps:
        args.append("--no-deps")
    if force_recreate:
        args.append("--force-recreate")
    if services:
        args += list(services)
    compose(args, timeout=600)
    if wait:
        for svc in (services or []):
            try:
                wait_healthy(svc, 180)
            except RuntimeError:
                if svc in ("ingest", "notify", "sim"):
                    continue
                raise


def down(volumes=True, remove_orphans=True):
    args = ["down"]
    if volumes:
        args.append("-v")
    if remove_orphans:
        args.append("--remove-orphans")
    compose(args, check=False, timeout=300)


def cold_up():
    set_profile("v332")
    build()
    up()
    for svc in ("postgres", "api-a", "api-b", "edge"):
        wait_healthy(svc, 240)
    print("cold-up complete: v3.3.2 baseline is serving on " + edge_url())


def upgrade(wait=True):
    set_profile("v340")
    build(["api-a", "api-b", "ingest", "notify"])
    up(["api-a"], no_deps=True, wait=wait)
    up(["api-b"], no_deps=True, wait=wait)
    up(["ingest", "notify"], no_deps=True, wait=False)
    reload_edge()
    print("upgrade complete: v3.4.0 is serving on " + edge_url())


def rollback(wait=True):
    set_profile("v332")
    build(["api-a", "api-b", "ingest", "notify"])
    up(["api-a"], no_deps=True, wait=wait)
    up(["api-b"], no_deps=True, wait=wait)
    up(["ingest", "notify"], no_deps=True, wait=False)
    reload_edge()
    print("rollback complete: v3.3.2 is serving on " + edge_url())


def psql(sql, timeout=180):
    last_err = None
    for attempt in range(3):
        try:
            proc = compose(["exec", "-T", "postgres", "psql", "-U", "xunlu", "-d", "xunlu", "-At", "-v", "ON_ERROR_STOP=1", "-c", sql], check=False, timeout=timeout)
            if proc.returncode == 0:
                return "\n".join(l for l in (proc.stdout or "").splitlines() if l.strip() != "").strip()
            last_err = RuntimeError("psql failed: %s\n%s" % (sql[:200], (proc.stderr or "")[-1500:]))
        except subprocess.TimeoutExpired as exc:
            last_err = RuntimeError("psql timeout after %ss: %s" % (timeout, sql[:120]))
        time.sleep(1.5 + attempt)
    raise last_err


def redis(*args, timeout=60):
    proc = compose(["exec", "-T", "redis", "redis-cli"] + list(args), check=False, timeout=timeout)
    return (proc.stdout or "").strip()


def exec_in(service, cmd, timeout=300):
    proc = compose(["exec", "-T", service] + list(cmd), check=False, timeout=timeout)
    return proc


def sim_publish(site, metric, value, ts=None, source="sim"):
    cmd = ["xunlu-sim", "publish", "--site", str(site), "--metric", metric, "--value", str(value), "--source", source]
    if ts:
        cmd += ["--ts", ts]
    proc = exec_in("sim", cmd, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("sim publish failed: " + (proc.stderr or "")[-1000:])
    for line in reversed((proc.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise RuntimeError("sim publish returned no json: " + (proc.stdout or ""))


def logs(service, tail=120):
    proc = compose(["logs", "--tail", str(tail), service], check=False, timeout=60)
    return (proc.stdout or "") + (proc.stderr or "")


def restore_broken(backup_dir):
    pairs = [
        ("migrate.go", "starter/v340/cmd/api/migrate.go"),
        ("origin.go", "starter/v340/cmd/api/origin.go"),
        ("cache.go", "starter/v340/cmd/api/cache.go"),
        ("notify-main.go", "starter/v340/cmd/notify/main.go"),
        ("nginx.v340.conf.template", "starter/deploy/nginx/nginx.v340.conf.template"),
    ]
    base = Path(backup_dir)
    for src, dst in pairs:
        shutil.copyfile(base / src, REPO_ROOT / dst)
    print("broken v3.4.0 overlay restored")


def apply_gold():
    pairs = [
        ("gold/v340/cmd/api/migrate.go", "starter/v340/cmd/api/migrate.go"),
        ("gold/v340/cmd/api/origin.go", "starter/v340/cmd/api/origin.go"),
        ("gold/v340/cmd/api/cache.go", "starter/v340/cmd/api/cache.go"),
        ("gold/v340/cmd/notify/main.go", "starter/v340/cmd/notify/main.go"),
        ("gold/deploy/nginx/nginx.v340.conf.template", "starter/deploy/nginx/nginx.v340.conf.template"),
    ]
    for src, dst in pairs:
        shutil.copyfile(REPO_ROOT / src, REPO_ROOT / dst)
    print("gold applied to starter/")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "ps"
    if cmd == "cold-up":
        cold_up()
    elif cmd == "upgrade":
        upgrade()
    elif cmd == "rollback":
        rollback()
    elif cmd == "down":
        down()
    elif cmd == "apply-gold":
        apply_gold()
    elif cmd == "restore-broken":
        restore_broken(sys.argv[2])
    elif cmd == "ps":
        print(compose(["ps"], check=False).stdout)
    else:
        raise SystemExit("unknown command: " + cmd)