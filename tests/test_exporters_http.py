import unittest

import requests

from dco.collectors import exporters, http_probe
from dco.config import Device

NODE_BODY = """# HELP node_load1 1m load average.
# TYPE node_load1 gauge
node_load1 0.42
node_cpu_seconds_total{cpu="0",mode="idle"} 12345.6
"""


class Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


class Session:
    def __init__(self, mapping):
        self.mapping = mapping

    def get(self, url, timeout=None):
        v = self.mapping[url]
        if isinstance(v, Exception):
            raise v
        return v


class ExporterTests(unittest.TestCase):
    def test_parse(self):
        s = exporters.parse_prometheus_text(NODE_BODY)
        self.assertEqual(s[0], ("node_load1", {}, 0.42))
        self.assertEqual(s[1][1], {"cpu": "0", "mode": "idle"})

    def test_failover_skips_empty_200(self):
        """A standby that answers 200 with no data must not count as healthy."""
        dev = Device(name="ceph-mgr", address="a", kind="exporter",
                     options={"endpoints": ["http://a", "http://b"],
                              "required_metric": "ceph_health_status"})
        sess = Session({"http://a": Resp(200, ""), "http://b": Resp(200, "ceph_health_status 0\n")})
        rows = exporters.collect(dev, 1, session=sess)
        self.assertEqual(rows[0]["scrape_ok_num"], 1)
        self.assertEqual(rows[0]["endpoint_index"], 1)
        self.assertIn("no ceph_health_status", rows[0]["errors"])

    def test_all_endpoints_bad(self):
        dev = Device(name="node", address="http://a", kind="exporter",
                     options={"required_metric": "node_cpu_seconds_total"})
        rows = exporters.collect(dev, 1, session=Session({"http://a": requests.ConnectionError()}))
        self.assertEqual(rows[0]["scrape_ok_num"], 0)

    def test_samples(self):
        dev = Device(name="node", address="http://a", kind="exporter",
                     options={"required_metric": "node_cpu_seconds_total", "sample_metrics": ["node_load1"]})
        rows = exporters.collect(dev, 1, session=Session({"http://a": Resp(200, NODE_BODY)}))
        self.assertEqual(rows[1]["avg"], 0.42)


class HttpProbeTests(unittest.TestCase):
    def dev(self):
        return Device(name="api", address="https://api.example.com/health", kind="http")

    def test_up(self):
        rows = http_probe.collect(self.dev(), 1, session=Session({self.dev().address: Resp(200)}))
        self.assertEqual((rows[0]["up_num"], rows[0]["error_type"]), (1, "none"))

    def test_down_still_emits_row(self):
        rows = http_probe.collect(self.dev(), 1, session=Session({self.dev().address: requests.Timeout()}))
        self.assertEqual((rows[0]["up_num"], rows[0]["error_type"]), (0, "timeout"))

    def test_rate_limited(self):
        rows = http_probe.collect(self.dev(), 1, session=Session({self.dev().address: Resp(429)}))
        self.assertEqual(rows[0]["error_type"], "rate_limited")


if __name__ == "__main__":
    unittest.main()
