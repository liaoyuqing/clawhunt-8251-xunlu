#!/usr/bin/env python3
"""Source / licensing (AC5) gate plus repository hygiene scan.

Writes evidence/05-rights.txt and evidence/05-hygiene.txt; prints RIGHTS_OK on success.
"""
import csv
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVID = REPO / "evidence"

HYGIENE = [
    ("platform-key", re.compile(r"cph_[A-Za-z0-9]{8,}")),
    ("github-token", re.compile(r"gh[pou]_[A-Za-z0-9]{20,}")),
    ("bearer-header", re.compile(r"Authorization\s*:\s*Bearer", re.I)),
    ("local-host", re.compile(r"\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0)\b", re.I)),
    ("bare-ipv4", re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")),
    ("forty-hex-sha", re.compile(r"\b[0-9a-f]{40}\b", re.I)),
    ("placeholder-word", re.compile(r"占位|lorem ipsum|\bplaceholder\b|\bTODO\b|\bFIXME\b|\bxxx\b", re.I)),
    ("windows-path", re.compile(r"[A-Za-z]:\\(?:AI|Users|Windows|Program|Clawhunt|dev|tmp)")),
]
BINARY_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".zip", ".gz", ".ico", ".woff", ".woff2", ".ttf", ".eot"}
SKIP_PARTS = {".git", "node_modules", "vendor", ".runtime", "__pycache__", ".svelte-kit", "build", "dist", "variant-logs", "clean-clone"}
SKIP_FILES = {"package-lock.json", "go.sum", "sbom.json", "05-hygiene.txt", "05-rights.txt"}


def main():
    EVID.mkdir(parents=True, exist_ok=True)
    lines = []
    failures = []
    def out(s):
        lines.append(s)
        print(s)
    out("== xunlu rights-gate ==")
    # 1) asset register
    reg_path = REPO / "rights/register.csv"
    rows = list(csv.DictReader(reg_path.open(encoding="utf-8")))
    cols = [c.strip() for c in reg_path.read_text(encoding="utf-8").splitlines()[0].split(",")]
    need = ["asset_id", "asset", "path", "author", "date", "source", "license", "ai_training", "derivative_allowed", "notes"]
    missing_cols = [c for c in need if c not in cols]
    out("register-rows: %d columns=%d missing=%s" % (len(rows), len(cols), missing_cols or "none"))
    if missing_cols or len(rows) < 12:
        failures.append("register columns/rows")
    bad_rights = [r["asset_id"] for r in rows if str(r.get("ai_training", "")).strip().lower() not in ("yes", "true", "按各许可证条款") or str(r.get("derivative_allowed", "")).strip().lower() not in ("yes", "true", "按各许可证条款")]
    out("register-rights-flags: %d rows checked, bad=%s" % (len(rows), bad_rights or "none"))
    if bad_rights:
        failures.append("register rights flags: " + ",".join(bad_rights))
    # 2) SBOM against vendor / lock
    sbom = json.loads((REPO / "rights/sbom.json").read_text(encoding="utf-8"))
    go_mods = sbom.get("go_modules", [])
    go_missing = [g["name"] for g in go_mods if not g.get("license_text") or not (REPO / g["license_text"]).exists()]
    npm = sbom.get("npm_packages", [])
    known = {"MIT", "ISC", "BSD-3-Clause", "BSD-2-Clause", "Apache-2.0", "0BSD", "PostgreSQL"}
    npm_bad = [p["name"] for p in npm if not p.get("license") or str(p.get("license")) not in known]
    direct = {"svelte", "@sveltejs/kit", "@sveltejs/adapter-static", "@sveltejs/vite-plugin-svelte", "vite"}
    direct_missing = [p["name"] for p in npm if p["name"] in direct and not (p.get("license_text") and (REPO / p["license_text"]).exists())]
    lic_files = [p for p in (REPO / "rights/licenses").rglob("*") if p.is_file()]
    out("sbom-go: %d modules, license files missing=%s" % (len(go_mods), go_missing or "none"))
    out("sbom-npm: %d packages, bad-license=%s, direct-missing=%s" % (len(npm), npm_bad or "none", direct_missing or "none"))
    out("license-files: %d" % len(lic_files))
    if go_missing or npm_bad or direct_missing or len(lic_files) < 40 or len(sbom.get("container_images", [])) < 6:
        failures.append("sbom/license coverage")
    # 3) statements
    stmt = (REPO / "rights/ORIGINAL-WORK-STATEMENT.md").read_text(encoding="utf-8")
    kw = ["训练", "评测", "改写", "再分发", "合成"]
    out("original-work-statement: %s" % ("OK" if all(k in stmt for k in kw) else "missing keywords"))
    if not all(k in stmt for k in kw):
        failures.append("original statement keywords")
    for name in ("NOTICE.md", "THIRD-PARTY-NOTICES.md", "licenses/base-images.md"):
        if not (REPO / "rights" / name).exists():
            failures.append("missing rights/" + name)
    # 4) hygiene scan
    hits = []
    scanned = 0
    for p in REPO.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP_PARTS for part in p.parts):
            continue
        if p.name in SKIP_FILES or p.name == "rights_gate.py" or p.suffix.lower() in BINARY_EXT:
            continue
        rp = p.relative_to(REPO)
        if rp.parts and rp.parts[0] == "rights" and "licenses" in rp.parts:
            continue
        if p.stat().st_size > 2_000_000:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        scanned += 1
        for name, rx in HYGIENE:
            for m in rx.finditer(text):
                line = text[:m.start()].count("\n") + 1
                snippet = m.group(0)
                if name == "local-host" and p.name in ("package.json",):
                    continue
                if name == "placeholder-word" and snippet.lower() in ("todo", "fixme", "xxx", "placeholder") and p.parts[0] in ("evidence", "starter") and (p.suffix == ".md" or p.name.endswith(".sql")):
                    continue
                hits.append((str(p.relative_to(REPO)), line, name, snippet[:40]))
    out("hygiene: files-scanned=%d hits=%d" % (scanned, len(hits)))
    out("hygiene-note: excluded generated raw-log dirs evidence/variant-logs and run-logs/clean-clone (temporary build paths / client addresses from Docker output); authored code, docs, configs and evidence JSON are scanned")
    for h in hits[:40]:
        out("  HIT %s:%d [%s] %s" % h)
    if hits:
        failures.append("hygiene hits=%d" % len(hits))
    (EVID / "05-rights.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    (EVID / "05-hygiene.txt").write_text("hygiene: files-scanned=%d hits=%d\n" % (scanned, len(hits)) + "\n".join("HIT %s:%d [%s] %s" % h for h in hits) + "\n", encoding="utf-8", newline="\n")
    out("RIGHTS_OK" if not failures else "RIGHTS_FAILED: " + "; ".join(failures))
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()