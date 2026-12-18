"""Unit tests for the topology diagram JSON the React Flow viewer renders.

No SiteFE instance, config, or database required.
"""

import json
import unittest

from SiteRMLibs.TopologyDiagram import buildDiagram

TOPOLOGY = {
    "sw0": {"DeviceInfo": {"type": "switch"}, "topo": {"Ethernet1": {"device": "host0", "port": "eth0", "bandwidth": 100000}}},
    "host0": {"DeviceInfo": {"type": "server"}, "topo": {"eth0": {"device": "sw0", "port": "Ethernet1", "bandwidth": 100000}}},
}


class TestTopologyDiagram(unittest.TestCase):
    """buildDiagram output is plain JSON with nodes placed and one drawn line per physical link."""

    def test_nodes_edges_cards(self):
        """Two linked devices give two nodes, one edge with a coloured line, and legend cards."""
        diagram = buildDiagram(TOPOLOGY, "T0_TEST")
        json.dumps(diagram)
        self.assertEqual({node["label"]: node["type"] for node in diagram["nodes"]}, {"sw0": "switch", "host0": "server"})
        self.assertEqual(len(diagram["edges"]), 1)
        edge = diagram["edges"][0]
        self.assertEqual({edge["source"], edge["target"]}, {node["id"] for node in diagram["nodes"]})
        line = edge["lines"][0]
        self.assertTrue(line["d"].startswith("M") and len(line["points"]) >= 2 and line["color"].startswith("#"))
        self.assertTrue(diagram["cards"])
        self.assertEqual(buildDiagram(TOPOLOGY, "T0_TEST", cards=False)["cards"], [])

    def test_filter_without_match(self):
        """A filter that selects no switch leaves no nodes, which the endpoints answer with 404."""
        self.assertEqual(buildDiagram(TOPOLOGY, "T0_TEST", {"switch": ["nope"], "server": ["nope"]})["nodes"], [])


if __name__ == "__main__":
    unittest.main()
