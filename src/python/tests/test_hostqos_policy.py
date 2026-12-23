# pylint: disable=missing-function-docstring,missing-module-docstring,too-many-instance-attributes,arguments-differ,protected-access,redefined-outer-name,missing-class-docstring,too-few-public-methods,too-many-arguments,too-many-positional-arguments
import copy
import logging
import sys
import time
import types

import pytest
from rdflib import Graph, URIRef

try:
    import SiteRMLibs.Backends.main as _backends_main  # noqa: F401
except Exception:  # noqa: BLE001  # pylint: disable=broad-except
    # Switch backends need ansible and a site config on disk; PolicyService only needs the name.
    for _name in [name for name in sys.modules if name.startswith("SiteRMLibs.Backends")]:
        if _name != "SiteRMLibs.Backends":
            del sys.modules[_name]
    _stub = types.ModuleType("SiteRMLibs.Backends.main")
    _stub.Switch = object
    sys.modules["SiteRMLibs.Backends.main"] = _stub

# pylint: disable=wrong-import-position
from SiteFE.LookUpService.modules.deltainfo import DeltaInfo
from SiteFE.LookUpService.modules.rdfhelper import RDFHelper
from SiteFE.PolicyService.deltachecks import ConflictChecker
from SiteFE.PolicyService.policyService import PolicyService
from SiteRMLibs.BWService import BWService
from SiteRMLibs.CustomExceptions import (
    NoSectionError,
    OverlapException,
    ServiceNotReady,
)
from SiteRMLibs.MainUtilities import convertTSToDatetime

SITE = "urn:ogf:network:test.net:2024"
NML = "http://schemas.ogf.org/nml/2013/03/base#"
MRS = "http://schemas.ogf.org/mrs/2013/12/topology#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
LONG = "http://www.w3.org/2001/XMLSchema#long"
NOW = int(time.time())
CURRENT = (NOW - 100, NOW + 100000)
LATER = (NOW + 200000, NOW + 300000)
PREFIXES = {
    "site": SITE,
    "nml": NML,
    "mrs": MRS,
    "rdf": RDF,
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "schema": "http://schemas.ogf.org/nml/2012/10/ethernet",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}


def classUri(uid="u1", host="h1", nic="nic1", name="atlas"):
    return f"{SITE}:{host}:{nic}:conn+local+{uid}:class+{name}"


def hostqosNT(uid="u1", host="h1", nic="nic1", name="atlas", prefix="fd00:a71a:1::/64", commit=1000, maxbw=2000, window=CURRENT, **bad):
    """Hand written N-Triples of one class, as in the contract. Keyword overrides break one field."""
    cls = classUri(uid, host, nic, name)
    tag = bad.get("tag", f"local+{uid}")
    kind = bad.get("kind", "ipv6-prefix-list" if ":" in prefix else "ipv4-prefix-list")
    svc = f"<{cls}:service+bw>"
    addr = f"<{cls}:{kind}+x>"
    lines = [
        f"<{SITE}:{host}:{nic}> <{NML}hasBidirectionalPort> <{cls}> .",
        f"<{cls}> <{RDF}type> <{NML}BidirectionalPort> .",
        f'<{cls}> <{MRS}tag> "{tag}" .',
        f"<{cls}> <{NML}hasService> {svc} .",
        f"{svc} <{RDF}type> <{MRS}BandwidthService> .",
        f'{svc} <{MRS}type> "{bad.get("type", "guaranteedCapped")}" .',
        f'{svc} <{MRS}unit> "{bad.get("unit", "mbps")}" .',
        f'{svc} <{MRS}priority> "0" .',
        f'{svc} <{MRS}granularity> "100" .',
        f'{svc} <{MRS}reservableCapacity> "{commit}"^^<{LONG}> .',
        f'{svc} <{MRS}maximumCapacity> "{maxbw}"^^<{LONG}> .',
        f'{svc} <{MRS}availableCapacity> "{commit}"^^<{LONG}> .',
        f"<{cls}> <{MRS}hasNetworkAddress> {addr} .",
        f"{addr} <{RDF}type> <{MRS}NetworkAddress> .",
        f'{addr} <{MRS}type> "{kind}" .',
        f'{addr} <{MRS}value> "{prefix}" .',
    ]
    if window:
        lines += [
            f"<{cls}> <{NML}existsDuring> <{cls}:lifetime> .",
            f"<{cls}:lifetime> <{RDF}type> <{NML}Lifetime> .",
            f'<{cls}:lifetime> <{NML}start> "{convertTSToDatetime(window[0])}" .',
            f'<{cls}:lifetime> <{NML}end> "{convertTSToDatetime(window[1])}" .',
        ]
    if bad.get("drop") == "service":
        lines = [line for line in lines if "service+bw" not in line]
    return "\n".join(lines) + "\n"


