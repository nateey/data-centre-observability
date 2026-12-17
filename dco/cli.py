"""Command-line entry point: ``python -m dco <collector> [--dry-run]``.

Designed to be called by a scheduler (n8n Execute Command, cron, systemd
timer). stdout carries exactly one JSON summary; logs go to stderr.
"""
from __future__ import annotations

import argparse
import os
import sys

from .collectors import exporters, http_probe, redfish, snmp
from .config import load_dotenv, load_inventory, require_env
from .runner import run_collector, setup_logging
from .sink import OpenObserveSink, StdoutSink

COLLECTORS = {
    # name: (inventory kind, collect fn, default stream)
    "redfish": ("bmc", redfish.collect, "servers_metrics"),
    "snmp": ("network", snmp.collect, "network_metrics"),
    "exporters": ("exporter", exporters.collect, "exporter_health"),
    "http-probe": ("http", http_probe.collect, "http_uptime"),
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dco", description=__doc__)
    ap.add_argument("collector", choices=sorted(COLLECTORS))
    ap.add_argument("--inventory", default=os.environ.get("DCO_INVENTORY", "inventory/inventory.yaml"))
    ap.add_argument("--env-file", default=".env")
    ap.add_argument("--dry-run", action="store_true", help="print records instead of pushing")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("DCO_WORKERS", "8")))
    args = ap.parse_args(argv)

    load_dotenv(args.env_file)
    setup_logging(os.environ.get("DCO_LOG_LEVEL", "INFO"))
    kind, fn, default_stream = COLLECTORS[args.collector]
    devices = [d for d in load_inventory(args.inventory) if d.kind == kind]
    stream = os.environ.get(f"DCO_STREAM_{args.collector.upper().replace('-', '_')}", default_stream)

    if args.dry_run:
        sink = StdoutSink()
    else:
        sink = OpenObserveSink(require_env("OO_URL"), require_env("OO_ORG"),
                               require_env("OO_USER"), require_env("OO_PASSWORD"))
    return run_collector(args.collector, devices, fn, sink, stream,
                         max_workers=args.workers,
                         lock_dir=os.environ.get("DCO_LOCK_DIR", "/tmp/dco"))


if __name__ == "__main__":
    sys.exit(main())
