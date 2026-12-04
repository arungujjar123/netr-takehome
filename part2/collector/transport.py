"""Minimal stdlib HTTP GET with a per-request timeout. No retries here; see client.py."""
from __future__ import annotations

import http.client
import socket
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

DEFAULT_TIMEOUT_S = 12.0


@dataclass
class RawResponse:
    status: int | None          # None when no HTTP response arrived
    headers: dict | None
    body: bytes | None
    latency_ms: int
    error: str | None = None    # 'timeout' | 'network_error' when status is None
    detail: str | None = None


def http_get(base_url: str, path: str, params: dict | None = None, timeout: float = DEFAULT_TIMEOUT_S) -> RawResponse:
    parts = urlsplit(base_url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    prefix = parts.path.rstrip("/")
    target = prefix + path + (("?" + urlencode(params)) if params else "")
    conn_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    t0 = time.monotonic()
    conn = conn_cls(host, port, timeout=timeout)
    try:
        conn.request("GET", target, headers={"Accept": "application/json", "User-Agent": "netr-collector/1"})
        resp = conn.getresponse()
        body = resp.read()
        return RawResponse(resp.status, {k: v for k, v in resp.getheaders()}, body, _ms(t0))
    except (socket.timeout, TimeoutError) as e:
        return RawResponse(None, None, None, _ms(t0), "timeout", f"no response within {timeout:g}s ({e})")
    except (OSError, http.client.HTTPException) as e:
        return RawResponse(None, None, None, _ms(t0), "network_error", f"{type(e).__name__}: {e}")
    finally:
        conn.close()


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)