class Cfg(dict):
    """Stub config: no switches, no per-host sections."""

    def get(self, section, *args, key=None):
        key = args[0] if args else key
        if key == "switch":
            return []
        if section == "h1" or key == "labelswapping":
            raise NoSectionError("none")
        return None


class Switch:
    """Stub switch inventory with no switches."""

    @staticmethod
    def getAllSwitches():
        return []

    @staticmethod
    def getSystemValidPortName(port):
        return port


def hostinfo(maxbw=100000, kube=False):
    nics = {"nic1": {"bwParams": {"maximumCapacity": maxbw}, "vlan_range_list": [100, 101]}}
    info = {"NetInfo": {"interfaces": nics}, "Summary": {"hostqos": True, "config": {"agent": {}}}}
    if kube:
        info["KubeInfo"] = {"isAlias": {"nic1": {}}}
    return {"hostinfo": info, "updatedate": NOW}


@pytest.fixture
def policy():
    pol = object.__new__(PolicyService)
    pol.sitename, pol.logger, pol.prefixes, pol.switch = "test", logging.getLogger("t"), dict(PREFIXES), Switch()
    pol.config = Cfg({"test": {"default_params": {"starttime": {"seconds": 10}, "endtime": {"days": 90}}}})
    pol.hosts = {"h1": hostinfo()}
    pol.bidPorts, pol.scannedPorts, pol.scannedRoutes, pol.startend, pol.newActive = {}, {}, [], {}, {}
    pol.defaultBW = {"availableCapacity": 100, "granularity": 100, "maximumCapacity": 100, "priority": 0, "reservableCapacity": 100, "type": "bestEffort", "unit": "mbps"}
    return pol


def parse(policy, nt):
    graph = Graph()
    graph.parse(data=nt, format="nt")
    return policy.parseModel(graph)


class Dbs:
    """Minimal DB stub: one fresh Ruler service row."""

    state = "OK"

    def get(self, *_args, **_kwargs):
        return [{"updatedate": NOW + 10**9, "servicestate": self.state}]


@pytest.fixture
def checker():
    chk = object.__new__(ConflictChecker)
    chk.sitename, chk.config, chk.logger = "test", Cfg(), logging.getLogger("t")
    chk.newid, chk.oldid, chk.checkmethod = "", "", ""
    return chk


@pytest.fixture
def pol(policy):
    policy.dbI = Dbs()
    policy.hosts["h1"]["updatedate"] = NOW + 10**9
    return policy


def entry(uid="u1", name="atlas", prefix="fd00:a71a:1::/64", commit=1000, maxbw=2000, window=CURRENT, host="h1", nic="nic1"):
    """activeDeltas shape of one class (contract 3)."""
    cls = classUri(uid, host, nic, name)
    kind = "ipv6-prefix-list" if ":" in prefix else "ipv4-prefix-list"
    return cls, {
        host: {
            nic: {
                "uri": cls,
                "_params": {"tag": f"local+{uid}", "existsDuring": {"start": window[0], "end": window[1], "uri": f"{cls}:lifetime"}},
                "hasService": {
                    "uri": f"{cls}:service+bw",
                    "type": "guaranteedCapped",
                    "unit": "mbps",
                    "priority": "0",
                    "granularity": "100",
                    "reservableCapacity": commit,
                    "maximumCapacity": maxbw,
                    "availableCapacity": commit,
                },
                "hasNetworkAddress": {kind: {"uri": f"{cls}:{kind}+x", "type": kind, "value": prefix}},
            }
        }
    }


