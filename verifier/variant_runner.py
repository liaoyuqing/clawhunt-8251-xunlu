#!/usr/bin/env python3
"""Run the bad-fix mutants (must fail) and alternative correct implementations (must pass).

Each variant is applied to a disposable copy of the repository in the system temp
directory, using isolated compose project names and host ports so the main stack is
never touched. Results are written to evidence/04-mutants.json.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VARIANTS = REPO / "verifier" / "variants"
EVID = REPO / "evidence"
LOGDIR = EVID / "variant-logs"

GOLD_PAIRS = [
    ("gold/v340/cmd/api/migrate.go", "starter/v340/cmd/api/migrate.go"),
    ("gold/v340/cmd/api/origin.go", "starter/v340/cmd/api/origin.go"),
    ("gold/v340/cmd/api/cache.go", "starter/v340/cmd/api/cache.go"),
    ("gold/v340/cmd/notify/main.go", "starter/v340/cmd/notify/main.go"),
    ("gold/deploy/nginx/nginx.v340.conf.template", "starter/deploy/nginx/nginx.v340.conf.template"),
]


def log_line(path, text):
    with open(path, "a", encoding="utf-8", errors="replace", newline="\n") as fh:
        fh.write(text + "\n")


def run(cmd, cwd, env, log, timeout):
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    log_line(log, "$ " + " ".join(cmd))
    log_line(log, "EXIT=%s" % proc.returncode)
    if proc.stdout:
        log_line(log, proc.stdout[-8000:])
    if proc.stderr:
        log_line(log, "[stderr] " + proc.stderr[-3000:])
    return proc


def prepare(vid, variant_dir):
    scratch = Path(tempfile.gettempdir()) / "xunlu-variants" / vid
    if scratch.exists():
        shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    starter_ignore = shutil.ignore_patterns("node_modules", "__pycache__", "*.pyc", ".runtime", ".git", ".svelte-kit", "build")
    shutil.copytree(REPO / "starter", scratch / "starter", ignore=starter_ignore)
    shutil.copytree(REPO / "verifier", scratch / "verifier", ignore=shutil.ignore_patterns("variants", "__pycache__", "*.pyc"))
    for name in ("gold", "broken"):
        if (REPO / name).exists():
            shutil.copytree(REPO / name, scratch / name)
    for name in ("README.md", "Makefile", ".gitattributes"):
        if (REPO / name).exists():
            shutil.copyfile(REPO / name, scratch / name)
    for src, dst in GOLD_PAIRS:
        shutil.copyfile(scratch / src, scratch / dst)
    for root, _dirs, files in os.walk(variant_dir):
        for fn in files:
            full = Path(root) / fn
            rel = full.relative_to(variant_dir)
            if rel.name == "variant.json":
                continue
            out = scratch / "starter" / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(full, out)
    return scratch


def env_for(vid, idx):
    base = 28200 + idx * 10
    env = dict(os.environ)
    env["XUNLU_PROJECT"] = "xunlu-" + vid
    env["XUNLU_EDGE_PORT"] = str(base)
    env["XUNLU_API_A_PORT"] = str(base + 1)
    env["XUNLU_API_B_PORT"] = str(base + 2)
    env["XUNLU_NATS_PORT"] = str(base + 3)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def parser_last_json(text):
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except Exception:
                continue
    return None


def run_variant(vid, variant_dir, meta, idx, log):
    started = time.time()
    scratch = prepare(vid, variant_dir)
    env = env_for(vid, idx)
    rec = {"id": meta["id"], "dir": variant_dir.name, "kind": meta["kind"], "title": meta["title"], "expect": meta["expect"],
           "start": meta["start"], "suite": meta["suite"], "exit_code": None, "total_checks": 0, "failed_checks": [],
           "expected_fail_matched": [], "verdict": "ERROR", "error": None, "log": str(log.relative_to(REPO)) if log.is_relative_to(REPO) else str(log)}
    try:
        start = meta["start"]
        if start == "up-no-wait":
            code = "import sys; sys.path.insert(0,'verifier'); import ops; ops.set_profile('v332'); ops.build(); ops.compose(['up','-d'], timeout=900); [ops.wait_healthy(s,240) for s in ('postgres','api-a','edge')]"
            p = run([sys.executable, "-c", code], scratch, env, log, 1500)
        elif start == "cold-up-upgrade":
            p = run([sys.executable, "verifier/ops.py", "cold-up"], scratch, env, log, 1500)
            if p.returncode == 0:
                p = run([sys.executable, "verifier/ops.py", "upgrade"], scratch, env, log, 1800)
        elif start == "upgrade-phase1":
            p = run([sys.executable, "verifier/ops.py", "cold-up"], scratch, env, log, 1500)
            if p.returncode == 0:
                code = "import sys; sys.path.insert(0,'verifier'); import ops; ops.set_profile('v340'); ops.build(['api-a']); ops.compose(['up','-d','--no-deps','api-a'], timeout=300); ops.wait_healthy('api-a',180)"
                p = run([sys.executable, "-c", code], scratch, env, log, 1500)
        else:
            p = run([sys.executable, "verifier/ops.py", "cold-up"], scratch, env, log, 1500)
        if p.returncode != 0:
            rec["error"] = "startup failed (exit %s)" % p.returncode
            rec["exit_code"] = p.returncode
        elif meta["suite"].startswith("probe:"):
            which = meta["suite"].split(":", 1)[1]
            p = run([sys.executable, "verifier/variant_probes.py", which], scratch, env, log, 300)
            data = parser_last_json(p.stdout)
            rec["exit_code"] = p.returncode
            if data:
                rec["total_checks"] = len(data.get("checks", []))
                rec["failed_checks"] = [c["name"] for c in data.get("checks", []) if not c["ok"]]
        else:
            out_json = scratch / "variant-results.json"
            cmd = [sys.executable, "-u", "verifier/verify.py", "--suite", meta["suite"], "--json", str(out_json)]
            if "load_seconds" in meta:
                cmd += ["--load-seconds", str(meta["load_seconds"])]
            p = run(cmd, scratch, env, log, 2400)
            rec["exit_code"] = p.returncode
            if out_json.exists():
                data = json.loads(out_json.read_text(encoding="utf-8"))
                rec["total_checks"] = data.get("total_checks", 0)
                rec["failed_checks"] = [c["suite"] + ":" + c["name"] for c in data.get("checks", []) if not c["ok"]]
            else:
                rec["error"] = "verifier produced no result json (exit %s)" % p.returncode
        if meta["kind"] == "mutant":
            matched = [e for e in meta.get("expected_fail", []) if any(e == f or f.endswith(":" + e) for f in rec["failed_checks"])]
            rec["expected_fail_matched"] = matched
            rec["verdict"] = "KILLED" if matched else "SURVIVED"
        else:
            ok = rec["exit_code"] == 0 and rec["total_checks"] >= 40 and not rec["failed_checks"] and not rec["error"]
            rec["verdict"] = "PASSED" if ok else "FAILED"
    except Exception as exc:
        rec["error"] = type(exc).__name__ + ": " + str(exc)[:300]
        rec["verdict"] = "ERROR"
    finally:
        try:
            run([sys.executable, "verifier/ops.py", "down"], scratch, env, log, 300)
        except Exception:
            pass
        shutil.rmtree(scratch, ignore_errors=True)
    rec["duration_s"] = round(time.time() - started, 1)
    return rec


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma separated variant ids (m1, e1, ...)")
    ap.add_argument("--json", default=str(EVID / "04-mutants.json"))
    ap.add_argument("--keep-going", action="store_true", default=True)
    args = ap.parse_args()
    EVID.mkdir(parents=True, exist_ok=True)
    LOGDIR.mkdir(parents=True, exist_ok=True)
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    dirs = sorted([d for d in VARIANTS.iterdir() if d.is_dir() and (d / "variant.json").exists()])
    selected = []
    for d in dirs:
        meta = json.loads((d / "variant.json").read_text(encoding="utf-8"))
        if not only or meta["id"] in only or d.name in only:
            selected.append((d, meta))
    results = []
    previous = {}
    if only and Path(args.json).exists():
        try:
            old = json.loads(Path(args.json).read_text(encoding="utf-8"))
            previous = {v["id"]: v for v in old.get("variants", [])}
        except Exception:
            previous = {}
    started = time.time()
    for idx, (d, meta) in enumerate(selected):
        log = LOGDIR / (meta["id"] + ".log")
        if log.exists():
            log.unlink()
        print("==== variant %s (%s): %s" % (meta["id"], meta["kind"], meta["title"]), flush=True)
        rec = run_variant(meta["id"], d, meta, idx, log)
        results.append(rec)
        print("%s %s -> %s (exit=%s, failed=%s, %.0fs)" % (meta["id"], meta["kind"], rec["verdict"], rec["exit_code"], ",".join(rec["failed_checks"][:6]) or "-", rec["duration_s"]), flush=True)
    merged = []
    for r in results:
        previous[r["id"]] = r
    if previous:
        merged = sorted(previous.values(), key=lambda v: (0 if v["kind"] == "equivalent" else 1, v["id"]))
        results = merged
    mutants = [r for r in results if r["kind"] == "mutant"]
    equivalents = [r for r in results if r["kind"] == "equivalent"]
    killed = sum(1 for r in mutants if r["verdict"] == "KILLED")
    passed = sum(1 for r in equivalents if r["verdict"] == "PASSED")
    payload = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_seconds": round(time.time() - started, 1),
        "variants": results,
        "mutants_killed": killed,
        "mutants_total": len(mutants),
        "equivalents_passed": passed,
        "equivalents_total": len(equivalents),
        "all_ok": killed == len(mutants) and passed == len(equivalents) and len(mutants) > 0,
    }
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("MUTANTS_KILLED %d/%d; EQUIVALENTS_PASS %d/%d" % (killed, len(mutants), passed, len(equivalents)))
    sys.exit(0 if payload["all_ok"] else 1)


if __name__ == "__main__":
    main()