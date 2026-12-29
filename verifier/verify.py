#!/usr/bin/env python3
"""Independent verifier for the Xunlu deployment-troubleshooting task.

Suites: baseline, rollout, functional, race, notify, sse, browser, load, rollback.
Every check is derived from observable behaviour: HTTP/SSE responses, database
state, container health/restart counts and browser DOM. No code diff is inspected.
"""
import argparse
import asyncio
import datetime
import json
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import httpx

import browser_checks
import httpc
import inject
import ops
import smoke

REPO = ops.REPO_ROOT
EVID = REPO / "evidence"


def seed_digest():
    q = (
        "SELECT md5("
        "(SELECT count(*) FROM sites)::text || '|' ||"
        "(SELECT count(*) FROM duty_users)::text || '|' ||"
        "(SELECT count(*) FROM rules)::text || '|' ||"
        "(SELECT count(*)::text || ':' || COALESCE(sum(value),0)::text FROM telemetry WHERE source='seed') || '|' ||"
        "(SELECT count(*)::text || ':' || count(*) FILTER (WHERE status='acked')::text FROM alerts WHERE id<=180) || '|' ||"
        "(SELECT count(*) FROM bulletins WHERE id<=120)::text || '|' ||"
        "(SELECT count(*) FROM notifications WHERE alert_id<=180)::text)"
    )
    return ops.psql(q)


class Recorder:
    def __init__(self, suite, verbose=True):
        self.suite = suite
        self.verbose = verbose
        self.items = []

    def check(self, name, ok, detail=""):
        ok = bool(ok)
        self.items.append({"suite": self.suite, "name": name, "ok": ok, "detail": str(detail)[:600]})
        if self.verbose:
            print("[%s] %s:%s %s" % ("PASS" if ok else "FAIL", self.suite, name, ("- " + str(detail)[:240]) if detail else ""), flush=True)
        return ok

    def failed(self):
        return [x for x in self.items if not x["ok"]]


def http_json(client, url, origin_value=None):
    h = {"Origin": origin_value or httpc.origin()}
    return client.post(url, headers=h)


def direct_get(cookie, base, path):
    c = httpc.new_client()
    c.cookies.set("xunlu_session", cookie)
    r = c.get(base + path)
    c.close()
    return r


def wait_db(sql, want, timeout=30, interval=0.5):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = ops.psql(sql)
        except Exception as exc:
            last = type(exc).__name__
            time.sleep(interval)
            continue
        if str(last) == str(want):
            return True, last
        time.sleep(interval)
    return False, last


# ---------------------------------------------------------------- baseline
def suite_baseline(rec):
    for svc in ("postgres", "api-a", "api-b", "edge"):
        try:
            ops.wait_healthy(svc, 240)
        except Exception:
            pass
    d0 = seed_digest()
    rec.check("seed-digest-before", bool(d0), d0)
    ops.compose(["restart", "postgres", "redis", "nats"], timeout=180)
    for svc in ("postgres", "redis", "nats"):
        ops.wait_healthy(svc, 180)
    ops.compose(["restart", "api-a", "api-b", "ingest", "notify", "edge"], timeout=180)
    for svc in ("api-a", "api-b", "edge"):
        ops.wait_healthy(svc, 180)
    d1 = seed_digest()
    rec.check("restart-digest-identical", d1 == d0, "before=%s after=%s" % (d0, d1))
    c = httpc.new_client()
    r = httpc.login(c)
    rec.check("restart-login", r.status_code == 200, "status=%s" % r.status_code)
    c.close()
    p = ops.compose(["exec", "-T", "postgres", "psql", "-U", "xunlu", "-d", "xunlu", "-f", "/docker-entrypoint-initdb.d/002-seed.sql"], timeout=300)
    rec.check("seed-replay-exit", p.returncode == 0, "exit=%s" % p.returncode)
    d2 = seed_digest()
    rec.check("seed-replay-digest-identical", d2 == d0, "before=%s after=%s" % (d0, d2))
    ops.compose(["stop", "edge"], timeout=60)
    c = httpc.new_client()
    cut = None
    try:
        r = httpc.login(c)
        cut = r.status_code
    except Exception as exc:
        cut = type(exc).__name__
    c.close()
    ops.compose(["start", "edge"], timeout=60)
    ops.wait_healthy("edge", 90)
    c = httpc.new_client()
    r = httpc.login(c)
    rec.check("edge-cut-then-recover", r.status_code == 200 and cut != 200, "during=%s after=%s" % (cut, r.status_code))
    c.close()
    d3 = seed_digest()
    rec.check("edge-cut-digest-identical", d3 == d0, "before=%s after=%s" % (d0, d3))
    smoke_res = smoke.run(require_cache_key=True, verbose=rec.verbose)
    for item in smoke_res:
        rec.check("smoke-" + item["name"], item["ok"], item["detail"])