def vsw(bw, window=CURRENT, uri=f"{SITE}:h1:service+vsw:conn+vswa"):
    return uri, {
        "_params": {"existsDuring": {"start": window[0], "end": window[1]}},
        "h1": {"nic1": {"hasLabel": {"value": 100}, "hasService": {"type": "guaranteedCapped", "unit": "mbps", "reservableCapacity": bw}}},
    }


def conf(*items, section="hostqos"):
    return {section: dict(items)}


# ---------------------------------------------------------------- parsing


def test_hostqos_delta_is_not_ignored(policy):
    out = parse(policy, hostqosNT())
    cls, expected = entry()
    assert out["hostqos"][cls] == expected


def test_ipv4_class_and_several_classes(policy):
    out = parse(policy, hostqosNT(name="a", prefix="10.0.1.0/24") + hostqosNT(name="b_2", prefix="10.0.2.0/24", commit=5, maxbw=5))
    assert set(out["hostqos"]) == {classUri(name="a"), classUri(name="b_2")}
    assert out["hostqos"][classUri(name="a")]["h1"]["nic1"]["hasNetworkAddress"] == {
        "ipv4-prefix-list": {"uri": f"{classUri(name='a')}:ipv4-prefix-list+x", "type": "ipv4-prefix-list", "value": "10.0.1.0/24"}
    }


def test_missing_lifetime_gets_default_window(policy):
    out = parse(policy, hostqosNT(window=None))
    life = out["hostqos"][classUri()]["h1"]["nic1"]["_params"]["existsDuring"]
    assert life["uri"] == f"{classUri()}:lifetime" and life["end"] > life["start"] > NOW


@pytest.mark.parametrize(
    "bad",
    [
        {"prefix": "fd00:a71a:1::1/64"},
        {"prefix": "10.0.0.1/24"},
        {"prefix": "10.0.0.0/33"},
        {"prefix": "0.0.0.0/0"},
        {"prefix": "10.0.0.0/7"},
        {"prefix": "8000::/1"},
        {"prefix": "fe80::%a$(id)b/64"},
        {"prefix": "fe80::%a\\nclass evil commit 1mbit max 1mbit\\n    match6 src ::/64"},
        {"prefix": "not-a-prefix"},
        {"kind": "ipv4-prefix-list"},
        {"commit": 0},
        {"commit": 5000, "maxbw": 1000},
        {"commit": "abc"},
        {"unit": "gbps"},
        {"type": "bestEffort"},
        {"tag": "local+other"},
        {"tag": "attacker"},
        {"drop": "service"},
        {"name": "x" * 33},
        {"name": "has.dot"},
    ],
)
def test_malformed_class_is_dropped(policy, bad):
    out = parse(policy, hostqosNT(**bad))
    assert "hostqos" not in out


def test_good_class_survives_a_bad_sibling(policy):
    out = parse(policy, hostqosNT(name="bad", commit=0) + hostqosNT(name="good", prefix="10.0.2.0/24"))
    assert list(out["hostqos"]) == [classUri(name="good")]


def test_class_not_taken_by_kube_scan(policy):
    policy.hosts["h1"] = hostinfo(kube=True)
    out = parse(policy, hostqosNT())
    assert classUri() in out["hostqos"] and classUri() not in out.get("kube", {})


def test_malformed_class_not_taken_by_kube_scan(policy):
    policy.hosts["h1"] = hostinfo(kube=True)
    out = parse(policy, hostqosNT(prefix="10.0.0.1/24"))
    assert "hostqos" not in out and classUri() not in out.get("kube", {})


def test_instance_override_reaches_hostqos(policy):
    cls, items = entry()
    policy.dbI = types.SimpleNamespace(
        get=lambda *a, **k: [{"id": 1, "instanceid": cls, "insertdate": NOW, "starttimestamp": 5, "endtimestamp": 6}],
        delete=lambda *a, **k: None,
    )
    newconf, modified = policy._instanceoverride({"hostqos": {cls: items}})
    assert modified and newconf["hostqos"][cls]["h1"]["nic1"]["_params"]["existsDuring"]["end"] == 6


# ---------------------------------------------------------------- checks: capacity both ways


