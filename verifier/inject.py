"""Fast synthetic telemetry injection into NATS JetStream from the host."""
import asyncio
import datetime
import json

import nats

import ops


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def telemetry(site, metric, value, ts=None, source="verifier"):
    return {
        "site_id": int(site),
        "metric": metric,
        "value": float(value),
        "ts": iso(ts or now_utc()),
        "source": source,
    }


async def _publish(items):
    nc = await nats.connect(ops.nats_url(), connect_timeout=5)
    try:
        for it in items:
            await nc.publish("telemetry.raw", json.dumps(it, ensure_ascii=False).encode())
        await nc.flush()
    finally:
        await nc.close()


def publish(items):
    if isinstance(items, dict):
        items = [items]
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(_publish(items))
        return
    # Called from inside a live event loop (for example the Playwright sync
    # driver): run the short publish in a private loop on a worker thread.
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, _publish(items)).result(timeout=15)


class StreamPublisher:
    """Persistent publisher used by background load generators."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.nc = None

    def connect(self):
        self.nc = self.loop.run_until_complete(nats.connect(ops.nats_url(), connect_timeout=5))

    def send(self, items):
        async def go():
            for it in items:
                await self.nc.publish("telemetry.raw", json.dumps(it, ensure_ascii=False).encode())
            await self.nc.flush()
        self.loop.run_until_complete(go())

    def close(self):
        if self.nc is not None:
            self.loop.run_until_complete(self.nc.close())
            self.nc = None


def new_alert_telemetry(site, value, metric="rainfall_5m", ts=None, source="verifier"):
    return telemetry(site, metric, value, ts=ts or now_utc(), source=source)