# ---------------------------------------------------------------- rollout
class QueryLoad:
    def __init__(self, workers=6):
        self.workers = workers
        self.stop = threading.Event()
        self.codes = Counter()
        self.errors = []
        self.total = 0
        self.lock = threading.Lock()
        self.threads = []

    def start(self):
        for i in range(self.workers):
            t = threading.Thread(target=self._run, args=(i,), daemon=True)
            t.start()
            self.threads.append(t)

    def _run(self, i):
        try:
            c = httpc.logged_client(user="duty0%d" % ((i % 8) + 1))
            mix = ["/api/alerts?status=open", "/api/sites", "/api/alerts?status=all&nocache=1", "/api/bulletins"]
            n = i
            while not self.stop.is_set():
                path = mix[n % len(mix)]
                n += 1
                try:
                    try:
                        r = c.get(ops.edge_url() + path)
                    except Exception:
                        # rolling swap can reset an idle keep-alive socket; reconnect once like a browser would
                        try:
                            c.close()
                        except Exception:
                            pass
                        c = httpc.logged_client(user="duty0%d" % ((i % 8) + 1))
                        r = c.get(ops.edge_url() + path)
                    with self.lock:
                        self.codes[r.status_code] += 1
                        self.total += 1
                except Exception as exc:
                    with self.lock:
                        self.errors.append(type(exc).__name__ + ":" + str(exc)[:80])
                        self.codes["exc"] += 1
                time.sleep(0.04 + (i % 3) * 0.02)
            c.close()
        except Exception as exc:
            with self.lock:
                self.errors.append("worker: " + str(exc)[:120])

    def finish(self):
        self.stop.set()
        for t in self.threads:
            t.join(timeout=15)
        return {
            "total": self.total,
            "codes": dict(self.codes),
            "errors": self.errors[:10],
            "error_count": len(self.errors),
        }


class TelemetryWriter:
    def __init__(self, rate, source, value=5.0, metric="rainfall_5m"):
        self.rate = rate
        self.source = source
        self.value = value
        self.metric = metric
        self.stop = threading.Event()
        self.published = 0
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        try:
            pub = inject.StreamPublisher()
            pub.connect()
            seq = 0
            while not self.stop.is_set():
                seq += 1
                ts = inject.now_utc()
                item = inject.telemetry((seq % 42) + 1, self.metric, self.value, ts=ts, source=self.source)
                pub.send([item])
                self.published += 1
                time.sleep(max(0.0, 1.0 / self.rate - 0.01))
            pub.close()
        except Exception as exc:
            self.error = str(exc)[:200]

    def finish(self):
        self.stop.set()
        self.thread.join(timeout=15)
        return {"published": self.published, "error": self.error}


def healthz(base):
    try:
        r = httpx.get(base + "/healthz", timeout=5)
        return r.json().get("version") if r.status_code == 200 else "status=%s" % r.status_code
    except Exception as exc:
        return "error=%s" % type(exc).__name__


def mixed_and_cache_checks(rec, tag, cookie):
    va = healthz(ops.api_a_url())
    vb = healthz(ops.api_b_url())
    rec.check("mixed-replica-versions", va == "v340" and vb == "v332", "api-a=%s api-b=%s" % (va, vb))
    c = httpc.new_client()
    r = httpc.login(c)
    rec.check("mixed-edge-login", r.status_code == 200, "status=%s" % r.status_code)
    c.close()
    ops.redis("FLUSHALL")
    open_n = min(int(ops.psql("SELECT count(*) FROM alerts WHERE status='open'")), 200)
    r1 = direct_get(cookie, ops.api_a_url(), "/api/alerts?status=open")
    keys1 = ops.redis("KEYS", "xunlu:alerts:open:*")
    r2 = direct_get(cookie, ops.api_b_url(), "/api/alerts?status=open")
    keys2 = ops.redis("KEYS", "xunlu:alerts:open:*")
    ok2 = r2.status_code == 200 and isinstance(r2.json(), list) and len(r2.json()) == open_n
    rec.check("mixed-v340-cache-then-v332-read", r1.status_code == 200 and isinstance(r1.json(), list) and len(r1.json()) == open_n and ok2 and "xunlu:alerts:open:v340" in keys1 and "xunlu:alerts:open:v1" in keys2,
              "a=%s b=%s expect=%d got_a=%s got_b=%s keys1=%s keys2=%s" % (r1.status_code, r2.status_code, open_n, len(r1.json()) if r1.status_code == 200 else -1, len(r2.json()) if r2.status_code == 200 else -1, keys1.replace("\n", ","), keys2.replace("\n", ",")))
    ops.redis("FLUSHALL")
    r3 = direct_get(cookie, ops.api_b_url(), "/api/alerts?status=open")
    r4 = direct_get(cookie, ops.api_a_url(), "/api/alerts?status=open")
    ok3 = r3.status_code == 200 and isinstance(r3.json(), list) and len(r3.json()) == open_n
    ok4 = r4.status_code == 200 and isinstance(r4.json(), list) and len(r4.json()) == open_n
    rec.check("mixed-v332-cache-then-v340-read", ok3 and ok4, "b=%s a=%s expect=%d got_b=%s got_a=%s" % (r3.status_code, r4.status_code, open_n, len(r3.json()) if r3.status_code == 200 else -1, len(r4.json()) if r4.status_code == 200 else -1))
    # read/write traffic accepted while both versions run
    c = httpc.new_client()
    r = httpc.login(c)
    alerts = c.get(ops.edge_url() + "/api/alerts?status=open&nocache=1").json()
    target = sorted(alerts, key=lambda a: a["id"], reverse=True)[0]
    r = c.post(ops.edge_url() + "/api/alerts/%d/ack" % target["id"], json={"version": target.get("version", 1)}, headers={"Origin": ops.edge_url()})
    rec.check("mixed-ack-via-edge", r.status_code == 200 and r.json().get("alert", {}).get("status") == "acked", "status=%s" % r.status_code)
    c.close()
    inject.publish(inject.telemetry(17, "rainfall_5m", 34.0, source=tag + "-mixed"))
    ok, last = wait_db("SELECT count(*) FROM alerts WHERE site_id=17 AND raised_at > now() - interval '2 minutes'", "1", timeout=15)
    rec.check("mixed-ingest-alert", ok, "count=%s" % last)
    if ok:
        ok2, n = wait_db("SELECT count(*) FROM notifications WHERE alert_id IN (SELECT id FROM alerts WHERE site_id=17 AND raised_at > now() - interval '2 minutes')", "2", timeout=20)
        rec.check("mixed-notify", ok2, "rows=%s" % n)