def test_hostqos_over_existing_hostqos_in_overlapping_window_rejected(pol, checker):
    old = conf(entry(uid="u1", commit=60000, maxbw=60000, prefix="10.0.1.0/24"))
    new = conf(entry(uid="u1", commit=60000, maxbw=60000, prefix="10.0.1.0/24"), entry(uid="u2", commit=50000, maxbw=50000, prefix="10.0.2.0/24"))
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, new, old, True)


def test_hostqos_in_non_overlapping_window_passes(pol, checker):
    old = conf(entry(uid="u1", commit=60000, maxbw=60000, prefix="10.0.1.0/24"))
    new = conf(entry(uid="u1", commit=60000, maxbw=60000, prefix="10.0.1.0/24"), entry(uid="u2", commit=50000, maxbw=50000, prefix="10.0.2.0/24", window=LATER))
    checker.checkConflicts(pol, new, old, True)


def test_sibling_classes_of_one_delta_are_summed(pol, checker):
    new = conf(entry(name="a", commit=60000, maxbw=60000, prefix="10.0.1.0/24"), entry(name="b", commit=50000, maxbw=50000, prefix="10.0.2.0/24"))
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, new, {}, True)


def test_hostqos_counts_existing_vsw(pol, checker):
    old = {"vsw": dict([vsw(60000)])}
    new = {**old, **conf(entry(commit=50000, maxbw=50000))}
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, new, old, True)


def test_vsw_over_existing_hostqos_rejected_but_not_in_other_window(pol, checker):
    old = conf(entry(commit=60000, maxbw=60000))
    uri, items = vsw(50000)
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, {**old, "vsw": {uri: items}}, old, True)
    uri, items = vsw(50000, window=LATER)
    checker.checkConflicts(pol, {**old, "vsw": {uri: items}}, old, True)


def test_vsw_checks_unchanged(pol, checker):
    uri, items = vsw(60000)
    old = {"vsw": {uri: items}}
    uri2, items2 = vsw(30000, uri=f"{SITE}:h1:service+vsw:conn+vswb")
    items2["h1"]["nic1"]["hasLabel"]["value"] = 101
    checker.checkConflicts(pol, {"vsw": {uri: items, uri2: items2}}, old, True)
    uri3, items3 = vsw(50000, uri=f"{SITE}:h1:service+vsw:conn+vswc")
    items3["h1"]["nic1"]["hasLabel"]["value"] = 101
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, {"vsw": {uri: items, uri3: items3}}, old, True)


def test_reserve_is_not_taken_out_twice(pol, checker):
    # maximumCapacity is already published less reservedCapacity, so a class may commit all of it, as a circuit may
    pol.hosts["h1"]["hostinfo"]["NetInfo"]["interfaces"]["nic1"]["bwParams"] = {"maximumCapacity": 99000, "reservedCapacity": 1000}
    checker.checkConflicts(pol, conf(entry(commit=99000, maxbw=99000)), {}, True)
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, conf(entry(commit=99001, maxbw=99000)), {}, True)
    old = {"vsw": dict([vsw(84000)])}
    checker.checkConflicts(pol, {**old, **conf(entry(commit=15000, maxbw=15000))}, old, True)
    with pytest.raises(OverlapException, match="Insufficient bandwidth"):
        checker.checkConflicts(pol, {**old, **conf(entry(commit=15001, maxbw=15001))}, old, True)


def test_class_count_per_nic_is_capped(pol, checker):
    many = [entry(uid=f"u{i}", name=f"c{i}", prefix=f"10.{i}.0.0/16", commit=1, maxbw=1) for i in range(65)]
    checker.checkConflicts(pol, conf(*many[:64]), {}, True)
    with pytest.raises(OverlapException, match="exceeds 64 classes"):
        checker.checkConflicts(pol, conf(*many), {}, True)


def test_class_max_above_nic_capacity_rejected(pol, checker):
    with pytest.raises(OverlapException, match="capacity"):
        checker.checkConflicts(pol, conf(entry(commit=1000, maxbw=200000)), {}, True)


# ---------------------------------------------------------------- checks: prefix, host, time


def test_overlapping_prefix_of_other_intent_rejected(pol, checker):
    old = conf(entry(uid="u1", prefix="10.0.0.0/16"))
    new = conf(entry(uid="u1", prefix="10.0.0.0/16"), entry(uid="u2", prefix="10.0.5.0/24"))
    with pytest.raises(OverlapException, match="overlap"):
        checker.checkConflicts(pol, new, old, True)


