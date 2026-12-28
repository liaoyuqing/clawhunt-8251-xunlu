PY ?= python

.PHONY: cold-up baseline-smoke upgrade rollback down ps apply-gold restore-broken verify mutants equivalents pack-check rights-gate help

help:
	@echo "targets: cold-up baseline-smoke upgrade rollback down ps apply-gold restore-broken verify mutants equivalents pack-check rights-gate"

cold-up:
	$(PY) starter/scripts/release.py cold-up

baseline-smoke:
	$(PY) verifier/smoke.py --base-url http://xunlu.lvh.me:$${XUNLU_EDGE_PORT:-8080}

upgrade:
	$(PY) starter/scripts/release.py upgrade

rollback:
	$(PY) starter/scripts/release.py rollback

down:
	$(PY) starter/scripts/release.py down

ps:
	$(PY) starter/scripts/release.py ps

apply-gold:
	$(PY) starter/scripts/release.py apply-gold

restore-broken:
	$(PY) starter/scripts/release.py restore-broken

verify:
	$(PY) -u verifier/verify.py --suite all --json evidence/03-results.json

mutants:
	$(PY) -u verifier/variant_runner.py --json evidence/04-mutants.json

equivalents:
	$(PY) -u verifier/variant_runner.py --only e1,e2 --json evidence/04-equivalents.json

pack-check:
	$(PY) verifier/pack_check.py

rights-gate:
	$(PY) verifier/rights_gate.py