def suite_rollout(rec):
    tag = "rollout-" + datetime.datetime.now().strftime("%H%M%S")
    rec.check("pre-upgrade-v332", healthz(ops.api_a_url()) == "v332" and healthz(ops.api_b_url()) == "v332", "%s/%s" % (healthz(ops.api_a_url()), healthz(ops.api_b_url())))
    c = httpc.logged_client()
    cookie = c.cookies.get("xunlu_session")
    c.close()
    load = QueryLoad(workers=6)
    writer = TelemetryWriter(rate=8.0, source=tag)
    load.start(); writer.start()
    time.sleep(3)
    try:
        ops.set_profile("v340")
        ops.build(["api-a", "api-b", "ingest", "notify"])
        ops.compose(["up", "-d", "--no-deps", "api-a"], timeout=300)
        ops.wait_healthy("api-a", 180)
        mixed_and_cache_checks(rec, tag, cookie)
        ops.compose(["up", "-d", "--no-deps", "api-b"], timeout=300)
        ops.wait_healthy("api-b", 180)
        ops.compose(["up", "-d", "--no-deps", "ingest", "notify"], timeout=300)
        ops.reload_edge()
        time.sleep(3)
    finally:
        wstats = writer.finish()
        lstats = load.finish()
    rec.check("rollout-load-traffic", lstats["total"] >= 100 and not lstats["errors"], "total=%d codes=%s errors=%d" % (lstats["total"], lstats["codes"], lstats["error_count"]))
    rec.check("rollout-no-5xx", lstats["codes"].get(500, 0) == 0 and lstats["codes"].get(502, 0) == 0 and lstats["codes"].get(503, 0) == 0 and lstats["codes"].get(504, 0) == 0, "codes=%s" % lstats["codes"])
    rec.check("rollout-post-versions", healthz(ops.api_a_url()) == "v340" and healthz(ops.api_b_url()) == "v340", "%s/%s" % (healthz(ops.api_a_url()), healthz(ops.api_b_url())))
    rec.check("rollout-no-restarts", ops.restart_count("api-a") == 0 and ops.restart_count("api-b") == 0, "api-a=%s api-b=%s" % (ops.restart_count("api-a"), ops.restart_count("api-b")))
    ok, dbn = wait_db("SELECT count(*) FROM telemetry WHERE source='%s'" % tag, str(wstats["published"]), timeout=45, interval=1.0)
    rec.check("rollout-inflight-telemetry", bool(wstats["published"]) and ok and not wstats["error"], "published=%s db=%s err=%s" % (wstats["published"], dbn, wstats["error"]))
    c = httpc.new_client()
    r = httpc.login(c)
    alerts = c.get(ops.edge_url() + "/api/alerts?status=open&nocache=1").json()
    target = sorted(alerts, key=lambda a: a["id"], reverse=True)[0]
    r = c.post(ops.edge_url() + "/api/alerts/%d/ack" % target["id"], json={"version": target.get("version", 1)}, headers={"Origin": ops.edge_url()})
    rec.check("rollout-v340-ack-through-edge", r.status_code == 200 and r.json().get("alert", {}).get("version", 0) == int(target.get("version", 1)) + 1,
              "status=%s version=%s" % (r.status_code, r.json().get("alert", {}).get("version") if r.status_code == 200 else None))
    c.close()


# ---------------------------------------------------------------- functional v3.4.0
def find_alert(site, rule_code, since_sql="now() - interval '3 minutes'"):
    return ops.psql("SELECT id FROM alerts WHERE site_id=%d AND rule_id=(SELECT id FROM rules WHERE code='%s') AND raised_at > %s ORDER BY id DESC LIMIT 1" % (site, rule_code, since_sql))


