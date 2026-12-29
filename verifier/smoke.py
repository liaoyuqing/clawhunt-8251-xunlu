#!/usr/bin/env python3
"""Baseline smoke for the v3.3.2 healthy baseline (and a sanity gate for v3.4.0)."""
import argparse
import json
import sys
import time

import httpx

import httpc
import ops


def run(base_url=None, require_cache_key=True, verbose=True):
    base = base_url or ops.edge_url()
    results = []

    def check(name, ok, detail=""):
        results.append({"name": name, "ok": bool(ok), "detail": str(detail)[:400]})
        if verbose:
            print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, ("- " + str(detail)[:200]) if detail else ""))
        return bool(ok)

    c = httpc.new_client()
    r = httpc.login(c, base=base)
    check("login", r.status_code == 200 and r.json().get("username") == "duty01", "status=%s" % r.status_code)
    r = c.get(base + "/api/me")
    check("me", r.status_code == 200, "status=%s" % r.status_code)

    bad = httpc.new_client()
    r = httpc.login(bad, base=base, passcode="wrong-password")
    check("bad-password-rejected", r.status_code == 401, "status=%s" % r.status_code)
    cross = httpc.new_client()
    r = httpc.login(cross, base=base, origin_value="http://evil.example")
    check("cross-site-login-rejected", r.status_code == 403, "status=%s" % r.status_code)

    r = c.get(base + "/api/sites")
    sites = r.json() if r.status_code == 200 else []
    check("sites", r.status_code == 200 and len(sites) == 42 and sites[0]["code"] == "XL01", "count=%d" % len(sites))

    r = c.get(base + "/api/alerts?status=all&nocache=1")
    all_alerts = r.json() if r.status_code == 200 else []
    open_alerts = [a for a in all_alerts if a["status"] == "open"]
    acked_alerts = [a for a in all_alerts if a["status"] == "acked"]
    check("alerts-seeded", r.status_code == 200 and len(all_alerts) >= 180 and len(open_alerts) >= 60 and len(acked_alerts) >= 120,
          "all=%d open=%d acked=%d" % (len(all_alerts), len(open_alerts), len(acked_alerts)))

    r = c.get(base + "/api/sites/1/telemetry?metric=water_level&hours=24")
    pts = r.json().get("points", []) if r.status_code == 200 else []
    check("telemetry-series", r.status_code == 200 and len(pts) >= 100, "points=%d" % len(pts))

    r = c.get(base + "/api/alerts?status=open")
    db_open = min(int(ops.psql("SELECT count(*) FROM alerts WHERE status='open'")), 200)
    check("alerts-open", r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == db_open, "status=%s count=%s expect=%s" % (r.status_code, len(r.json()) if r.status_code == 200 else -1, db_open))
    if require_cache_key:
        keys = ops.redis("KEYS", "xunlu:alerts:open:*")
        check("alert-cache-written", "xunlu:alerts:open" in keys, keys.replace("\n", ","))

    # Acknowledgement is immutable and pins the confirmed version in a bulletin snapshot.
    target = None
    if open_alerts:
        target = sorted(open_alerts, key=lambda x: x["id"], reverse=True)[0]
    if not check("open-alert-available", target is not None, ""):
        return results
    r = c.post(base + "/api/alerts/%d/ack" % target["id"], json={"version": target.get("version", 1)}, headers={"Origin": base})
    ack_body = r.json() if r.status_code == 200 else {}
    check("ack", r.status_code == 200 and ack_body.get("alert", {}).get("status") == "acked" and ack_body.get("bulletin_id", 0) > 0,
          "status=%s bulletin=%s" % (r.status_code, ack_body.get("bulletin_id")))
    r2 = c.post(base + "/api/alerts/%d/ack" % target["id"], json={}, headers={"Origin": base})
    check("ack-not-overwritable", r2.status_code == 409 and r2.json().get("error") == "already_acked", "status=%s body=%s" % (r2.status_code, r2.text[:120]))
    if ack_body.get("bulletin_id"):
        r = c.get(base + "/api/bulletins/%d" % ack_body["bulletin_id"])
        b = r.json() if r.status_code == 200 else {}
        body = b.get("body") or {}
        check("bulletin-snapshot", r.status_code == 200 and b.get("alert_version", 0) >= 1 and body.get("alert_id") == target["id"] and body.get("acked_by") == "duty01",
              "version=%s alert_id=%s acked_by=%s" % (b.get("alert_version"), body.get("alert_id"), body.get("acked_by")))
    r = c.get(base + "/api/bulletins")
    check("bulletins-list", r.status_code == 200 and len(r.json()) >= 120, "count=%s" % (len(r.json()) if r.status_code == 200 else -1))

    sse = httpc.SSE(cookie_value=c.cookies.get("xunlu_session"), base_url=base, timeout=5)
    elapsed, eof, buf = sse.wait_for(b"event: hello", 4.0)
    sse.close()
    check("sse-hello", b"event: hello" in buf and elapsed < 3.0, "elapsed=%.2fs eof=%s" % (elapsed, eof))

    counts = ops.psql("SELECT (SELECT count(*) FROM sites)||'/'||(SELECT count(*) FROM duty_users)||'/'||(SELECT count(*) FROM rules)||'/'||(SELECT count(*) FROM telemetry WHERE source='seed')||'/'||(SELECT count(*) FROM alerts WHERE id<=180)||'/'||(SELECT count(*) FROM bulletins WHERE id<=120)||'/'||(SELECT count(*) FROM notifications WHERE alert_id<=180)")
    totals = [int(x) for x in counts.split("/")]
    ok = totals == [42, 9, 4, 1088724, 180, 120, 360]
    check("seed-counts", ok, counts)
    return results


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--no-cache-key", action="store_true")
    args = ap.parse_args()
    res = run(base_url=args.base_url, require_cache_key=not args.no_cache_key)
    failed = [x for x in res if not x["ok"]]
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"checks": res, "passed": len(res) - len(failed), "failed": len(failed)}, f, ensure_ascii=False, indent=2)
    print("BASELINE_SMOKE %s (%d/%d)" % ("OK" if not failed else "FAILED", len(res) - len(failed), len(res)))
    sys.exit(0 if not failed else 1)


if __name__ == "__main__":
    main()