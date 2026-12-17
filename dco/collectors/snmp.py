"""SNMPv3 network-device metrics via the net-snmp CLI (snmpget / snmpwalk).

Why the CLI rather than a pure-Python stack: net-snmp is what network teams
debug with, so a failing poll can be reproduced by copy-pasting the command.

Uses only standard MIBs (SNMPv2-MIB, IF-MIB, HOST-RESOURCES-MIB), so it works
across vendors. SNMP errors are swallowed per OID; whether the device answered
*at all* is reported explicitly as ``snmp_ok`` on the ``device_poll`` record.

Records (``record_type``): system_health, interface_counters.
"""
from __future__ import annotations

import os
import subprocess

from ..config import Device
from ..runner import DeviceError

SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
HR_PROCESSOR_LOAD = "1.3.6.1.2.1.25.3.3.1.2"
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18"
IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"
IF_HC_IN = "1.3.6.1.2.1.31.1.1.1.6"
IF_HC_OUT = "1.3.6.1.2.1.31.1.1.1.10"
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"
IF_IN_ERR = "1.3.6.1.2.1.2.2.1.14"
IF_OUT_ERR = "1.3.6.1.2.1.2.2.1.20"

SNMP_TIMEOUT = 3
SNMP_RETRIES = 1


def base_args(dev: Device) -> list[str]:
    o = dev.options
    auth_pass = os.environ.get(o.get("auth_pass_env", ""), "")
    priv_pass = os.environ.get(o.get("priv_pass_env", ""), "")
    return ["-v3", "-l", o.get("level", "authPriv"), "-u", dev.username,
            "-a", o.get("auth_proto", "SHA-256"), "-A", auth_pass,
            "-x", o.get("priv_proto", "AES"), "-X", priv_pass,
            "-t", str(SNMP_TIMEOUT), "-r", str(SNMP_RETRIES), "-m", ""]


def run_snmp(tool: str, dev: Device, flags: list[str], oid: str) -> str:
    cmd = [tool, *base_args(dev), *flags, dev.address, oid]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=(SNMP_TIMEOUT + 1) * (SNMP_RETRIES + 1) + 5)
    except subprocess.TimeoutExpired:
        return ""
    if p.returncode != 0:
        err = p.stderr.lower()
        if "authentication failure" in err or "unknown user" in err:
            raise DeviceError("auth_failed", p.stderr.strip()[:120])
        return ""
    return p.stdout


def parse_walk(output: str, base_oid: str) -> dict[str, str]:
    """``.1.3.6...<base>.<index> value`` lines (-Oqn) -> {index: value}."""
    result: dict[str, str] = {}
    prefix = "." + base_oid.lstrip(".") + "."
    for line in output.splitlines():
        oid, _, value = line.strip().partition(" ")
        if oid.startswith(prefix):
            result[oid[len(prefix):]] = value.strip().strip('"')
    return result


def parse_timeticks(value: str) -> int | None:
    """net-snmp -Oqv Timeticks ('d:h:m:s.cc' or raw ticks) -> seconds."""
    value = (value or "").strip()
    if not value:
        return None
    if ":" in value:
        try:
            parts = [float(x) for x in value.split(":")]
        except ValueError:
            return None
        parts = [0.0] * (4 - len(parts)) + parts      # pad to d:h:m:s
        d, h, m, s = parts[-4:]
        return int(d * 86400 + h * 3600 + m * 60 + s)
    try:
        return int(value) // 100
    except ValueError:
        return None


def _int(v: str | None) -> int | None:
    try:
        return int(str(v).split()[0])
    except (TypeError, ValueError, IndexError):
        return None


def snmp_get(dev: Device, oid: str) -> str:
    return run_snmp("snmpget", dev, ["-Oqv"], oid).strip().strip('"')


def snmp_walk(dev: Device, oid: str) -> dict[str, str]:
    return parse_walk(run_snmp("snmpwalk", dev, ["-Oqn"], oid), oid)


def _base(ts: int, dev: Device, record_type: str) -> dict:
    return {"_timestamp": ts, "device": dev.name, "vendor": dev.vendor,
            "role": dev.role, "record_type": record_type}


def collect(dev: Device, ts: int) -> list[dict]:
    sysname = snmp_get(dev, SYS_NAME)
    if not sysname:
        raise DeviceError("unreachable", "no SNMP response to sysName")
    cpu = [v for v in (_int(x) for x in snmp_walk(dev, HR_PROCESSOR_LOAD).values()) if v is not None]
    records = [{**_base(ts, dev, "system_health"), "sysname": sysname,
                "uptime_s": parse_timeticks(snmp_get(dev, SYS_UPTIME)),
                "cpu_pct": round(sum(cpu) / len(cpu), 1) if cpu else None}]

    names, oper, admin = snmp_walk(dev, IF_NAME), snmp_walk(dev, IF_OPER), snmp_walk(dev, IF_ADMIN)
    alias, speed = snmp_walk(dev, IF_ALIAS), snmp_walk(dev, IF_HIGH_SPEED)
    hc_in, hc_out = snmp_walk(dev, IF_HC_IN), snmp_walk(dev, IF_HC_OUT)
    in_err, out_err = snmp_walk(dev, IF_IN_ERR), snmp_walk(dev, IF_OUT_ERR)
    for idx, name in names.items():
        oper_up = _int(oper.get(idx)) == 1
        admin_up = _int(admin.get(idx)) == 1
        described = bool(alias.get(idx))
        # Keep ports that are up, plus described admin-up ports that are down:
        # those are the "expected up" links whose loss should alert.
        if not (oper_up or (admin_up and described)):
            continue
        records.append({**_base(ts, dev, "interface_counters"),
                        "if_index": idx, "if_name": name, "if_alias": alias.get(idx, ""),
                        "oper_up_num": int(oper_up), "expected_up_num": int(admin_up and described),
                        "speed_mbps": _int(speed.get(idx)),
                        "in_octets": _int(hc_in.get(idx)), "out_octets": _int(hc_out.get(idx)),
                        "in_errors": _int(in_err.get(idx)), "out_errors": _int(out_err.get(idx))})
    return records