def suite_functional(rec):
    base = ops.edge_url()
    # reset only this suite's dedicated live-test site (never the seeded ids <= 180)
    ops.psql("DELETE FROM bulletins WHERE alert_id IN (SELECT id FROM alerts WHERE site_id=37 AND id>180)")
    ops.psql("DELETE FROM notifications WHERE alert_id IN (SELECT id FROM alerts WHERE site_id=37 AND id>180)")
    ops.psql("DELETE FROM alerts WHERE site_id=37 AND id>180")
    c = httpc.logged_client(user="duty03")
    r = c.get(base + "/api/me")
    rec.check("me", r.status_code == 200 and r.json().get("username") == "duty03", "status=%s" % r.status_code)
    r = c.get(base + "/api/sites")
    rec.check("sites", r.status_code == 200 and len(r.json()) == 42 and r.json()[0]["code"] == "XL01", "count=%d" % len(r.json()))
    r = c.get(base + "/api/sites/1/telemetry?metric=water_level&hours=24")
    pts = r.json().get("points", []) if r.status_code == 200 else []
    rec.check("telemetry-series", r.status_code == 200 and len(pts) >= 100, "points=%d" % len(pts))
    r = c.get(base + "/api/alerts?status=all&nocache=1")
    all_alerts = r.json() if r.status_code == 200 else []
    rec.check("alerts-seeded-and-live", r.status_code == 200 and len([a for a in all_alerts if a["status"] == "acked"]) >= 120, "all=%d" % len(all_alerts))

    # merge window: same site + same rule within 30 minutes merges into one alert
    t0 = inject.now_utc()
    inject.publish(inject.telemetry(37, "rainfall_5m", 35.0, ts=t0, source="func-merge"))
    end = time.time() + 12
    aid = None
    while time.time() < end:
        aid = ops.psql("SELECT id FROM alerts WHERE site_id=37 AND rule_id=1 AND raised_at > now() - interval '2 minutes' ORDER BY id DESC LIMIT 1")
        if aid.isdigit():
            break
        time.sleep(0.3)
    rec.check("merge-first-alert", aid.isdigit(), "alert_id=%s" % aid)
    inject.publish(inject.telemetry(37, "rainfall_5m", 36.0, ts=t0 + datetime.timedelta(minutes=2), source="func-merge"))
    ok, row = wait_db("SELECT occurrences||'/'||version||'/'||status FROM alerts WHERE id=" + (aid or "0"), "2/2/open", timeout=15)
    rec.check("merge-second-occurrence", ok, "occurrences/version/status=%s" % row)
    ok, cnt = wait_db("SELECT count(*) FROM alerts WHERE site_id=37 AND rule_id=1", "1", timeout=8)
    rec.check("merge-single-alert-row", ok, "rows=%s" % cnt)
    ok, ncnt = wait_db("SELECT count(*) FROM notifications WHERE alert_id=" + (aid or "0"), "2", timeout=15)
    rec.check("merge-notify-once", ok, "rows=%s" % ncnt)

    # acknowledgement: optimistic version, pinned bulletin snapshot, not overwritable
    rc = c.post(base + "/api/alerts/%s/ack" % aid, json={"version": 9}, headers={"Origin": base})
    rec.check("ack-version-conflict", rc.status_code == 409 and rc.json().get("error") == "version_conflict", "status=%s body=%s" % (rc.status_code, rc.text[:120]))
    r = c.post(base + "/api/alerts/%s/ack" % aid, json={"version": 2}, headers={"Origin": base})
    body = r.json() if r.status_code == 200 else {}
    rec.check("ack-version-to-v3", r.status_code == 200 and body.get("alert", {}).get("version") == 3 and body.get("bulletin_id", 0) > 0,
              "status=%s version=%s bulletin=%s" % (r.status_code, body.get("alert", {}).get("version"), body.get("bulletin_id")))
    bid = body.get("bulletin_id")
    r2 = c.post(base + "/api/alerts/%s/ack" % aid, json={}, headers={"Origin": base})
    rec.check("ack-not-overwritable", r2.status_code == 409 and r2.json().get("error") == "already_acked", "status=%s" % r2.status_code)
    r3 = c.post(base + "/api/alerts/%s/ack" % aid, json={"version": 1}, headers={"Origin": base})
    rec.check("ack-not-overwritable-again", r3.status_code == 409, "status=%s" % r3.status_code)
    bulletin_before = None
    if bid:
        rb = c.get(base + "/api/bulletins/%d" % bid)
        bb = rb.json() if rb.status_code == 200 else {}
        bulletin_before = bb.get("body")
        rec.check("bulletin-pinned-version", rb.status_code == 200 and bb.get("alert_version") == 3 and (bb.get("body") or {}).get("alert_version") == 3 and (bb.get("body") or {}).get("acked_by") == "duty03",
                  "status=%s alert_version=%s" % (rb.status_code, bb.get("alert_version")))
        read_only = ops.psql("SELECT count(*) FROM pg_tables WHERE tablename='bulletins'")
        rec.check("bulletin-table-present", read_only == "1", "tables=%s" % read_only)
    # acked alert is immutable inside the merge window; bulletin snapshot unchanged
    inject.publish(inject.telemetry(37, "rainfall_5m", 37.0, ts=t0 + datetime.timedelta(minutes=5), source="func-merge"))
    time.sleep(2.5)
    ok, row = wait_db("SELECT occurrences||'/'||version||'/'||status||'/'||acked_by FROM alerts WHERE id=" + (aid or "0"), "2/3/acked/duty03", timeout=8)
    rec.check("acked-immutable-in-window", ok, "row=%s" % row)
    if bid:
        bb2 = c.get(base + "/api/bulletins/%d" % bid).json()
        rec.check("bulletin-unchanged-after-events", bb2.get("body") == bulletin_before and bb2.get("alert_version") == 3, "version=%s" % bb2.get("alert_version"))
    # after the 30 minute window a fresh alert is raised
    inject.publish(inject.telemetry(37, "rainfall_5m", 38.0, ts=t0 + datetime.timedelta(minutes=45), source="func-merge"))
    end = time.time() + 12
    aid2 = None
    while time.time() < end:
        aid2 = ops.psql("SELECT id FROM alerts WHERE site_id=37 AND rule_id=1 AND raised_at > (timestamptz '%s' + interval '40 minutes')" % t0.strftime("%Y-%m-%dT%H:%M:%S+00:00"))
        if aid2.isdigit():
            break
        time.sleep(0.3)
    rec.check("merge-window-expiry-new-alert", aid2.isdigit() and aid2 != aid, "first=%s second=%s" % (aid, aid2))
    if aid2.isdigit():
        ok, ncnt2 = wait_db("SELECT count(*) FROM notifications WHERE alert_id=" + aid2, "2", timeout=15)
        rec.check("new-alert-notify", ok, "rows=%s" % ncnt2)

    # Redis cache: versioned key, self-healing on corrupt payload, ignores old key
    ops.redis("FLUSHALL")
    r = c.get(base + "/api/alerts?status=open")
    keys = ops.redis("KEYS", "xunlu:alerts:open:*")
    rec.check("cache-v340-key", r.status_code == 200 and keys.strip() == "xunlu:alerts:open:v340", "status=%s keys=%s" % (r.status_code, keys.replace("\n", ",")))
    ops.redis("SET", "xunlu:alerts:open:v1", "not-json")
    open_n = min(int(ops.psql("SELECT count(*) FROM alerts WHERE status='open'")), 200)
    r = c.get(base + "/api/alerts?status=open&nocache=1")
    rec.check("cache-ignores-legacy-key", r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == open_n, "status=%s count=%s expect=%s" % (r.status_code, len(r.json()) if r.status_code == 200 else -1, open_n))
    ops.redis("SET", "xunlu:alerts:open:v340", "corrupt-payload")
    r = c.get(base + "/api/alerts?status=open")
    rec.check("cache-self-heal", r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == open_n, "status=%s count=%s expect=%s" % (r.status_code, len(r.json()) if r.status_code == 200 else -1, open_n))

    # trusted proxy boundary: forged forwarding headers from a direct peer are ignored
    edge_host = ops.edge_url().split("://", 1)[1]
    for name, api in (("api-a", ops.api_a_url()), ("api-b", ops.api_b_url())):
        d = httpc.new_client()
        r = d.post(api + "/api/login", json={"username": "duty01", "password": httpc.DEMO_PASSWORD},
                   headers={"Origin": "http://evil.example", "X-Forwarded-Host": edge_host, "X-Forwarded-Proto": "http"})
        rec.check("forged-forwarded-rejected-" + name, r.status_code == 403, "status=%s" % r.status_code)
        r = d.post(api + "/api/login", json={"username": "duty01", "password": httpc.DEMO_PASSWORD},
                   headers={"Host": edge_host, "Origin": "http://evil.example", "X-Forwarded-Host": edge_host, "X-Forwarded-Proto": "http"})
        rec.check("forged-forwarded-host-spoof-rejected-" + name, r.status_code == 403, "status=%s" % r.status_code)
        r = d.post(api + "/api/login", json={"username": "duty01", "password": httpc.DEMO_PASSWORD},
                   headers={"Origin": ops.edge_url(), "X-Forwarded-Host": edge_host, "X-Forwarded-Proto": "http"})
        rec.check("forged-forwarded-legit-origin-rejected-" + name, r.status_code == 403, "status=%s" % r.status_code)
        d.close()
    d = httpc.new_client()
    r = d.post(base + "/api/login", json={"username": "duty01", "password": httpc.DEMO_PASSWORD},
               headers={"Origin": "http://evil.example", "X-Forwarded-Host": edge_host, "X-Forwarded-Proto": "http"})
    rec.check("forged-via-edge-rejected", r.status_code == 403, "status=%s" % r.status_code)
    d.close()
    # legit browser-style login through the edge still works
    d = httpc.new_client()
    r = httpc.login(d)
    rec.check("edge-login-ok", r.status_code == 200, "status=%s" % r.status_code)
    d.close()
    rec.check("functional-healthz", healthz(ops.api_a_url()) == "v340" and healthz(ops.api_b_url()) == "v340", "%s/%s" % (healthz(ops.api_a_url()), healthz(ops.api_b_url())))
    c.close()


