"""Redfish BMC metrics collector.

One collector for every vendor; vendor differences live in small adapter
functions picked from ``ADAPTERS`` by the device's ``vendor`` field. Adding a
vendor whose Redfish tree matches an existing one is a one-line alias, so the
``vendor`` label stays truthful without duplicating code.

Records (``record_type``): system_health, chassis_power, psu, thermal_sensor,
voltage_sensor, nic_link.
"""
from __future__ import annotations

import time
from typing import Callable

import requests
import urllib3

from ..config import Device
from ..encoding import bool_num, health_num, link_num, worst
from ..runner import DeviceError

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 15
MAX_RETRIES = 2


class RedfishClient:
    def __init__(self, dev: Device, session: requests.Session | None = None):
        self.base = f"https://{dev.address}"
        self.session = session or requests.Session()
        self.session.auth = (dev.username, dev.password)
        # BMCs ship self-signed certificates; verification is opt-in per device.
        self.session.verify = bool(dev.options.get("verify_tls", False))
        if not self.session.verify:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def get(self, path: str) -> dict:
        url = path if path.startswith("http") else f"{self.base}{path}"
        last: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                r = self.session.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
            except requests.exceptions.SSLError as e:
                # Usually a cipher/TLS-level mismatch on old firmware - retrying won't help.
                raise DeviceError("tls_error", str(e)[:120])
            except (requests.ConnectionError, requests.Timeout) as e:
                last = e
                time.sleep(0.5 * (attempt + 1))
                continue
            if r.status_code in (401, 403):
                raise DeviceError("auth_failed", f"HTTP {r.status_code}")
            if r.status_code == 404:
                return {}
            if r.status_code >= 500:
                last = RuntimeError(f"HTTP {r.status_code}")
                time.sleep(0.5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        raise DeviceError("unreachable", str(last)[:120])

    def members(self, path: str) -> list[dict]:
        coll = self.get(path)
        return [self.get(m["@odata.id"]) for m in coll.get("Members", []) if "@odata.id" in m]


def _base(ts: int, dev: Device, record_type: str) -> dict:
    return {"_timestamp": ts, "hostname": dev.name, "bmc_address": dev.address,
            "vendor": dev.vendor, "role": dev.role, "record_type": record_type}


def _power_records(ts: int, dev: Device, power: dict) -> list[dict]:
    out = []
    for pc in power.get("PowerControl", []):
        metrics = pc.get("PowerMetrics", {}) or {}
        out.append({**_base(ts, dev, "chassis_power"),
                    "consumed_watts": pc.get("PowerConsumedWatts"),
                    "capacity_watts": pc.get("PowerCapacityWatts"),
                    "avg_watts": metrics.get("AverageConsumedWatts"),
                    "max_watts": metrics.get("MaxConsumedWatts")})
    for i, psu in enumerate(power.get("PowerSupplies", [])):
        st = psu.get("Status", {}) or {}
        if st.get("State") == "Absent":
            continue
        out.append({**_base(ts, dev, "psu"),
                    "psu_id": psu.get("MemberId", str(i)), "model": psu.get("Model"),
                    "input_watts": psu.get("PowerInputWatts"),
                    "output_watts": psu.get("PowerOutputWatts"),
                    "line_input_voltage": psu.get("LineInputVoltage"),
                    "health_num": health_num(st.get("Health"))})
    for v in power.get("Voltages", []):
        if v.get("ReadingVolts") is None:
            continue
        out.append({**_base(ts, dev, "voltage_sensor"),
                    "sensor_name": v.get("Name"), "reading_volts": v.get("ReadingVolts"),
                    "upper_critical": v.get("UpperThresholdCritical"),
                    "lower_critical": v.get("LowerThresholdCritical"),
                    "health_num": health_num((v.get("Status") or {}).get("Health"))})
    return out


def _thermal_records(ts: int, dev: Device, thermal: dict) -> list[dict]:
    out = []
    for t in thermal.get("Temperatures", []):
        if t.get("ReadingCelsius") is None:
            continue
        out.append({**_base(ts, dev, "thermal_sensor"), "sensor_type": "temperature",
                    "sensor_name": t.get("Name"), "physical_context": t.get("PhysicalContext"),
                    "reading": t.get("ReadingCelsius"), "unit": "Cel",
                    "upper_critical": t.get("UpperThresholdCritical"),
                    "health_num": health_num((t.get("Status") or {}).get("Health"))})
    for f in thermal.get("Fans", []):
        if f.get("Reading") is None:
            continue
        out.append({**_base(ts, dev, "thermal_sensor"), "sensor_type": "fan",
                    "sensor_name": f.get("Name") or f.get("FanName"),
                    "reading": f.get("Reading"), "unit": f.get("ReadingUnits", "RPM"),
                    "health_num": health_num((f.get("Status") or {}).get("Health"))})
    return out


def collect_standard(c: RedfishClient, dev: Device, ts: int) -> list[dict]:
    """DMTF-standard tree: /Systems/* + /Chassis/*/{Power,Thermal} + NICs."""
    records: list[dict] = []
    for system in c.members("/redfish/v1/Systems"):
        st = system.get("Status", {}) or {}
        proc = (system.get("ProcessorSummary") or {}).get("Status", {}) or {}
        mem = (system.get("MemorySummary") or {}).get("Status", {}) or {}
        h = health_num(st.get("Health"))
        records.append({**_base(ts, dev, "system_health"),
                        "power_state": system.get("PowerState"),
                        "power_on_num": bool_num(system.get("PowerState") == "On"),
                        "health_num": h,
                        "rollup_health_num": worst(h, health_num(st.get("HealthRollup")),
                                                   health_num(proc.get("Health")),
                                                   health_num(mem.get("Health")))})
        nics = system.get("EthernetInterfaces", {}).get("@odata.id")
        if nics:
            for nic in c.members(nics):
                records.append({**_base(ts, dev, "nic_link"),
                                "interface_id": nic.get("Id"),
                                "speed_mbps": nic.get("SpeedMbps"),
                                "link_num": link_num(nic.get("LinkStatus")),
                                "enabled_num": bool_num(nic.get("InterfaceEnabled"))})
    records.extend(collect_chassis_only(c, dev, ts))
    return records


def collect_chassis_only(c: RedfishClient, dev: Device, ts: int) -> list[dict]:
    """Enclosure/chassis managers that expose only Power + Thermal."""
    records: list[dict] = []
    for chassis in c.members("/redfish/v1/Chassis"):
        power_ref = (chassis.get("Power") or {}).get("@odata.id")
        thermal_ref = (chassis.get("Thermal") or {}).get("@odata.id")
        if power_ref:
            records.extend(_power_records(ts, dev, c.get(power_ref)))
        if thermal_ref:
            records.extend(_thermal_records(ts, dev, c.get(thermal_ref)))
    return records


Adapter = Callable[[RedfishClient, Device, int], list[dict]]

ADAPTERS: dict[str, Adapter] = {
    "generic": collect_standard,
    "supermicro": collect_standard,
    "gigabyte": collect_standard,
    "quanta": collect_standard,      # same AMI MegaRAC tree as gigabyte; own label
    "dell": collect_standard,
    "hpe": collect_standard,
    "chassis": collect_chassis_only,
}


def collect(dev: Device, ts: int, session: requests.Session | None = None) -> list[dict]:
    adapter = ADAPTERS.get(dev.vendor)
    if adapter is None:
        raise DeviceError("error", f"no adapter for vendor {dev.vendor!r}")
    records = adapter(RedfishClient(dev, session), dev, ts)
    if dev.password == "password":
        records.append({**_base(ts, dev, "security_finding"),
                        "finding": "default_credentials", "severity_num": 2})
    return records