def test_overlapping_prefix_allowed_in_other_window_or_nic(pol, checker):
    pol.hosts["h1"]["hostinfo"]["NetInfo"]["interfaces"]["nic2"] = {"bwParams": {"maximumCapacity": 100000}}
    old = conf(entry(uid="u1", prefix="10.0.0.0/16"))
    later = conf(entry(uid="u1", prefix="10.0.0.0/16"), entry(uid="u2", prefix="10.0.5.0/24", window=LATER))
    checker.checkConflicts(pol, later, old, True)
    other = conf(entry(uid="u1", prefix="10.0.0.0/16"), entry(uid="u2", prefix="10.0.5.0/24", nic="nic2"))
    checker.checkConflicts(pol, other, old, True)


def test_unknown_host_rejected(pol, checker):
    with pytest.raises(OverlapException, match="not known"):
        checker.checkConflicts(pol, conf(entry(host="nohost")), {}, True)


def test_new_class_already_ended_rejected(pol, checker):
    with pytest.raises(OverlapException, match="End date is in past"):
        checker.checkConflicts(pol, conf(entry(window=(NOW - 1000, NOW - 10))), {}, True)


def test_dead_host_rejected(pol, checker):
    pol.hosts["h1"]["updatedate"] = 0
    with pytest.raises(OverlapException, match="did not update"):
        checker.checkConflicts(pol, conf(entry()), {}, True)


def test_removal_is_accepted_whatever_the_host_state(pol, checker):
    old = conf(entry(uid="u1", prefix="10.0.1.0/24"), entry(uid="u2", prefix="10.0.2.0/24"))
    pol.dbI.state = "WARNING"  # the Agent cannot start FireQOS for a class
    pol.hosts["h1"]["updatedate"] = 0  # and the host is silent
    checker.checkConflicts(pol, conf(entry(uid="u1", prefix="10.0.1.0/24")), old, True)
    checker.checkConflicts(pol, {"hostqos": {}}, old, True)
    with pytest.raises(OverlapException, match="did not update"):  # an addition still needs a live host
        checker.checkConflicts(pol, conf(entry(uid="u1", prefix="10.0.1.0/24"), entry(uid="u3", prefix="10.0.3.0/24")), old, True)
    pol.hosts["h1"]["updatedate"] = NOW + 10**9
    with pytest.raises(ServiceNotReady, match="not OK"):  # and a Ruler in state OK
        checker.checkConflicts(pol, conf(entry(uid="u1", prefix="10.0.1.0/24"), entry(uid="u3", prefix="10.0.3.0/24")), old, True)


def test_vsw_removal_still_needs_a_live_host(pol, checker):
    uri, items = vsw(1000)
    pol.dbI.state = "WARNING"
    with pytest.raises(ServiceNotReady, match="not OK"):
        checker.checkConflicts(pol, {"vsw": {}}, {"vsw": {uri: items}}, True)


def test_accepted_class_is_not_rechecked(pol, checker):
    items = conf(entry(commit=60000, maxbw=60000))
    checker.checkConflicts(pol, {**items, "vsw": {}}, {**copy.deepcopy(items), "vsw": {}, "x": 1}, True)


def test_ended_classes_are_cleaned(checker):
    live, ended = entry(uid="live"), entry(uid="old", window=(NOW - 1000, NOW - 10))
    newconf, cleaned = checker.checkActiveConfig(conf(live, ended))
    assert list(newconf["hostqos"]) == [live[0]] and cleaned == [ended[0]]


# ---------------------------------------------------------------- model emitter and availability


class Emitter(DeltaInfo, RDFHelper):
    """DeltaInfo model emitter over a prebuilt output."""

    def __init__(self, output):
        super().__init__()
        self.newGraph, self.prefixes, self._addedTriples = Graph(), dict(PREFIXES), set()
        self.sitename, self.switch, self.logger = "test", Switch(), logging.getLogger("t")
        self.activeDeltas = {"output": output}