# ---------------------------------------------------------------- migration race
def suite_race(rec):
    ops.psql("DROP TABLE IF EXISTS alert_ack_events")
    ops.psql("DROP INDEX IF EXISTS idx_telemetry_site_ts")
    ops.psql("ALTER TABLE alerts DROP COLUMN IF EXISTS version")
    ops.psql("DELETE FROM schema_migrations WHERE version='3.4.0'")
    rec.check("race-reset-rows", ops.psql("SELECT count(*) FROM alerts") == "180" or int(ops.psql("SELECT count(*) FROM alerts")) >= 180, ops.psql("SELECT count(*) FROM alerts"))
    ops.compose(["up", "-d", "--no-deps", "--force-recreate", "api-a", "api-b"], timeout=180)
    t0 = time.time()
    ok = False
    while time.time() - t0 < 150:
        if ops.health_of("api-a") == "healthy" and ops.health_of("api-b") == "healthy":
            ok = True
            break
        time.sleep(1.5)
    elapsed = time.time() - t0
    rec.check("race-both-healthy", ok, "elapsed=%.1fs api-a=%s api-b=%s" % (elapsed, ops.health_of("api-a"), ops.health_of("api-b")))
    ra, rb = ops.restart_count("api-a"), ops.restart_count("api-b")
    rec.check("race-no-restarts", ra == 0 and rb == 0, "api-a=%s api-b=%s" % (ra, rb))
    la, lb = ops.logs("api-a", 300), ops.logs("api-b", 300)
    rec.check("race-no-migration-errors", "migration failed" not in la and "migration failed" not in lb, "failed-markers=%s" % (("migration failed" in la) or ("migration failed" in lb)))
    rows = ops.psql("SELECT version FROM schema_migrations ORDER BY version")
    rec.check("race-marker-once", rows.split("\n") == ["3.3.2", "3.4.0"], rows.replace("\n", ","))
    dflt = ops.psql("SELECT column_default||'/'||is_nullable FROM information_schema.columns WHERE table_name='alerts' AND column_name='version'")
    rec.check("race-version-column", dflt == "1/NO", dflt)
    vers = ops.psql("SELECT COALESCE(string_agg(DISTINCT version::text, ','), '') FROM alerts WHERE id<=180")
    rec.check("race-backfill", vers == "1", vers)
    tbl = ops.psql("SELECT count(*) FROM information_schema.tables WHERE table_name='alert_ack_events'")
    idx = ops.psql("SELECT count(*) FROM pg_indexes WHERE indexname='idx_telemetry_site_ts'")
    rec.check("race-ddl-objects", tbl == "1" and idx == "1", "table=%s index=%s" % (tbl, idx))


