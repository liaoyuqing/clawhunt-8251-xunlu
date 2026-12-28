#!/usr/bin/env python3
"""Targeted behavioural probes used by variant_runner (killed-variant checks)."""
import json
import sys

import httpc
import ops


def emit(name, checks):
    payload = {"probe": name, "checks": checks, "passed": sum(1 for c in checks if c["ok"]), "failed": sum(1 for c in checks if not c["ok"])}
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["failed"] == 0 else 1


def replica():
    checks = []
    for svc in ("api-a", "api-b"):
        h = ops.health_of(svc)
        checks.append({"name": "replica-%s-healthy" % svc, "ok": h == "healthy", "detail": "health=%s" % h})
    return emit("replica", checks)


def mixed_cache():
    c = httpc.logged_client()
    cookie = c.cookies.get("xunlu_session")
    c.close()
    open_n = min(int(ops.psql("SELECT count(*) FROM alerts WHERE status='open'")), 200)
    ops.redis("FLUSHALL")
    b = httpc.new_client()
    b.cookies.set("xunlu_session", cookie)
    rb = b.get(ops.api_b_url() + "/api/alerts?status=open")
    a = httpc.new_client()
    a.cookies.set("xunlu_session", cookie)
    ra = a.get(ops.api_a_url() + "/api/alerts?status=open")
    b.close()
    a.close()
    ok_b = rb.status_code == 200 and isinstance(rb.json(), list) and len(rb.json()) == open_n
    ok_a = ra.status_code == 200 and isinstance(ra.json(), list) and len(ra.json()) == open_n
    checks = [
        {"name": "mixed-v332-cache-write", "ok": ok_b, "detail": "b=%s n=%s expect=%d" % (rb.status_code, len(rb.json()) if rb.status_code == 200 else -1, open_n)},
        {"name": "mixed-v332-cache-then-v340-read", "ok": ok_a, "detail": "a=%s n=%s expect=%d" % (ra.status_code, len(ra.json()) if ra.status_code == 200 else -1, open_n)},
    ]
    return emit("mixed-cache", checks)


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "replica"
    if which == "replica":
        sys.exit(replica())
    elif which == "mixed-cache":
        sys.exit(mixed_cache())
    else:
        raise SystemExit("unknown probe: " + which)
