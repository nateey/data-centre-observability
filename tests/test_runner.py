import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from dco.config import Device
from dco.runner import (EXIT_FAILED, EXIT_OK, EXIT_PARTIAL, DeviceError,
                        run_collector, single_instance)
from dco.sink import StdoutSink


def dev(name):
    return Device(name=name, address="300.0.0.1", kind="bmc")


class FailingSink:
    def push(self, stream, records):
        raise ConnectionError("sink down")


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.lock_dir = tempfile.mkdtemp()

    def run_it(self, devices, fn, sink=None):
        sink = sink or StdoutSink(stream=StringIO())
        buf = StringIO()
        with redirect_stdout(buf):
            code = run_collector("t", devices, fn, sink, "s", lock_dir=self.lock_dir)
        return code, json.loads(buf.getvalue().strip().splitlines()[-1]), sink

    def test_all_ok(self):
        code, summary, sink = self.run_it([dev("a"), dev("b")], lambda d, ts: [{"x": 1}])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["devices_failed"], 0)
        # 2 data records + 2 device_poll rows
        self.assertEqual(summary["records_pushed"], 4)

    def test_zero_records_counts_as_failure(self):
        """A device that answers nothing must not be reported as a success."""
        fn = lambda d, ts: [] if d.name == "silent" else [{"x": 1}]
        code, summary, _ = self.run_it([dev("ok"), dev("silent")], fn)
        self.assertEqual(code, EXIT_PARTIAL)
        self.assertEqual(summary["failed_devices"], {"silent": "no_records"})

    def test_device_errors_are_isolated(self):
        def fn(d, ts):
            if d.name == "bad":
                raise DeviceError("auth_failed", "HTTP 401")
            if d.name == "crash":
                raise ValueError("boom")
            return [{"x": 1}]
        code, summary, _ = self.run_it([dev("good"), dev("bad"), dev("crash")], fn)
        self.assertEqual(code, EXIT_PARTIAL)
        self.assertEqual(summary["failed_devices"], {"bad": "auth_failed", "crash": "error"})

    def test_all_failed(self):
        code, summary, _ = self.run_it([dev("a")], lambda d, ts: [])
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual(summary["status"], "failed")

    def test_sink_failure_is_fatal(self):
        code, summary, _ = self.run_it([dev("a")], lambda d, ts: [{"x": 1}], FailingSink())
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual(summary["status"], "sink_failed")

    def test_overlapping_run_is_skipped_not_clean(self):
        with single_instance(os.path.join(self.lock_dir, "t.lock")) as got:
            self.assertTrue(got)
            code, summary, _ = self.run_it([dev("a")], lambda d, ts: [{"x": 1}])
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
