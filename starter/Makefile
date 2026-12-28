PY ?= python

.PHONY: cold-up upgrade rollback down ps logs baseline-smoke seed apply-gold restore-broken help

help:
	@echo "targets: cold-up upgrade rollback down ps logs seed baseline-smoke apply-gold restore-broken"

cold-up:
	$(PY) scripts/release.py cold-up

upgrade:
	$(PY) scripts/release.py upgrade

rollback:
	$(PY) scripts/release.py rollback

down:
	$(PY) scripts/release.py down

ps:
	$(PY) scripts/release.py ps

seed:
	$(PY) scripts/release.py seed

apply-gold:
	$(PY) scripts/release.py apply-gold

restore-broken:
	$(PY) scripts/release.py restore-broken

logs:
	docker compose --env-file .runtime/profile.env -f compose.yml logs --tail=80

baseline-smoke:
	$(PY) ../verifier/smoke.py --base-url http://xunlu.lvh.me:$${XUNLU_EDGE_PORT:-8080}
