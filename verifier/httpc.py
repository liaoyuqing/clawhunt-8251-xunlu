"""HTTP, SSE and auth helpers for the xunlu verifier."""
import json
import socket
import time
from urllib.parse import urlparse

import httpx

import ops

DEMO_PASSWORD = "duty-demo-2026"


def origin():
    return ops.edge_url()


def new_client(**kw):
    kw.setdefault("timeout", 20)
    kw.setdefault("follow_redirects", False)
    return httpx.Client(**kw)


def login(client, base=None, user="duty01", passcode=DEMO_PASSWORD, origin_value=None, extra_headers=None):
    base = base or ops.edge_url()
    headers = {"Origin": origin_value or origin()}
    if extra_headers:
        headers.update(extra_headers)
    return client.post(base + "/api/login", json={"username": user, "password": passcode}, headers=headers)


def logged_client(base=None, user="duty01"):
    c = new_client()
    r = login(c, base=base, user=user)
    if r.status_code != 200:
        raise RuntimeError("login failed at %s: %s %s" % (base or ops.edge_url(), r.status_code, r.text[:200]))
    return c


class SSE:
    """Minimal SSE reader over a raw socket so timeouts and EOF are observable."""

    def __init__(self, path="/api/stream", cookie_value=None, base_url=None, timeout=10):
        base = base_url or ops.edge_url()
        u = urlparse(base)
        self.host = u.hostname
        self.port = u.port or 80
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        cookie = cookie_value or ""
        req = (
            "GET " + path + " HTTP/1.1\r\nHost: " + u.netloc + "\r\n"
            + ("Cookie: xunlu_session=" + cookie + "\r\n" if cookie else "")
            + "Accept: text/event-stream\r\nConnection: keep-alive\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        self.buf = b""
        self.closed = False

    def read_for(self, seconds):
        """Read until timeout or EOF; returns (data, eof)."""
        deadline = time.time() + seconds
        chunks = []
        while time.time() < deadline:
            remaining = max(0.05, deadline - time.time())
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                break
            except OSError:
                self.closed = True
                break
            if not chunk:
                self.closed = True
                break
            chunks.append(chunk)
            self.buf += chunk
            if b"\n\n" in b"".join(chunks):
                # keep draining until the window closes only when asked for more
                pass
        return b"".join(chunks), self.closed

    def wait_for(self, needle, timeout):
        """Return (elapsed, eof, data) once needle appears in the buffer."""
        start = time.time()
        while time.time() - start < timeout:
            if needle in self.buf:
                return time.time() - start, self.closed, self.buf
            self.sock.settimeout(max(0.05, timeout - (time.time() - start)))
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                break
            except OSError:
                self.closed = True
                break
            if not chunk:
                self.closed = True
                break
            self.buf += chunk
        return time.time() - start, self.closed, self.buf

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def status_from_buf(buf, marker):
    idx = buf.find(marker)
    if idx < 0:
        return None
    head = buf[:idx].decode("latin1", "replace")
    line = head.split("\r\n")[0] if head else ""
    parts = line.split()
    return int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
