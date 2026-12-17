"""Exporter health probe: node_exporter, NVIDIA DCGM exporter, Ceph MGR, etc.

Prometheus tells you a target is *up*, but not that it is *useful*. A standby
manager or a half-started exporter can answer ``/metrics`` with HTTP 200 and
an empty or partial body. This probe checks each endpoint for a sentinel
metric and, for HA services, takes the first endpoint that has it.

Inventory options per exporter:
  endpoints:        list of URLs tried in order (failover)
  required_metric:  metric name that must appear (e.g. node_cpu_seconds_total,
                    DCGM_FI_DEV_GPU_UTIL, ceph_health_status)
  sample_metrics:   optional metric names whose values are summarised

Records (``record_type``): exporter_health, plus exporter_sample rows.
"""
from __future__ import annotations

import re
import time

import requests

from ..config import Device

LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+([-+0-9.eEInfa]+)')
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def parse_prometheus_text(body: str) -> list[tuple[str, dict, float]]:
    samples = []
    for line in body.splitlines():
        if not line or line.startswith("#"):
            continue
        m = LINE.match(line)
        if not m:
            continue
        try:
            value = float(m.group(3))
        except ValueError:
            continue
        labels = dict(LABEL.findall(m.group(2) or ""))
        samples.append((m.group(1), labels, value))
    return samples


def first_healthy(endpoints: list[str], required_metric: str, timeout: float = 10,
                  session: requests.Session | None = None):
    """Returns (url, samples, latency_ms, errors). url is None if none qualify."""
    s = session or requests.Session()
    errors: dict[str, str] = {}
    for url in endpoints:
        t0 = time.monotonic()
        try:
            r = s.get(url, timeout=timeout)
        except requests.RequestException as e:
            errors[url] = type(e).__name__
            continue
        latency = round((time.monotonic() - t0) * 1000, 1)
        if r.status_code != 200:
            errors[url] = f"HTTP {r.status_code}"
            continue
        samples = parse_prometheus_text(r.text)
        if not any(name == required_metric for name, _, _ in samples):
            errors[url] = f"200 but no {required_metric}"   # the silent-standby case
            continue
        return url, samples, latency, errors
    return None, [], None, errors


def collect(dev: Device, ts: int, session: requests.Session | None = None) -> list[dict]:
    endpoints = dev.options.get("endpoints") or [dev.address]
    required = dev.options["required_metric"]
    url, samples, latency, errors = first_healthy(endpoints, required, session=session)
    base = {"_timestamp": ts, "exporter": dev.name, "role": dev.role, "vendor": dev.vendor}
    rows = [{**base, "record_type": "exporter_health",
             "scrape_ok_num": int(url is not None), "endpoint_index": endpoints.index(url) if url else -1,
             "latency_ms": latency, "series": len(samples),
             "errors": "; ".join(f"#{endpoints.index(u)}: {e}" for u, e in errors.items())}]
    for metric in dev.options.get("sample_metrics", []):
        values = [v for n, _, v in samples if n == metric]
        if values:
            rows.append({**base, "record_type": "exporter_sample", "metric": metric,
                         "count": len(values), "min": min(values), "max": max(values),
                         "avg": round(sum(values) / len(values), 3)})
    return rows