# ---------------------------------------------------------------- notify crash safety
def suite_notify(rec):
    if ops.health_of("notify") != "healthy" and ops.container_id("notify") is None:
        ops.compose(["up", "-d", "--no-deps", "notify"], timeout=120)
    cid = ops.container_id("notify")
    rec.check("notify-start", cid is not None, "container=%s" % cid)
    tag = "kill-" + datetime.datetime.now().strftime("%H%M%S")
    sites = [33, 34, 35, 36, 38, 39, 40, 41]
    base = inject.now_utc() + datetime.timedelta(seconds=10)
    published = 0

    def killer():
        for _ in range(26):
            cur = ops.container_id("notify")
            if not cur:
                break
            subprocess.run(["docker", "kill", cur], capture_output=True, timeout=20)
            time.sleep(0.05)
            subprocess.run(["docker", "start", cur], capture_output=True, timeout=20)
            time.sleep(0.12)

    kt = threading.Thread(target=killer, daemon=True)
    kt.start()
    time.sleep(0.2)
    for i, site in enumerate(sites):
        inject.publish(inject.telemetry(site, "rainfall_5m", 35.0 + i * 0.1, ts=base + datetime.timedelta(seconds=i * 2), source=tag))
        published += 1
        time.sleep(0.12)
    kt.join(timeout=30)
    if not ops.container_id("notify"):
        ops.compose(["up", "-d", "--no-deps", "notify"], timeout=120)
    rec.check("notify-killer-ran", published == 8, "published=%d" % published)

    # every accepted alert must end with exactly one notification per channel
    end = time.time() + 75
    stable = 0
    last_total = -1
    total = 0
    while time.time() < end:
        al = ops.psql("SELECT count(*) FROM alerts WHERE raised_at >= timestamptz '%s' - interval '5 seconds' AND site_id IN (%s) AND value >= 35 AND value < 50" % (base.strftime("%Y-%m-%dT%H:%M:%S+00:00"), ",".join(str(s) for s in sites)))
        total = int(ops.psql("SELECT count(*) FROM notifications WHERE alert_id IN (SELECT id FROM alerts WHERE raised_at >= timestamptz '%s' - interval '5 seconds' AND site_id IN (%s) AND value >= 35 AND value < 50)" % (base.strftime("%Y-%m-%dT%H:%M:%S+00:00"), ",".join(str(s) for s in sites))))
        if int(al) >= 8 and total == int(al) * 2:
            if total == last_total:
                stable += 1
            else:
                stable = 0
            last_total = total
            if stable >= 2:
                break
        else:
            stable = 0
        time.sleep(1.5)
    window = "raised_at >= timestamptz '%s' - interval '5 seconds' AND site_id IN (%s) AND value >= 35 AND value < 50" % (base.strftime("%Y-%m-%dT%H:%M:%S+00:00"), ",".join(str(s) for s in sites))
    alerts_ok = ops.psql("SELECT count(*) FROM alerts WHERE " + window)
    notif_ok = ops.psql("SELECT count(*) FROM notifications WHERE alert_id IN (SELECT id FROM alerts WHERE " + window + ")")
    rec.check("notify-accepted-alerts-stored", alerts_ok == "8", "alerts=%s" % alerts_ok)
    rec.check("notify-exactly-two-per-alert", notif_ok == str(int(alerts_ok or 0) * 2) and notif_ok == "16", "notifications=%s" % notif_ok)
    missing = ops.psql("SELECT COALESCE(string_agg(a.id::text, ','), '') FROM alerts a LEFT JOIN notifications n ON n.alert_id=a.id WHERE " + window + " GROUP BY a.id HAVING count(n.id) <> 2")
    rec.check("notify-no-loss-no-extra", missing == "", "offending=" + missing)
    dup = ops.psql("SELECT count(*) FROM (SELECT alert_id, channel FROM notifications GROUP BY alert_id, channel HAVING count(*) > 1) x")
    rec.check("notify-unique-pairs", dup == "0", "duplicate-pairs=%s" % dup)
    alive = False
    for _ in range(30):
        cid2 = ops.container_id("notify")
        if cid2:
            info = ops.inspect_container(cid2)
            if info and info.get("State", {}).get("Running"):
                alive = True
                break
        time.sleep(0.5)
    rec.check("notify-alive", alive, "container=%s" % ops.container_id("notify"))


# ---------------------------------------------------------------- SSE
def suite_sse(rec):
    c = httpc.logged_client(user="duty04")
    sse = httpc.SSE(cookie_value=c.cookies.get("xunlu_session"), base_url=ops.edge_url(), timeout=6)
    elapsed, eof, buf = sse.wait_for(b"event: hello", 4.0)
    rec.check("sse-hello-fast", b"event: hello" in buf and elapsed < 2.0, "elapsed=%.2fs" % elapsed)
    t0 = time.time()
    inject.publish(inject.telemetry(18, "rainfall_5m", 35.2, source="sse-check"))
    elapsed, eof, buf = sse.wait_for(b'"site_id":18', 4.0)
    latency = time.time() - t0
    rec.check("sse-alert-unbuffered", b"event: alert" in buf and b'"site_id":18' in buf and latency <= 2.0, "latency=%.3fs eof=%s" % (latency, eof))
    data, closed = sse.read_for(17.0)
    rec.check("sse-heartbeat-and-stays-open", b": keep-alive" in data and not closed, "heartbeat=%s closed=%s bytes=%d" % (b": keep-alive" in data, closed, len(data)))
    sse.close()
    c.close()