def test_model_gets_class_with_lifetime_service_and_prefix(policy):
    out = parse(policy, hostqosNT())
    emitter = Emitter(out)
    emitter.addDeltaInfo()
    cls = classUri()

    def nml(key):
        return URIRef(NML + key)

    def mrs(key):
        return URIRef(MRS + key)

    uref = URIRef
    graph = emitter.newGraph
    assert (uref(f"{SITE}:h1:nic1"), nml("hasBidirectionalPort"), uref(cls)) in graph
    assert str(graph.value(uref(f"{cls}:lifetime"), nml("start"))) == convertTSToDatetime(CURRENT[0])
    assert str(graph.value(uref(f"{cls}:lifetime"), nml("end"))) == convertTSToDatetime(CURRENT[1])
    assert str(graph.value(uref(cls), mrs("tag"))) == "local+u1"
    assert int(graph.value(uref(f"{cls}:service+bw"), mrs("reservableCapacity"))) == 1000
    assert int(graph.value(uref(f"{cls}:service+bw"), mrs("maximumCapacity"))) == 2000
    assert str(graph.value(uref(f"{cls}:ipv6-prefix-list+x"), mrs("value"))) == "fd00:a71a:1::/64"
    # the emitted model parses back into the same activeDeltas entry
    assert parse(policy, emitter.newGraph.serialize(format="nt"))["hostqos"] == out["hostqos"]
    assert out["hostqos"][cls]["h1"]["nic1"]["hasService"]["uri"] == f"{cls}:service+bw"


class Remaining(BWService):
    logger = logging.getLogger("t")

    def __init__(self, output):
        super().__init__()
        self.activeDeltas = {"output": output}


def test_remaining_capacity_subtracts_started_hostqos_only():
    out = {"hostqos": dict([entry(uid="a", commit=1000), entry(uid="b", commit=500, window=LATER), entry(uid="c", commit=700, window=(NOW - 100, NOW - 1))])}
    assert Remaining(out)._calculateRemaining("h1", "nic1", 10000, "100%") == 9000
    assert Remaining(out)._calculateRemaining("h1", "nic2", 10000, "100%") == 10000


def test_remaining_capacity_vsw_unchanged():
    out = {"vsw": dict([vsw(300)])}
    assert Remaining(out)._calculateRemaining("h1", "nic1", 10000, "100%") == 9700


# ---------------------------------------------------------------- malformed class is rejected at accept time


@pytest.fixture
def accepting(policy, monkeypatch):
    """PolicyService.acceptDelta with the DB, model and file access stubbed out. Returns (policy, run(addition, reduction, model))."""
    failed = []
    monkeypatch.setattr("SiteFE.PolicyService.policyService.getActiveDeltas", lambda _cls: {"output": {}})
    policy.conflictChecker = types.SimpleNamespace(checkConflicts=lambda *_a, **_k: False)
    policy.stateMachine = types.SimpleNamespace(failed=lambda _db, delta: failed.append(delta), accepting=lambda *_a: None)
    policy.siteDB = types.SimpleNamespace(removeFile=lambda _p: None, getFileContentAsJson=lambda path: path)
    policy._refreshHosts = lambda: None  # pylint: disable=protected-access
    policy._addAllPendingDeltas = lambda graph: graph  # pylint: disable=protected-access
    policy.dbI = None

    def run(addition="", reduction="", model=""):
        graph = Graph()
        graph.parse(data=model, format="nt")
        policy.deltaToModel = lambda *_a: graph

        def apply(current, content):
            current.parse(data=content.get("addition", ""), format="nt")
            current -= Graph().parse(data=content.get("reduction", ""), format="nt")

        policy._addDeltasToModel = apply  # pylint: disable=protected-access
        content = {key: val for key, val in (("addition", addition), ("reduction", reduction)) if val}
        return policy.acceptDelta({"content": content}), failed

    return policy, run


