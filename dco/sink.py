"""Record sinks.

``OpenObserveSink`` posts JSON arrays to ``/api/{org}/{stream}/_json`` in
batches. ``StdoutSink`` is used for ``--dry-run`` and tests.
"""
from __future__ import annotations

import json
import sys
import time
from typing import Iterable, Protocol

import requests


class Sink(Protocol):
    def push(self, stream: str, records: list[dict]) -> int: ...


def now_us() -> int:
    return int(time.time() * 1_000_000)


def chunked(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


class OpenObserveSink:
    def __init__(self, url: str, org: str, user: str, password: str,
                 batch_size: int = 500, timeout: float = 30, verify_tls: bool = True):
        self.base = url.rstrip("/")
        self.org = org
        self.auth = (user, password)
        self.batch_size = batch_size
        self.timeout = timeout
        self.verify_tls = verify_tls
        self.session = requests.Session()

    def push(self, stream: str, records: list[dict]) -> int:
        """Returns the number of records accepted. Raises on HTTP failure."""
        pushed = 0
        url = f"{self.base}/api/{self.org}/{stream}/_json"
        for chunk in chunked(records, self.batch_size):
            r = self.session.post(url, json=chunk, auth=self.auth,
                                  timeout=self.timeout, verify=self.verify_tls)
            r.raise_for_status()
            pushed += len(chunk)
        return pushed


class StdoutSink:
    def __init__(self, stream=None):
        self.out = stream or sys.stderr
        self.records: dict[str, list[dict]] = {}

    def push(self, stream: str, records: list[dict]) -> int:
        self.records.setdefault(stream, []).extend(records)
        for rec in records:
            self.out.write(json.dumps({"stream": stream, **rec}, default=str) + "\n")
        return len(records)
