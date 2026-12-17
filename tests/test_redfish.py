import unittest

from dco.collectors import redfish
from dco.config import Device
from dco.runner import DeviceError

TREE = {
    "/redfish/v1/Systems": {"Members": [{"@odata.id": "/redfish/v1/Systems/1"}]},
    "/redfish/v1/Systems/1": {
        "PowerState": "On",
        "Status": {"Health": "OK", "HealthRollup": "Warning"},
        "ProcessorSummary": {"Status": {"Health": "OK"}},
        "MemorySummary": {"Status": {"Health": "OK"}},
        "EthernetInterfaces": {"@odata.id": "/redfish/v1/Systems/1/EthernetInterfaces"},
    },
    "/redfish/v1/Systems/1/EthernetInterfaces": {"Members": [{"@odata.id": "/nic/1"}]},
    "/nic/1": {"Id": "1", "SpeedMbps": 25000, "LinkStatus": "LinkUp", "InterfaceEnabled": True},
    "/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
    "/redfish/v1/Chassis/1": {"Power": {"@odata.id": "/power"}, "Thermal": {"@odata.id": "/thermal"}},
    "/power": {
        "PowerControl": [{"PowerConsumedWatts": 412, "PowerCapacityWatts": 1600,
                          "PowerMetrics": {"AverageConsumedWatts": 398}}],
        "PowerSupplies": [
            {"MemberId": "0", "PowerInputWatts": 210, "Status": {"Health": "OK", "State": "Enabled"}},
            {"MemberId": "1", "Status": {"State": "Absent"}},
        ],
        "Voltages": [{"Name": "12V", "ReadingVolts": 12.1, "Status": {"Health": "OK"}}],
    },
    "/thermal": {
        "Temperatures": [{"Name": "CPU1", "ReadingCelsius": 54, "Status": {"Health": "OK"}},
                         {"Name": "Unused", "ReadingCelsius": None}],
        "Fans": [{"Name": "FAN1", "Reading": 6200, "ReadingUnits": "RPM", "Status": {"Health": "OK"}}],
    },
}


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, tree=None, status=200):
        self.tree, self.status = tree or {}, status
        self.auth = self.verify = None

    def get(self, url, timeout=None):
        path = url.split("300.0.0.11", 1)[-1]
        if self.status != 200:
            return FakeResponse(self.status)
        return FakeResponse(200, self.tree[path]) if path in self.tree else FakeResponse(404)


def bmc(vendor="supermicro"):
    return Device(name="compute01", address="300.0.0.11", kind="bmc", vendor=vendor)


class RedfishTests(unittest.TestCase):
    def test_standard_tree(self):
        recs = redfish.collect(bmc(), 1, session=FakeSession(TREE))
        types = [r["record_type"] for r in recs]
        self.assertEqual(types.count("system_health"), 1)
        self.assertEqual(types.count("psu"), 1)            # absent PSU skipped
        self.assertEqual(types.count("thermal_sensor"), 2)  # null reading skipped
        sh = next(r for r in recs if r["record_type"] == "system_health")
        self.assertEqual(sh["health_num"], 0)
        self.assertEqual(sh["rollup_health_num"], 1)        # worst-of rollup
        nic = next(r for r in recs if r["record_type"] == "nic_link")
        self.assertEqual(nic["link_num"], 1)

    def test_vendor_alias_keeps_its_label(self):
        recs = redfish.collect(bmc("quanta"), 1, session=FakeSession(TREE))
        self.assertTrue(all(r["vendor"] == "quanta" for r in recs))

    def test_chassis_only_adapter(self):
        recs = redfish.collect(bmc("chassis"), 1, session=FakeSession(TREE))
        self.assertNotIn("system_health", {r["record_type"] for r in recs})
        self.assertIn("chassis_power", {r["record_type"] for r in recs})

    def test_auth_failure(self):
        with self.assertRaises(DeviceError) as cm:
            redfish.collect(bmc(), 1, session=FakeSession(status=401))
        self.assertEqual(cm.exception.status, "auth_failed")

    def test_unknown_vendor(self):
        with self.assertRaises(DeviceError):
            redfish.collect(bmc("nope"), 1, session=FakeSession(TREE))


if __name__ == "__main__":
    unittest.main()
