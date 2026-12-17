import unittest
from unittest import mock

from dco.collectors import snmp
from dco.config import Device


class ParseTests(unittest.TestCase):
    def test_parse_walk(self):
        out = ('.1.3.6.1.2.1.31.1.1.1.1.1 "Ethernet0"\n'
               '.1.3.6.1.2.1.31.1.1.1.1.5 "Ethernet4"\n'
               '.1.3.6.1.2.1.2.2.1.8.1 1\n')
        self.assertEqual(snmp.parse_walk(out, snmp.IF_NAME), {"1": "Ethernet0", "5": "Ethernet4"})

    def test_timeticks(self):
        self.assertEqual(snmp.parse_timeticks("1:2:03:04.50"), 86400 + 7200 + 184)
        self.assertEqual(snmp.parse_timeticks("2:03:04"), 7384)
        self.assertEqual(snmp.parse_timeticks("123456"), 1234)
        self.assertIsNone(snmp.parse_timeticks(""))


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.dev = Device(name="leaf01", address="300.0.1.1", kind="network", vendor="sonic")

    def test_unreachable(self):
        with mock.patch.object(snmp, "snmp_get", return_value=""):
            with self.assertRaises(snmp.DeviceError):
                snmp.collect(self.dev, 1)

    def test_expected_up_ports(self):
        walks = {
            snmp.IF_NAME: {"1": "Eth0", "2": "Eth1", "3": "Eth2"},
            snmp.IF_OPER: {"1": "1", "2": "2", "3": "2"},
            snmp.IF_ADMIN: {"1": "1", "2": "1", "3": "1"},
            snmp.IF_ALIAS: {"2": "uplink-to-spine"},     # Eth1 described but down
        }
        gets = {snmp.SYS_NAME: "leaf01", snmp.SYS_UPTIME: "100"}
        with mock.patch.object(snmp, "snmp_get", side_effect=lambda d, o: gets.get(o, "")), \
             mock.patch.object(snmp, "snmp_walk", side_effect=lambda d, o: walks.get(o, {})):
            recs = snmp.collect(self.dev, 1)
        ports = {r["if_name"]: r for r in recs if r["record_type"] == "interface_counters"}
        self.assertEqual(set(ports), {"Eth0", "Eth1"})    # undescribed down port dropped
        self.assertEqual(ports["Eth1"]["oper_up_num"], 0)
        self.assertEqual(ports["Eth1"]["expected_up_num"], 1)

    def test_base_args_snmpv3(self):
        self.dev.options = {"priv_proto": "AES-256"}
        args = snmp.base_args(self.dev)
        self.assertIn("-v3", args)
        self.assertEqual(args[args.index("-x") + 1], "AES-256")
        self.assertEqual(args[args.index("-a") + 1], "SHA-256")


if __name__ == "__main__":
    unittest.main()
