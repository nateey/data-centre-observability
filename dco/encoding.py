"""Numeric encodings so dashboards and alert rules never parse strings."""
from __future__ import annotations

HEALTH = {"ok": 0, "warning": 1, "critical": 2, "fatal": 3}
LINK = {"up": 1, "linkup": 1, "down": 0, "linkdown": 0, "nolink": 0}


def health_num(value: str | None) -> int:
    """Redfish Status.Health -> 0..3, -1 when the device gives no signal."""
    if not value:
        return -1
    return HEALTH.get(str(value).strip().lower(), -1)


def link_num(value: str | None) -> int:
    if not value:
        return -1
    return LINK.get(str(value).strip().lower().replace(" ", ""), -1)


def bool_num(value) -> int:
    if isinstance(value, bool):
        return int(value)
    if value is None:
        return -1
    return 1 if str(value).strip().lower() in {"yes", "true", "on", "1", "enabled"} else 0


def worst(*values: int) -> int:
    """Worst-of rollup, ignoring -1 (no signal). Returns -1 if nothing known."""
    known = [v for v in values if v is not None and v >= 0]
    return max(known) if known else -1
