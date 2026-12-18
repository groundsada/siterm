"""Golden tests: buildDiagram output must match what the Archify-era backend produced.

The goldens in test/fixtures/expected/ were generated once from the original
ArchifyTopology/ArchifyLayout code over the real site topologies and synthetic
fixtures; this module replays every case with the current code and asserts the
nodes, routed link geometry, health marks and cards are identical, including the
link class -> colour/dash mapping the viewer draws.
"""

import json
import os
import unittest

from SiteRMLibs.TopologyDiagram import (
    DOWN_LINK,
    SPEED_COLOURS,
    STATE_COLOURS,
    UNKNOWN_SPEED,
    buildDiagram,
)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
CARD_DOTS = {"slate": "#94a3b8", "amber": "#d97706", "cyan": "#0891b2", "emerald": "#059669", "rose": "#e11d48", "orange": "#ea580c", "violet": "#7c3aed"}


def linkStyle(cls):
    """(colour, dash) the viewer must draw for an Archify link class."""
    if cls == DOWN_LINK[0]:
        return STATE_COLOURS["FAILED"], "1 5"
    if cls == UNKNOWN_SPEED[0]:
        return STATE_COLOURS["UNKNOWN"], "4 3"
    return SPEED_COLOURS[cls], ""


def loadTopo(fixture):
    with open(os.path.join(FIXTURES, fixture)) as fd:
        return json.load(fd)


class TestGoldenParity(unittest.TestCase):
    """Every golden case replays to an identical diagram."""

    def test_all_cases(self):
        with open(os.path.join(FIXTURES, "cases.json")) as fd:
            cases = json.load(fd)
        self.assertGreater(len(cases), 100)
        failures = []
        for case in cases:
            with self.subTest(case=case):
                with open(os.path.join(FIXTURES, "expected", case + ".json")) as fd:
                    expected = json.load(fd)
                topo = loadTopo(expected["fixture"])
                got = buildDiagram(topo, expected["sitename"], expected["filters"] or None, expected["health"], cards=expected["cards"])
                gold = expected["golden"]
                self.assertEqual({node["label"] for node in got["nodes"]}, set(gold["nodes"]))
                for node in got["nodes"]:
                    ref = gold["nodes"][node["label"]]
                    self.assertEqual((node["pos"], node["size"], node["sublabel"]), (ref["pos"], ref["size"], ref["sublabel"]))
                self.assertEqual(got["subtitle"], gold["subtitle"])
                self.assertEqual(len(got["edges"]), len(gold["edges"]))
                for ref, edge in zip(gold["edges"], got["edges"]):
                    self.assertEqual(edge["id"], ref["id"])
                    self.assertEqual(len(edge["lines"]), len(ref["lines"]))
                    for old, line in zip(ref["lines"], edge["lines"]):
                        self.assertEqual(line["d"], old["d"])
                        self.assertEqual(line["width"], old["width"])
                        self.assertEqual(line["title"], old["title"])
                        self.assertEqual(line["off"], old["off"])
                        cls = old["cls"].removeprefix("st-")
                        if cls != "off":
                            colour, dash = linkStyle(cls)
                            self.assertEqual(line["color"], colour, f"{edge['id']} {cls}")
                            self.assertEqual(line["dash"], dash, f"{edge['id']} {cls}")
                    for oldRing, ring in zip(ref["rings"], edge["rings"]):
                        for field in ("cx", "cy", "rx", "ry"):
                            self.assertAlmostEqual(ring[field], oldRing[field], places=5)
                        self.assertEqual(ring["title"], oldRing["title"])
                self.assertEqual(
                    [(mark["id"], mark["state"], mark["title"]) for mark in sorted(got["marks"], key=lambda m: m["id"])],
                    [(mark["id"], mark["state"], mark["title"]) for mark in sorted(gold["marks"], key=lambda m: m["id"])],
                )
                for mark in got["marks"]:
                    self.assertEqual(mark["color"], STATE_COLOURS[mark["state"]])
                if expected["cards"]:
                    self.assertEqual([card["title"] for card in got["cards"]], [card["title"] for card in gold["cards"]])
                    for ref, card in zip(gold["cards"], got["cards"]):
                        self.assertEqual(card["dot"], CARD_DOTS[ref["dot"]])
                        self.assertEqual(
                            [item if isinstance(item, str) else item.get("text") for item in card["items"]],
                            [item if isinstance(item, str) else item.get("text") for item in ref["items"]],
                        )


class TestDiagramBasics(unittest.TestCase):
    """Structural expectations the endpoints rely on."""

    def test_nodes_edges_cards(self):
        topo = loadTopo("synthetic/simple.json")
        diagram = buildDiagram(topo, "T0_TEST")
        json.dumps(diagram)
        self.assertEqual({node["label"]: node["type"] for node in diagram["nodes"]}, {"sw0": "switch", "host0": "server"})
        self.assertEqual(len(diagram["edges"]), 1)
        edge = diagram["edges"][0]
        self.assertEqual({edge["source"], edge["target"]}, {node["id"] for node in diagram["nodes"]})
        line = edge["lines"][0]
        self.assertTrue(line["d"].startswith("M") and len(line["points"]) >= 2 and line["color"].startswith("#"))
        self.assertTrue(diagram["cards"])
        self.assertEqual(buildDiagram(topo, "T0_TEST", cards=False)["cards"], [])

    def test_filter_without_match(self):
        topo = loadTopo("synthetic/simple.json")
        self.assertEqual(buildDiagram(topo, "T0_TEST", {"switch": ["nope"], "server": ["nope"]})["nodes"], [])


if __name__ == "__main__":
    unittest.main()
