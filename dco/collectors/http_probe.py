"""Synthetic HTTP uptime probe.

Emits exactly one row per target per run, including when the target is down
(``up_num=0`` with an ``error_type``), so an outage shows up as data rather
than as a gap that nobody notices.
"""
from __future__ import annotations

import time

import requests

from ..config import Device


def classify(exc: Exception | None, status: int | None) -> str:
    if exc is not None:
        if isinstance(exc, requests.Timeout):
            return "timeout"
        if isinstance(exc, requests.exceptions.SSLError):
            return "ssl_error"
        if isinstance(exc, requests.ConnectionError):
            return "connection_error"
        return "error"
    if status in (401, 403):
        return "unauthorized"
    if status == 429:
        return "rate_limited"
    if status and status >= 500:
        return "http_5xx"
    if status and status >= 400:
        return "http_error"
    return "none"


def collect(dev: Device, ts: int, session: requests.Session | None = None) -> list[dict]:
    s = session or requests.Session()
    url = dev.address
    expect = int(dev.options.get("expect_status", 200))
    timeout = float(dev.options.get("timeout_s", 10))
    t0 = time.monotonic()
    status, exc = None, None
    try:
        r = s.get(url, timeout=timeout)
        status = r.status_code
    except requests.RequestException as e:
        exc = e
    latency = round((time.monotonic() - t0) * 1000, 1)
    up = int(exc is None and status == expect)
    error_type = "none"
    if not up:
        error_type = classify(exc, status)
        if error_type == "none":          # e.g. a 2xx/3xx that isn't the expected code
            error_type = "unexpected_status"
    return [{"_timestamp": ts, "record_type": "http_probe", "target": dev.name,
             "role": dev.role, "up_num": up, "http_status": status,
             "latency_ms": latency if exc is None else None,
             "error_type": error_type}]
