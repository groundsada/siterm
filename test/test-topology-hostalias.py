"""Unit tests for WAN peers built from host isAlias interfaces that no switch reported.

Runs Topology.gettopology and buildGraph against stub database and file objects; no SiteFE instance, config or database required.
"""

import os
import tempfile
import unittest
from unittest import mock

with tempfile.NamedTemporaryFile("w", suffix=".yaml") as _conf:
    _conf.write("SITENAME: T0_TEST\n")
    _conf.flush()
    with (
        mock.patch.dict(os.environ, {"SITERM_CONFIG_FILE": _conf.name}),
        mock.patch("SiteRMLibs.GitConfig.getGitConfig", return_value={}),
        mock.patch("SiteRMLibs.MainUtilities.getDBConnObj"),
    ):
        from SiteFE.SNMPMonitoring.snmpmon import Topology
        from SiteRMLibs.TopologyGraph import buildGraph

# pylint: disable=protected-access

ALIAS = "urn:ogf:network:al2s.example.edu:2023:node+core1.alba:port+HundredGigE0_0_0_%s"
LOCAL = "urn:ogf:network:local.io:2023:s0:port1"
SWITCH_MAC = "cc:dd:ee:ff:00:01"


class StubConfig(dict):
    """Config with the few accessors Topology uses."""

    def has_option(self, section, option):
        return section == "general" and option == "sitename"

    def get(self, section, option=None):
        return "T0_TEST" if option == "sitename" else dict.get(self, section)


def _host(name, lldp, **intfs):
    config = {"agent": {"hostname": name, "interfaces": list(intfs)}, **{intf: {"isAlias": alias} for intf, alias in intfs.items()}}
    speeds = {intf: {"bwParams": {"portSpeed": 100000}} for intf in intfs}
    return {"Summary": {"config": config}, "NetInfo": {"interfaces": speeds, "lldp": lldp}}


def _lldp(*pairs):
    return {intf: {"remote_chassis_id": mac, "remote_port_id": "Eth1", "speed": 100000} for intf, mac in pairs}


HOSTS = {
    "alba": _host("alba", _lldp(("e0", "aa:bb:cc:00:00:01"), ("e1", "aa:bb:cc:00:00:01")), e0=ALIAS % 26, e1=ALIAS % 27),
    "behind": _host("behind", _lldp(("e0", SWITCH_MAC)), e0=ALIAS % 30),
    "internal": _host("internal", _lldp(("e0", "aa:bb:cc:00:00:02")), e0=LOCAL),
    "plain": _host("plain", _lldp(("e0", "aa:bb:cc:00:00:03")), e0=""),
}


class StubDB:
    """Switch and host rows as the SiteFE database returns them."""

    def get(self, table, **_kwargs):
        if table == "switch":
            facts = {"ansible_net_info": {"macs": [SWITCH_MAC]}, "ansible_net_lldp": {}, "ansible_net_interfaces": {}}
            return [{"device": "s0", "output": {"event_data": {"res": {"ansible_facts": facts}}}, "updatedate": 1}]
        return [{"hostinfo": name} for name in HOSTS]


class StubDir:
    """File helper that serves HOSTS and records what is written."""

    written = {}

    def getFileContentAsJson(self, name):
        return HOSTS[name]

    def dumpFileContentAsJson(self, _fname, content):
        self.written = content


def _topology():
    topo = Topology.__new__(Topology)
    topo.config = StubConfig({"MAIN": {"T0_TEST": {"domain": "local.io", "switch": ["s0"]}, "s0": {"ports": {"1_1": {"capacity": 100000}}}}})
    topo.sitename = "T0_TEST"
    topo.dbI = StubDB()
    topo.diragent = StubDir()
    topo.topodir = "/unused"
    topo.gettopology()
    return topo.diragent.written


class HostAliasLinksTest(unittest.TestCase):
    """Hosts whose neighbour no known switch owns draw their isAlias as one WAN peer per alias domain."""

    def setUp(self):
        with mock.patch("builtins.print"):
            self.out = _topology()

    def test_one_peer_per_domain_with_every_unlinked_interface(self):
        peers = {name: entry for name, entry in self.out.items() if entry["DeviceInfo"]["type"] == "cloud"}
        self.assertEqual(list(peers), ["al2s.example.edu"])
        self.assertEqual(
            peers["al2s.example.edu"]["topo"],
            {
                "core1.alba:HundredGigE0_0_0_26": {"device": "alba", "port": {"isAlias": ALIAS % 26}, "localport": "e0", "bandwidth": 100000},
                "core1.alba:HundredGigE0_0_0_27": {"device": "alba", "port": {"isAlias": ALIAS % 27}, "localport": "e1", "bandwidth": 100000},
            },
        )

    def test_switch_matched_and_internal_hosts_get_no_peer(self):
        self.assertEqual(self.out["behind"]["topo"]["e0"]["device"], "s0")
        linked = {link["device"] for entry in self.out.values() if entry["DeviceInfo"]["type"] == "cloud" for link in entry["topo"].values()}
        self.assertEqual(linked, {"alba"})

    def test_graph_joins_host_to_peer_with_both_links(self):
        graph = buildGraph(self.out, "T0_TEST")
        edge = next(edge for edge in graph["edges"] if "alba" in (edge["source"], edge["target"]))
        self.assertEqual({edge["source"], edge["target"]}, {"al2s.example.edu", "alba"})
        self.assertEqual(len(edge["ports"]), 2)
        self.assertEqual(edge["scope"], "interdomain")


if __name__ == "__main__":
    unittest.main()
