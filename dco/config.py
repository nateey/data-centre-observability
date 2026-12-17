"""Configuration loading.

Two sources, deliberately separate:
  * environment variables (``.env``) for service endpoints and sink credentials
  * an inventory YAML for the devices to poll (per-device credentials are
    referenced by environment-variable *name*, never stored inline)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def load_dotenv(path: str | os.PathLike = ".env") -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing env vars win."""
    p = Path(path)
    if not p.is_file():
        return
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"missing required environment variable: {name}")
    return value


@dataclass
class Device:
    name: str
    address: str
    kind: str                      # bmc | network | http | exporter
    vendor: str = "generic"
    role: str = ""
    username_env: str = ""
    password_env: str = ""
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def username(self) -> str:
        return os.environ.get(self.username_env, "") if self.username_env else ""

    @property
    def password(self) -> str:
        return os.environ.get(self.password_env, "") if self.password_env else ""


def load_inventory(path: str | os.PathLike) -> list[Device]:
    data = yaml.safe_load(Path(path).read_text()) or {}
    devices: list[Device] = []
    for kind, entries in data.items():
        for entry in entries or []:
            entry = dict(entry)
            devices.append(Device(
                name=entry.pop("name"),
                address=entry.pop("address"),
                kind=kind,
                vendor=entry.pop("vendor", "generic"),
                role=entry.pop("role", ""),
                username_env=entry.pop("username_env", ""),
                password_env=entry.pop("password_env", ""),
                options=entry,
            ))
    return devices