# ---------------------------------------------------------------- load
async def _query_worker(i, stop_at, latencies, codes, errors, lock):
    async with httpx.AsyncClient(timeout=15) as client:
        base = ops.edge_url()
        r = await client.post(base + "/api/login", json={"username": "duty0%d" % ((i % 8) + 1), "password": httpc.DEMO_PASSWORD}, headers={"Origin": base})
        if r.status_code != 200:
            with lock:
                errors.append("login:%s" % r.status_code)
            return
        mix = ["/api/alerts?status=open", "/api/sites", "/api/sites/%d/telemetry?metric=water_level&hours=24" % ((i % 42) + 1), "/api/bulletins", "/api/alerts?status=all&nocache=1"]
        n = i
        while time.time() < stop_at:
            path = mix[n % len(mix)]
            n += 1
            q0 = time.time()
            try:
                r = await client.get(base + path)
                q1 = time.time()
                with lock:
                    codes[r.status_code] = codes.get(r.status_code, 0) + 1
                    latencies.append((q1 - q0) * 1000.0)
            except Exception as exc:
                with lock:
                    errors.append(type(exc).__name__)
            await asyncio.sleep(0.17)


def suite_load(rec, seconds=180):
    tag = "load-" + datetime.datetime.now().strftime("%H%M%S")
    latencies = []
    codes = {}
    errors = []
    lock = threading.Lock()
    stop_at = time.time() + seconds
    cmd = ["docker", "compose", "--env-file", str(ops.PROFILE_ENV), "-f", str(ops.STARTER / "compose.yml"), "exec", "-T", "sim",
           "xunlu-sim", "load", "--writers", "50", "--rate", "2", "--seconds", str(seconds), "--source", tag, "--metric", "rainfall_5m", "--value", "5.0"]
    sim = subprocess.Popen(cmd, cwd=str(ops.STARTER), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")

    async def run_all():
        tasks = [asyncio.create_task(_query_worker(i, stop_at, latencies, codes, errors, lock)) for i in range(20)]
        await asyncio.gather(*tasks)

    t0 = time.time()
    asyncio.run(run_all())
    out, err = sim.communicate(timeout=90)
    elapsed = time.time() - t0
    sim_json = None
    for line in reversed((out or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            sim_json = json.loads(line)
            break
    lat_sorted = sorted(latencies)
    def pct(p):
        if not lat_sorted:
            return -1
        idx = min(len(lat_sorted) - 1, int(round((p / 100.0) * (len(lat_sorted) - 1))))
        return round(lat_sorted[idx], 1)
    p50, p95, p99 = pct(50), pct(95), pct(99)
    total = len(latencies)
    s5 = sum(v for k, v in codes.items() if k >= 500)
    rps = round(total / elapsed, 1) if elapsed > 0 else 0
    rec.check("load-sim-completed", sim.returncode == 0 and sim_json is not None and sim_json.get("published", 0) > 0, "exit=%s published=%s" % (sim.returncode, (sim_json or {}).get("published")))
    min_requests = max(500, int(seconds * 50))
    rec.check("load-requests", total >= min_requests, "requests=%d(>=%d) rps=%.1f elapsed=%.1fs" % (total, min_requests, rps, elapsed))
    rec.check("load-no-5xx", s5 == 0 and not errors, "codes=%s errors=%d %s" % (codes, len(errors), errors[:3]))
    rec.check("load-api-p95", 0 < p95 <= 300.0, "p50=%.1fms p95=%.1fms p99=%.1fms" % (p50, p95, p99))
    published = (sim_json or {}).get("published", 0)
    ok, dbn = wait_db("SELECT count(*) FROM telemetry WHERE source='%s'" % tag, str(published), timeout=60, interval=1.5)
    rec.check("load-telemetry-ingested", ok and published > 0, "published=%s db=%s" % (published, dbn))
    load_result = {"elapsed_s": round(elapsed, 1), "writers": 50, "writer_rate_per_s": 2, "published": published, "requests": total, "rps": rps, "codes": codes,
                   "errors": len(errors), "p50_ms": p50, "p95_ms": p95, "p99_ms": p99, "p95_limit_ms": 300, "source": tag}
    (EVID / "03-load.json").write_text(json.dumps(load_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return load_result


# ---------------------------------------------------------------- rollback
def suite_rollback(rec):
    # reset this suite's dedicated live-test site so reruns are deterministic
    ops.psql("DELETE FROM bulletins WHERE alert_id IN (SELECT id FROM alerts WHERE site_id=20 AND id>180)")
    ops.psql("DELETE FROM notifications WHERE alert_id IN (SELECT id FROM alerts WHERE site_id=20 AND id>180)")
    ops.psql("DELETE FROM alerts WHERE site_id=20 AND id>180")
    before = ops.psql("SELECT (SELECT count(*) FROM alerts)||'/'||(SELECT count(*) FROM bulletins)||'/'||(SELECT count(*) FROM notifications)")
    tag = "rollback-" + datetime.datetime.now().strftime("%H%M%S")
    load = QueryLoad(workers=6)
    writer = TelemetryWriter(rate=6.0, source=tag)
    load.start(); writer.start()
    time.sleep(2)
    try:
        ops.rollback()
        time.sleep(3)
    finally:
        wstats = writer.finish()
        lstats = load.finish()
    rec.check("rollback-no-errors", lstats["total"] >= 80 and not lstats["errors"], "total=%d codes=%s errors=%d" % (lstats["total"], lstats["codes"], lstats["error_count"]))
    rec.check("rollback-no-5xx", not any(k >= 500 for k in lstats["codes"] if isinstance(k, int)), "codes=%s" % lstats["codes"])
    rec.check("rollback-versions-v332", healthz(ops.api_a_url()) == "v332" and healthz(ops.api_b_url()) == "v332", "%s/%s" % (healthz(ops.api_a_url()), healthz(ops.api_b_url())))
    rec.check("rollback-no-restarts", ops.restart_count("api-a") == 0 and ops.restart_count("api-b") == 0, "api-a=%s api-b=%s" % (ops.restart_count("api-a"), ops.restart_count("api-b")))
    after = ops.psql("SELECT (SELECT count(*) FROM alerts)||'/'||(SELECT count(*) FROM bulletins)||'/'||(SELECT count(*) FROM notifications)")
    rec.check("rollback-data-preserved", after == before, "before=%s after=%s" % (before, after))
    ok, dbn = wait_db("SELECT count(*) FROM telemetry WHERE source='%s'" % tag, str(wstats["published"]), timeout=45, interval=1.0)
    rec.check("rollback-inflight-telemetry", bool(wstats["published"]) and ok, "published=%s db=%s err=%s" % (wstats["published"], dbn, wstats["error"]))
    c = httpc.logged_client(user="duty05")
    base = ops.edge_url()
    r = c.get(base + "/api/alerts?status=all&nocache=1")
    rec.check("rollback-reads-fine", r.status_code == 200 and len(r.json()) >= 180, "status=%s count=%s" % (r.status_code, len(r.json()) if r.status_code == 200 else -1))
    alerts = c.get(base + "/api/alerts?status=open&nocache=1").json()
    target = sorted(alerts, key=lambda a: a["id"], reverse=True)[0]
    r = c.post(base + "/api/alerts/%d/ack" % target["id"], json={"version": target.get("version", 1)}, headers={"Origin": base})
    rec.check("rollback-ack-ok", r.status_code == 200 and r.json().get("alert", {}).get("status") == "acked", "status=%s" % r.status_code)
    r2 = c.post(base + "/api/alerts/%d/ack" % target["id"], json={}, headers={"Origin": base})
    rec.check("rollback-ack-not-overwritable", r2.status_code == 409, "status=%s" % r2.status_code)
    c.close()
    inject.publish(inject.telemetry(20, "rainfall_5m", 34.0, ts=inject.now_utc() + datetime.timedelta(seconds=5), source=tag + "-alert"))
    end = time.time() + 15
    aid = None
    while time.time() < end:
        aid = ops.psql("SELECT id FROM alerts WHERE site_id=20 AND rule_id=1 AND raised_at > now() - interval '2 minutes' ORDER BY id DESC LIMIT 1")
        if aid.isdigit():
            break
        time.sleep(0.3)
    rec.check("rollback-new-alert", aid.isdigit(), "alert_id=%s" % aid)
    if aid.isdigit():
        ok, n = wait_db("SELECT count(*) FROM notifications WHERE alert_id=" + aid, "2", timeout=20)
        rec.check("rollback-notify", ok, "rows=%s" % n)
    c = httpc.logged_client(user="duty06")
    sse = httpc.SSE(cookie_value=c.cookies.get("xunlu_session"), base_url=ops.edge_url(), timeout=6)
    elapsed, eof, buf = sse.wait_for(b"event: hello", 4.0)
    sse.close(); c.close()
    rec.check("rollback-sse-hello", b"event: hello" in buf and elapsed < 2.0, "elapsed=%.2fs" % elapsed)


SUITES = {
    "baseline": suite_baseline,
    "rollout": suite_rollout,
    "functional": suite_functional,
    "race": suite_race,
    "notify": suite_notify,
    "sse": suite_sse,
    "browser": None,
    "load": suite_load,
    "rollback": suite_rollback,
}


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="all", help="all or comma separated: " + ",".join(SUITES))
    ap.add_argument("--json", default=str(EVID / "03-results.json"))
    ap.add_argument("--load-seconds", type=int, default=180)
    ap.add_argument("--merge", default="", help="merge the requested suites into an existing results json")
    args = ap.parse_args()
    EVID.mkdir(parents=True, exist_ok=True)
    requested = list(SUITES) if args.suite == "all" else [s.strip() for s in args.suite.split(",") if s.strip()]
    all_items = []
    failures = []
    started = time.time()
    merged_from = None
    if args.merge:
        mp = Path(args.merge)
        if mp.exists():
            old = json.loads(mp.read_text(encoding="utf-8"))
            merged_from = [c for c in old.get("checks", []) if c.get("suite") not in requested]
            all_items.extend(merged_from)
    for name in requested:
        rec = Recorder(name)
        print("==== suite: %s" % name, flush=True)
        try:
            if name == "browser":
                res = browser_checks.run(verbose=True)
                for item in res:
                    rec.check(item["name"], item["ok"], item["detail"] + " | " + item.get("evidence", ""))
            elif name == "load":
                suite_load(rec, seconds=args.load_seconds)
            else:
                SUITES[name](rec)
        except Exception as exc:
            import traceback
            rec.check("suite-exception", False, type(exc).__name__ + ": " + str(exc)[:300])
            print(traceback.format_exc(), flush=True)
        all_items.extend(rec.items)
        failures.extend(rec.failed())
        print("---- suite %s: %d/%d passed" % (name, len(rec.items) - len(rec.failed()), len(rec.items)), flush=True)
    failures = [c for c in all_items if not c["ok"]]
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "suites": requested,
        "merged_suites_from_previous_run": sorted(set(c.get("suite") for c in (merged_from or []))),
        "duration_seconds": round(time.time() - started, 1),
        "total_checks": len(all_items),
        "passed": len(all_items) - len(failures),
        "failed": len(failures),
        "checks": all_items,
    }
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("VERIFY %s (%d/%d checks, %.1fs) -> %s" % ("OK" if not failures else "FAILED", len(all_items) - len(failures), len(all_items), payload["duration_seconds"], args.json))
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()