@pytest.mark.parametrize(
    "bad,reason",
    [
        ({"prefix": "fe80::%a$(id)b/64"}, "prefix"),
        ({"prefix": "10.0.0.0/7"}, "prefix"),
        ({"commit": 0}, "capacities"),
        ({"commit": "abc"}, "whole numbers"),
        ({"name": "x" * 33}, "class name"),
        ({"name": "has.dot"}, "class name"),
        ({"tag": "attacker"}, "tag"),
    ],
)
def test_malformed_class_in_addition_is_rejected(accepting, bad, reason):
    _pol, run = accepting
    out, failed = run(addition=hostqosNT(**bad))
    assert out["State"] == "failed" and failed
    msg = out["Error"]["errMsg"]
    assert "Malformed host QoS class" in msg and f"{SITE}:h1:nic1:conn+local+u1:class+" in msg and reason in msg


def test_good_class_in_addition_is_accepted(accepting):
    _pol, run = accepting
    out, failed = run(addition=hostqosNT())
    assert out["State"] == "accepted" and not failed


def test_removal_of_a_malformed_class_is_accepted(accepting):
    _pol, run = accepting
    bad = hostqosNT(prefix="10.0.0.0/7")
    out, failed = run(reduction=bad, model=bad)  # the class is in the model but dropped by the parser; the delta only removes it
    assert out["State"] == "accepted" and not failed


def test_existing_malformed_class_does_not_block_other_additions(accepting):
    _pol, run = accepting
    out, failed = run(addition=hostqosNT(name="good", prefix="10.0.2.0/24"), model=hostqosNT(name="bad", commit=0))
    assert out["State"] == "accepted" and not failed


def lifetimeEnd(nt, literal):
    """Replace the nml:end literal with a raw value, as a direct delta can"""
    return "\n".join(f'{line.split(" ")[0]} {line.split(" ")[1]} "{literal}" .' if f"{NML}end>" in line else line for line in nt.split("\n"))


@pytest.mark.parametrize("end", ["253402300800", "99999999999999", "12345678901234567890", "-5"])
def test_out_of_range_lifetime_is_malformed(policy, end):
    assert "hostqos" not in parse(policy, lifetimeEnd(hostqosNT(), end))


def test_reversed_lifetime_is_malformed(policy):
    assert "hostqos" not in parse(policy, hostqosNT(window=(NOW + 100, NOW)))


def test_tag_with_a_newline_is_malformed(policy):
    nt = hostqosNT().replace('"local+u1"', '"local+u1\\u000A"').replace(":conn+local+u1:class", ":conn+local+u1\\u000A:class")
    assert "\\u000A" in nt and "hostqos" not in parse(policy, nt)


def test_iri_with_a_newline_is_malformed_and_not_logged_raw(policy, caplog):
    nt = hostqosNT().replace(f"{classUri()}:ipv6-prefix-list+x", f"{classUri()}:ipv6-prefix-list+x\\u000A")
    caplog.set_level(logging.WARNING, logger="t")
    assert "hostqos" not in parse(policy, nt) and not any("\n" in rec.getMessage() for rec in caplog.records)


def test_two_lifetimes_are_malformed(policy):
    cls = classUri()
    extra = f'<{cls}> <{NML}existsDuring> <{cls}:lifetime2> .\n<{cls}:lifetime2> <{NML}start> "{convertTSToDatetime(NOW + 50)}" .\n<{cls}:lifetime2> <{NML}end> "{convertTSToDatetime(NOW + 60)}" .\n'
    assert "hostqos" not in parse(policy, hostqosNT() + extra)


def test_kube_scan_does_not_take_a_badly_named_class(policy):
    policy.hosts["h1"] = hostinfo(kube=True)
    assert classUri(name="has.dot") not in parse(policy, hostqosNT(name="has.dot")).get("kube", {})


def test_agent_without_hostqos_support_or_with_noqos_is_rejected(pol, checker):
    summary = pol.hosts["h1"]["hostinfo"]["Summary"]
    for change, match in (({"hostqos": False}, "support"), ({"hostqos": True, "config": {"agent": {"noqos": True}}}, "noqos"), ({"config": {"agent": {"norules": True}}}, "norules")):
        pol.hosts["h1"]["hostinfo"]["Summary"] = {**summary, **change}
        with pytest.raises(OverlapException, match=match):
            checker.checkConflicts(pol, conf(entry()), {}, True)
    del pol.hosts["h1"]["hostinfo"]["Summary"]["hostqos"]
    with pytest.raises(OverlapException, match="support"):
        checker.checkConflicts(pol, conf(entry()), {}, True)
