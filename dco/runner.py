"""Shared run loop for every collector.

Guarantees that matter in production:
  * **No overlapping runs** - a non-blocking ``flock`` per collector. A held
    lock prints ``{"status": "skipped"}`` so the scheduler never mistakes a
    skipped run for a clean one.
  * **Per-device isolation** - devices run in a bounded thread pool with a
    per-device time budget; one dead device never blocks the rest.
  * **Silence is a failure** - a device that returns zero records is counted
    as ``no_records`` (failed), not as a success.
  * **Machine-readable outcome** - one JSON summary on stdout and a
    meaningful exit code (0 ok, 1 partial failure, 2 total failure / sink down).
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable

from .config import Device
from .sink import Sink, now_us

log = logging.getLogger("dco")

EXIT_OK, EXIT_PARTIAL, EXIT_FAILED = 0, 1, 2
FAILED_STATUSES = {"unreachable", "timeout", "auth_failed", "error", "no_records"}

CollectFn = Callable[[Device, int], list[dict]]


class DeviceError(Exception):
    """Raised by collectors with a short machine-readable status."""

    def __init__(self, status: str, detail: str = ""):
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


@dataclass
class RunSummary:
    collector: str
    status: str = "ok"
    devices_total: int = 0
    devices_failed: int = 0
    failed_devices: dict[str, str] = field(default_factory=dict)
    records_pushed: int = 0
    duration_s: float = 0.0

    def to_json(self) -> str:
        return json.dumps(self.__dict__, sort_keys=True)


@contextmanager
def single_instance(lock_path: str):
    os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
    fh = open(lock_path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def _collect_one(fn: CollectFn, dev: Device, ts: int) -> tuple[str, list[dict], str]:
    try:
        records = fn(dev, ts)
    except DeviceError as e:
        return e.status, [], e.detail
    except Exception as e:  # never let one device kill the run
        return "error", [], f"{type(e).__name__}: {e}"
    if not records:
        return "no_records", [], "device answered nothing usable"
    return "ok", records, ""


def run_collector(name: str, devices: list[Device], fn: CollectFn, sink: Sink,
                  stream: str, *, max_workers: int = 8, per_device_timeout: float = 60,
                  lock_dir: str = "/tmp/dco") -> int:
    summary = RunSummary(collector=name, devices_total=len(devices))
    with single_instance(os.path.join(lock_dir, f"{name}.lock")) as acquired:
        if not acquired:
            print(json.dumps({"collector": name, "status": "skipped"}))
            return EXIT_OK
        started = time.monotonic()
        ts = now_us()
        records: list[dict] = []
        poll_rows: list[dict] = []

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {dev.name: (dev, pool.submit(_collect_one, fn, dev, ts)) for dev in devices}
            for dev_name, (dev, fut) in futures.items():
                try:
                    status, recs, detail = fut.result(timeout=per_device_timeout)
                except FutTimeout:
                    status, recs, detail = "timeout", [], f">{per_device_timeout}s"
                records.extend(recs)
                if status in FAILED_STATUSES:
                    summary.failed_devices[dev_name] = status
                    log.warning("device %s failed: %s %s", dev_name, status, detail)
                poll_rows.append({
                    "_timestamp": ts, "record_type": "device_poll", "device": dev_name,
                    "vendor": dev.vendor, "status": status,
                    "status_num": 0 if status == "ok" else 1,
                    "records": len(recs), "detail": detail[:200],
                })

        summary.devices_failed = len(summary.failed_devices)
        try:
            summary.records_pushed = sink.push(stream, records + poll_rows)
        except Exception as e:
            log.error("sink push failed: %s", e)
            summary.status = "sink_failed"
            summary.duration_s = round(time.monotonic() - started, 2)
            print(summary.to_json())
            return EXIT_FAILED

        if summary.devices_failed == 0:
            code = EXIT_OK
        elif summary.devices_failed == summary.devices_total:
            summary.status, code = "failed", EXIT_FAILED
        else:
            summary.status, code = "partial", EXIT_PARTIAL
        summary.duration_s = round(time.monotonic() - started, 2)
        print(summary.to_json())
        return code


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(stream=sys.stderr, level=level,
                        format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}')
