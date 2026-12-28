#!/usr/bin/env python3
"""Browser interaction checks for the duty dashboard (Chromium via Playwright)."""
import json
import sys
import time
from pathlib import Path

import inject
import ops


def run(verbose=True):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    from playwright.sync_api import sync_playwright

    evidence_dir = ops.REPO_ROOT / "evidence" / "browser"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    results = []
    states = []

    def check(name, ok, detail="", evidence=""):
        detail = "".join(ch if (32 <= ord(ch) < 0xE000 or ch == "\n") else "?" for ch in str(detail))[:400]
        results.append({"name": name, "ok": bool(ok), "detail": detail, "evidence": evidence})
        line = "AC=AC3 | item=%s | expected=%s | actual=%s | evidence=%s" % (name, name, str(detail)[:220], evidence)
        states.append(line)
        if verbose:
            print("[%s] browser:%s %s" % ("PASS" if ok else "FAIL", name, ("- " + str(detail)[:200]) if detail else ""))
        return bool(ok)

    def wait_until(fn, timeout, interval=0.1):
        end = time.time() + timeout
        last = None
        while time.time() < end:
            try:
                last = fn()
                if last:
                    return last
            except Exception as exc:
                last = exc
            time.sleep(interval)
        return None

    page_errors = []
    console_errors = []
    outage_window = {"on": False}

    p = sync_playwright().start()
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={"width": 1360, "height": 980}, locale="zh-CN")
    page = ctx.new_page()
    page.on("pageerror", lambda e: page_errors.append(str(e)))

    def on_console(msg):
        if msg.type == "error":
            text = msg.text
            # The unauthenticated /api/me probe and the deliberate wrong-password
            # attempt are expected to answer 401; browsers log failed resources.
            if "401" in text or "Unauthorized" in text:
                return
            if outage_window["on"] and ("Failed to load resource" in text or "ERR_CONNECTION" in text or "EventSource" in text):
                return
            console_errors.append(text)

    page.on("console", on_console)
    base = ops.edge_url()
    try:
        # reset only the dedicated live-test sites (never the seeded ids <= 180)
        ops.psql("DELETE FROM bulletins WHERE alert_id IN (SELECT id FROM alerts WHERE site_id IN (31,32) AND id > 180)")
        ops.psql("DELETE FROM notifications WHERE alert_id IN (SELECT id FROM alerts WHERE site_id IN (31,32) AND id > 180)")
        ops.psql("DELETE FROM alerts WHERE site_id IN (31,32) AND id > 180")
        page.goto(base + "/", wait_until="domcontentloaded", timeout=20000)
        page.wait_for_selector("#username", timeout=15000)
        page.screenshot(path=str(evidence_dir / "browser-login.png"))
        check("login-form-visible", page.is_visible("#username") and page.is_visible("#password") and page.is_visible("#login-btn"), "login form rendered", "browser/browser-login.png")

        # wrong password first: error message must be exposed as text
        page.fill("#username", "duty09")
        page.fill("#password", "wrong-password")
        page.click("#login-btn")
        err_visible = wait_until(lambda: page.is_visible("[data-testid='login-error']"), 6)
        check("login-error-text", bool(err_visible), "wrong password rejected with visible error text", "browser/browser-login.png")

        page.fill("#password", "duty-demo-2026")
        page.click("#login-btn")
        page.wait_for_selector("[data-testid='alert-list']", timeout=15000)
        ok_banner = wait_until(lambda: "实时连接正常" in page.inner_text("[data-testid='conn-banner']"), 8)
        check("sse-online-banner", bool(ok_banner), page.inner_text("[data-testid='conn-banner']"), "browser/browser-dashboard.png")
        page.screenshot(path=str(evidence_dir / "browser-dashboard.png"))

        def card_ids():
            return page.eval_on_selector_all("[data-testid='alert-card']", "els => els.map(e => e.getAttribute('data-alert-id'))")

        initial_ids = set(card_ids())
        check("dashboard-lists-alerts", len(initial_ids) > 0, "visible cards=" + str(len(initial_ids)), "browser/browser-dashboard.png")

        # filter by severity text: the label itself is text, not colour only
        page.select_option("#filter-severity", "红色预警")
        page.wait_for_timeout(300)
        sev_texts = page.eval_on_selector_all("[data-testid='alert-severity']", "els => els.map(e => e.textContent.trim())")
        check("filter-severity", len(sev_texts) > 0 and set(sev_texts) == {"红色预警"}, "red labels=%d" % len(sev_texts), "browser/browser-dashboard.png")
        page.select_option("#filter-status", "acked")
        page.wait_for_timeout(300)
        acked_states = page.eval_on_selector_all("[data-testid='alert-card']", "els => els.map(e => e.getAttribute('data-status'))")
        check("filter-status", len(acked_states) > 0 and set(acked_states) == {"acked"}, "acked cards=%d" % len(acked_states), "browser/browser-dashboard.png")
        page.select_option("#filter-status", "all")
        page.select_option("#filter-severity", "all")
        page.wait_for_timeout(300)
        # Snapshot the visible cards in the same filter state used for the live check
        # (otherwise historical acked cards appear after the reset and look 'new').
        initial_ids = set(card_ids())

        # live alert over SSE: publish and measure until the card is on screen
        t0 = time.time()
        inject.publish(inject.telemetry(31, "rainfall_5m", 35.0, source="browser-live"))
        new_id = wait_until(lambda: next(iter(set(card_ids()) - initial_ids), None), 4.0, 0.05)
        latency = time.time() - t0
        check("live-alert-on-screen", new_id is not None and latency <= 2.0, "alert_id=%s latency=%.3fs" % (new_id, latency), "browser/browser-dashboard.png")
        if new_id:
            page.wait_for_selector("[data-testid='alert-card'][data-alert-id='%s']" % new_id, timeout=3000)
            card_text = page.inner_text("[data-testid='alert-card'][data-alert-id='%s']" % new_id)
            check("live-alert-content", "XL31" in card_text and "未确认" in card_text, card_text.replace("\n", " ")[:160], "browser/browser-dashboard.png")

            # keyboard-only acknowledgement: focus button, press Enter
            btn = page.locator("[data-testid='alert-card'][data-alert-id='%s'] [data-testid='ack-btn']" % new_id)
            btn.focus()
            focused = page.evaluate("() => document.activeElement && document.activeElement.getAttribute('data-testid')")
            check("ack-button-focusable", focused == "ack-btn", "activeElement=%s" % focused, "browser/browser-dashboard.png")
            page.keyboard.press("Enter")
            acked = wait_until(lambda: page.get_attribute("[data-testid='alert-card'][data-alert-id='%s']" % new_id, "data-status") == "acked", 8)
            status_text = page.inner_text("[data-testid='alert-card'][data-alert-id='%s'] [data-testid='alert-status']" % new_id) if acked else ""
            check("ack-keyboard", bool(acked) and status_text == "已确认", "status_text=%s" % status_text, "browser/browser-acked.png")
            page.wait_for_timeout(600)
            page.screenshot(path=str(evidence_dir / "browser-acked.png"))
            acked_meta = page.locator("[data-testid='alert-card'][data-alert-id='%s'] [data-testid='acked-meta']" % new_id).inner_text()
            check("acked-meta-text", "duty09" in acked_meta and "确认人" in acked_meta, acked_meta[:120], "browser/browser-acked.png")

            # bulletin snapshot carries the confirmed version and is read-only
            bulletin = page.locator("[data-testid='bulletin-item']").first
            b_text = bulletin.inner_text()
            b_ver = bulletin.get_attribute("data-alert-version")
            check("bulletin-version-pinned", b_ver == "2" and "XL31" in b_text and "v2" in b_text, "version=%s text=%s" % (b_ver, b_text.replace("\n", " ")[:140]), "browser/browser-acked.png")
            readonly = page.locator("[data-testid='bulletin-panel'] input, [data-testid='bulletin-panel'] button, [data-testid='bulletin-panel'] select, [data-testid='bulletin-panel'] textarea").count()
            check("bulletin-readonly", readonly == 0, "editable controls=%d" % readonly, "browser/browser-acked.png")
        else:
            check("live-alert-content", False, "no new card", "browser/browser-dashboard.png")
            check("ack-keyboard", False, "skipped, no new card", "")
            check("bulletin-version-pinned", False, "skipped, no new card", "")
            check("bulletin-readonly", False, "skipped, no new card", "")

        # forced edge outage: banner must report the broken link, and alerts created
        # during the outage must be backfilled exactly once after reconnection
        ids_before_outage = set(card_ids())
        outage_window["on"] = True
        ops.compose(["stop", "edge"], timeout=60)
        down_banner = wait_until(lambda: "连接中断" in page.inner_text("[data-testid='conn-banner']"), 8)
        check("offline-banner", bool(down_banner), page.inner_text("[data-testid='conn-banner']"), "browser/browser-offline.png")
        page.screenshot(path=str(evidence_dir / "browser-offline.png"))
        inject.publish(inject.telemetry(32, "rainfall_5m", 36.5, source="browser-outage"))
        time.sleep(2.5)
        outage_alert = ops.psql("SELECT id FROM alerts WHERE site_id=32 AND raised_at > now() - interval '2 minutes' ORDER BY id DESC LIMIT 1")
        check("outage-alert-stored", outage_alert.isdigit(), "alert_id=" + outage_alert, "")
        ops.compose(["start", "edge"], timeout=60)
        ops.wait_healthy("edge", 90)
        t_up = time.time()
        recovered_id = wait_until(lambda: next(iter(set(card_ids()) - ids_before_outage), None), 12.0, 0.1)
        reconnect_sec = time.time() - t_up
        check("backfill-after-reconnect", recovered_id is not None and reconnect_sec <= 10.0, "alert_id=%s reconnect=%.2fs" % (recovered_id, reconnect_sec), "browser/browser-recovered.png")
        page.wait_for_timeout(400)
        page.screenshot(path=str(evidence_dir / "browser-recovered.png"))
        banner_after = wait_until(lambda: "实时连接正常" in page.inner_text("[data-testid='conn-banner']"), 8)
        check("online-banner-restored", bool(banner_after), page.inner_text("[data-testid='conn-banner']"), "browser/browser-recovered.png")
        outage_window["on"] = False

        ids_after = card_ids()
        check("no-duplicate-cards", len(ids_after) == len(set(ids_after)), "cards=%d unique=%d" % (len(ids_after), len(set(ids_after))), "browser/browser-recovered.png")
        if outage_alert.isdigit():
            check("outage-card-visible", outage_alert in set(ids_after), "alert_id=%s present=%s" % (outage_alert, outage_alert in set(ids_after)), "browser/browser-recovered.png")
        else:
            check("outage-card-visible", False, "no outage alert", "")

        check("no-unhandled-pageerror", len(page_errors) == 0, "pageerrors=%d %s" % (len(page_errors), page_errors[:2]), "")
        check("no-console-errors", len(console_errors) == 0, "console_errors=%d %s" % (len(console_errors), console_errors[:2]), "")
    finally:
        try:
            if ops.health_of("edge") != "healthy":
                ops.compose(["start", "edge"], check=False, timeout=60)
                ops.wait_healthy("edge", 60)
        except Exception:
            pass
        try:
            ctx.close(); browser.close()
        finally:
            p.stop()

    log_path = ops.REPO_ROOT / "evidence" / "ac-states.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("\n".join(states) + "\n", encoding="utf-8", newline="\n")
    return results


if __name__ == "__main__":
    res = run()
    failed = [x for x in res if not x["ok"]]
    print("BROWSER %s (%d/%d)" % ("OK" if not failed else "FAILED", len(res) - len(failed), len(res)))
    sys.exit(0 if not failed else 1)