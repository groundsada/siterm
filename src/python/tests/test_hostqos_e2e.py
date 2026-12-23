# pylint: disable=missing-function-docstring,missing-module-docstring,redefined-outer-name,unused-argument,unused-import,wrong-import-order,ungrouped-imports
# ruff: noqa: F401, F811
"""Host QoS across slices: intent delta -> PolicyService parse and checks -> Agent FireQOS text."""

import pytest
from rdflib import Graph
from SiteFE.Intents.delta import buildDelta, buildHostQoSDelta
from SiteFE.Intents.network import SiteState, sitePrefix
from SiteRMLibs.CustomExceptions import OverlapException
from test_hostqos_agent import Harness, block, patched, run
from test_hostqos_policy import (
    CURRENT,
    LATER,
    NOW,
    SITE,
    Dbs,
    checker,
    hostinfo,
    parse,
    policy,
)

UID = "u1"
NIC_URI = f"{SITE}:h1:eth0"
ATLAS = {"name": "atlas", "prefix": "fd00:a71a:1::/64", "commit": 32000, "max": 100000}
CMS = {"name": "cms", "prefix": "10.1.0.0/16", "commit": 10000, "max": 50000}


def resolved(classes=(ATLAS, CMS), window=CURRENT):
    return {"classes": [dict(item) for item in classes], "_internal": {"start": window[0], "end": window[1], "uri": NIC_URI}}


def deltaOutput(policy, uid=UID, **kw):
    """Intent delta -> PolicyService.parseModel, the same path the real flow takes."""
    nt, uris = buildHostQoSDelta(resolved(**kw), uid)
    return parse(policy, nt), uris


@pytest.fixture
def pol(policy):
    info = hostinfo()
    info["hostinfo"]["NetInfo"]["interfaces"] = {"eth0": {"bwParams": {"maximumCapacity": 100000}, "vlan_range_list": [100, 101]}}
    info["updatedate"] = NOW + 10**9
    policy.hosts["h1"], policy.dbI = info, Dbs()
    return policy


def vsw(bw, window=CURRENT):
    uri = f"{SITE}:h1:service+vsw:conn+vswa"
    return uri, {
        "_params": {"existsDuring": {"start": window[0], "end": window[1]}},
        "h1": {"eth0": {"hasLabel": {"value": 100}, "hasService": {"type": "guaranteedCapped", "unit": "mbps", "reservableCapacity": bw}}},
    }


def test_parse_matches_contract_and_class_uris(pol):
    out, uris = deltaOutput(pol)
    assert sorted(out["hostqos"]) == sorted(uris) == [f"{NIC_URI}:conn+local+{UID}:class+atlas", f"{NIC_URI}:conn+local+{UID}:class+cms"]
    val = out["hostqos"][uris[0]]["h1"]["eth0"]
    assert val["_params"]["tag"] == f"local+{UID}" and val["_params"]["existsDuring"]["start"] == CURRENT[0] and val["_params"]["existsDuring"]["end"] == CURRENT[1]
    assert (val["hasService"]["reservableCapacity"], val["hasService"]["maximumCapacity"], val["hasService"]["unit"]) == (32000, 100000, "mbps")
    assert val["hasNetworkAddress"]["ipv6-prefix-list"]["value"] == ATLAS["prefix"]
    assert out["hostqos"][uris[1]]["h1"]["eth0"]["hasNetworkAddress"]["ipv4-prefix-list"]["value"] == CMS["prefix"]


def test_reduction_parses_to_same_entries(pol):
    add, _ = buildHostQoSDelta(resolved(), UID)
    red, _ = buildHostQoSDelta(resolved(), UID)
    assert Graph().parse(data=add, format="nt").isomorphic(Graph().parse(data=red, format="nt"))
    assert parse(pol, add)["hostqos"] == parse(pol, red)["hostqos"]


def test_delta_to_fireqos_text(pol, tmp_path):
    out, _ = deltaOutput(pol)
    text = run(Harness(tmp_path, out["hostqos"]))
    # intf_max 99000 - 42000 commits; block rate = 57000 + 42000 + 1000 reserve. Local prefix: dst on input, src on output.
    for qosType, side in (("input", "dst"), ("output", "src")):
        classes = [("atlas", 32000, 100000, f"match6 {side} {ATLAS['prefix']}"), ("cms", 10000, 50000, f"match4 {side} {CMS['prefix']}")]
        assert block(qosType, 100000, classes) in text
    assert text.count("interface46") == 2


def test_future_and_other_host_delta_not_applied(pol, tmp_path):
    out, _ = deltaOutput(pol, window=LATER)
    assert "class atlas" not in run(Harness(tmp_path, out["hostqos"]))
    out, _ = deltaOutput(pol)
    harness = Harness(tmp_path, out["hostqos"])
    harness.hostname = "other"
    assert "class atlas" not in run(harness)


def test_hostqos_and_vsw_count_together(pol, checker):
    out, _ = deltaOutput(pol, classes=[dict(ATLAS, commit=60000, max=60000)])
    uri, items = vsw(50000)
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, {**out, "vsw": {uri: items}}, out, True)
    old = {"vsw": dict([vsw(60000)])}
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, {**old, **deltaOutput(pol, classes=[dict(ATLAS, commit=50000, max=50000)])[0]}, old, True)
    small, _ = deltaOutput(pol, classes=[dict(ATLAS, commit=30000, max=30000)])
    checker.checkConflicts(pol, {**old, **small}, old, True)
    later, _ = deltaOutput(pol, classes=[dict(ATLAS, commit=50000, max=50000)], window=LATER)
    checker.checkConflicts(pol, {**old, **later}, old, True)


def test_path_intent_delta_unchanged():
    main = {"site": {"domain": "example.org", "year": "2024", "switch": []}, "sw1": {"vsw": "sw1"}}
    state = SiteState("site", main, {}, {}, {}, {}, NOW)
    port = f"{SITE}:h1:eth0"
    swport = f"{SITE}:sw1:port1"
    conn = {
        "vlan_tag": 100,
        "bandwidth": {"qos_class": "guaranteedCapped", "capacity": 1000},
        "_internal": {
            "start": CURRENT[0],
            "end": CURRENT[1],
            "ports": [{"node": "h1", "port": "eth0", "role": "host", "uri": port}, {"node": "sw1", "port": "port1", "role": "switch", "uri": swport}],
            "links": [({"node": "h1", "port": "eth0"}, {"node": "sw1", "port": "port1"})],
        },
    }
    nt, subnets = buildDelta(state, {"connections": [conn]}, "p1")
    graph = Graph().parse(data=nt, format="nt")
    assert subnets == [f"{sitePrefix(state)}:sw1:service+vsw:conn+local+p1:vlan+100"]
    assert len(graph) == 53
    assert not any("class+" in str(term) or "hostqos" in str(term) for triple in graph for term in triple)
