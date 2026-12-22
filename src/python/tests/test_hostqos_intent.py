# pylint: disable=missing-function-docstring,missing-module-docstring,missing-class-docstring,protected-access,redefined-outer-name,too-few-public-methods,unused-argument,too-many-arguments,too-many-positional-arguments
import asyncio
import importlib
import json
import sys
import types
from datetime import UTC, datetime

import pytest
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from rdflib import RDF, Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD
from SiteFE.Intents import hostqos as hq
from SiteFE.Intents.delta import buildHostQoSDelta
from SiteFE.Intents.models import (
    HostQoSIntent,
    Intent,
    IntentError,
    intentSchema,
    parseIntent,
)
from SiteFE.Intents.network import (
    NO_END,
    SiteState,
    connWindow,
    usedBandwidth,
    usedVlans,
    withoutConnection,
)
from SiteRMLibs.MainUtilities import HOSTQOS_MAX_CLASSES

MRS = Namespace("http://schemas.ogf.org/mrs/2013/12/topology#")
NML = Namespace("http://schemas.ogf.org/nml/2013/03/base#")
NOW = 1_800_000_000
NIC_URI = "urn:ogf:network:example.org:2024:h1:eth0"
CLASS_A = {"name": "atlas", "prefix": "fd00:a71a:1::/64", "commit": 32000, "max": 100000}
CLASS_B = {"name": "cms", "prefix": "10.1.0.0/16", "commit": 10000, "max": 50000}


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def body(**over):
    out = {"kind": "hostqos", "alias": "atlas-cms", "host": "h1", "nic": "eth0", "classes": [dict(CLASS_A), dict(CLASS_B)]}
    out.update(over)
    return out


def makeState(active=None, noqos=False, cap=100000, hosts=None):
    intf = {"bwParams": {"maximumCapacity": cap}} if cap else {}
    host = {"hostinfo": {"NetInfo": {"interfaces": {"eth0": intf}}, "Summary": {"hostqos": True, "config": {"agent": {"noqos": noqos}}}}}
    main = {"site": {"domain": "example.org", "year": "2024", "switch": [], "default_params": {"starttime": {"seconds": 10}, "endtime": {"months": 3}}}}
    return SiteState("site", main, {}, hosts or {"h1": host}, {}, active or {}, NOW)


def entry(start, end, commit, host="h1", nic="eth0", prefix=None, typ="guaranteedCapped"):
    out = {"_params": {"existsDuring": {"start": start, "end": end}}, host: {nic: {"hasService": {"type": typ, "unit": "mbps", "reservableCapacity": commit}}}}
    if prefix:
        out[host][nic]["hasNetworkAddress"] = {"ipv4-prefix-list": {"value": prefix}}
    return out


def hqEntry(start, end, commit, host="h1", nic="eth0", **kw):
    """hostqos entry in the shape PolicyService emits: the lifetime sits on host/nic"""
    out = entry(start, end, commit, host, nic, **kw)
    out[host][nic]["_params"] = out.pop("_params")
    return out


@pytest.fixture(autouse=True)
def fixedClock(monkeypatch):
    monkeypatch.setattr(hq, "getUTCnow", lambda **kw: NOW + kw.get("seconds", 0) + kw.get("months", 0) * 30 * 86400)


def err(exc):
    return exc.value.errors()[0]["loc"], exc.value.errors()[0]["msg"]


# ---------------------------------------------------------------- model validation
def test_valid_body_converts_units():
    intent = parseIntent(body(unit="gbps", classes=[{"name": "a", "prefix": "10.0.0.0/8", "commit": 2, "max": 5}]))
    assert isinstance(intent, HostQoSIntent)
    out = intent.toResolverDict(NOW)
    assert out["classes"] == [{"name": "a", "prefix": "10.0.0.0/8", "commit": 2000, "max": 5000}]
    assert out["schedule"] == {"start": None, "end": None}


def test_ipv6_prefix_is_normalized():
    assert parseIntent(body(classes=[{**CLASS_A, "prefix": "FD00:A71A:1:0::/64"}])).classes[0].prefix == "fd00:a71a:1::/64"


@pytest.mark.parametrize(
    "mutate",
    [
        {"name": "bad name"},
        {"name": ""},
        {"name": "x" * 33},
        {"name": "a.b"},
        {"prefix": "10.0.0.1/8"},
        {"prefix": "10.0.0.0"},
        {"prefix": "nonsense"},
        {"prefix": "0.0.0.0/0"},
        {"prefix": "fd00::/65"},
        {"prefix": "::/0"},
        {"prefix": "fe80::%$(id)/64"},
        {"prefix": "fe80::%a\nclass evil commit 1mbit max 1mbit/64"},
        {"prefix": "10.0.0.0/7"},
        {"commit": 0},
        {"commit": -5},
        {"commit": 1.5},
        {"commit": "100"},
        {"commit": True},
        {"max": 100},
        {"max": 0},
        {"extra": 1},
    ],
)
def test_invalid_class_rejected(mutate):
    with pytest.raises(ValidationError):
        parseIntent(body(classes=[{**CLASS_B, **mutate}]))


def test_duplicate_names_and_overlapping_prefixes_rejected():
    with pytest.raises(ValidationError) as exc:
        parseIntent(body(classes=[CLASS_A, {**CLASS_B, "name": "atlas"}]))
    assert err(exc) == (("classes",), "Value error, class names must be unique")
    with pytest.raises(ValidationError) as exc:
        parseIntent(body(classes=[CLASS_B, {**CLASS_A, "prefix": "10.1.2.0/24"}]))
    assert "overlap" in err(exc)[1]
    parseIntent(body(classes=[CLASS_B, {**CLASS_A, "prefix": "10.2.0.0/16"}]))  # disjoint is fine


def test_class_count_limits():
    with pytest.raises(ValidationError):
        parseIntent(body(classes=[]))
    many = [{"name": f"c{i}", "prefix": f"10.{i}.0.0/16", "commit": 1, "max": 1} for i in range(17)]
    with pytest.raises(ValidationError):
        parseIntent(body(classes=many))
    parseIntent(body(classes=many[:16]))


@pytest.mark.parametrize(
    "over",
    [{"unit": "kbps"}, {"host": ""}, {"nic": "bad nic"}, {"schedule": {"start": "2030-01-02T00:00:00Z", "end": "2030-01-01T00:00:00Z"}}, {"schedule": {"start": "2030-01-01T00:00:00"}}],
)
def test_invalid_top_level_rejected(over):
    with pytest.raises(ValidationError):
        parseIntent(body(**over))


def test_schema_path_unchanged_and_hostqos_on_request():
    path = intentSchema()
    assert path["properties"]["connections"] and "required" in path and "anyOf" not in path
    assert intentSchema("hostqos")["properties"]["kind"]["const"] == "hostqos"


def test_unknown_kind_and_path_default():
    with pytest.raises(IntentError) as exc:
        parseIntent({"kind": "nope"})
    assert exc.value.status == 422 and exc.value.errors[0]["pointer"] == "/kind"
    path = {"connections": [{"name": "c1", "terminals": [{"node": "a", "port": "p1"}, {"node": "b", "port": "p2"}]}]}
    assert isinstance(parseIntent(path), Intent)
    assert isinstance(parseIntent({**path, "kind": "path"}), Intent)
    with pytest.raises(ValidationError):  # extra=forbid still holds for path bodies
        parseIntent({**path, "bogus": 1})
    with pytest.raises(ValidationError):  # hostqos members are not allowed in a path body
        parseIntent({**path, "host": "h1"})


# ---------------------------------------------------------------- resolver
def resolve(state, **over):
    return hq.resolveHostQoS(state, parseIntent(body(**over)).toResolverDict(NOW))


def test_resolve_default_window_and_document():
    doc = resolve(makeState())
    assert doc["_internal"] == {"start": NOW + 10, "end": NOW + 90 * 86400, "uri": NIC_URI}
    assert doc["bandwidth"] == {"capacity": 100000, "reserved": 0, "committed": 42000, "available": 58000}
    assert [c["name"] for c in doc["classes"]] == ["atlas", "cms"] and doc["unit"] == "mbps"


def test_resolve_explicit_window():
    doc = resolve(makeState(), schedule={"start": iso(NOW + 3600), "end": iso(NOW + 90000)})
    assert doc["_internal"]["start"] == NOW + 3600 and doc["schedule"]["end"] == iso(NOW + 90000)


def test_resolve_past_end_rejected():
    with pytest.raises(IntentError) as exc:
        resolve(makeState(), schedule={"start": "2020-01-01T00:00:00Z", "end": "2020-01-02T00:00:00Z"})
    assert exc.value.slug == "invalid-schedule"


@pytest.mark.parametrize(
    "state,over,slug",
    [
        (makeState(), {"host": "nohost"}, "unknown-host"),
        (makeState(), {"nic": "eth9"}, "unknown-nic"),
        (makeState(noqos=True), {}, "qos-not-enforced"),
        (makeState(cap=0), {}, "unknown-capacity"),
        (makeState(cap=60000), {}, "invalid-capacity"),
        (makeState(cap=40000), {"classes": [dict(CLASS_B, max=40000), dict(CLASS_A, max=40000, commit=32000)]}, "insufficient-bandwidth"),
    ],
)
def test_resolve_rejections(state, over, slug):
    with pytest.raises(IntentError) as exc:
        resolve(state, **over)
    assert exc.value.status in (409, 422) and exc.value.slug == slug


def test_resolve_bandwidth_is_window_aware():
    day = 86400
    late = {"start": iso(NOW + 100 * day), "end": iso(NOW + 101 * day)}
    state = makeState({"vsw": {"s1": entry(NOW + 5 * day, NOW + 10 * day, 70000)}, "hostqos": {"u:class+x": hqEntry(NOW + 5 * day, NOW + 10 * day, 20000, prefix="192.168.0.0/16")}})
    assert resolve(state, schedule=late)["bandwidth"]["reserved"] == 0  # after the reservations ended
    assert resolve(state, schedule={"start": iso(NOW + 1000), "end": iso(NOW + 2000)})["bandwidth"]["reserved"] == 0  # before they start
    inside = {"start": iso(NOW + 6 * day), "end": iso(NOW + 7 * day)}
    assert resolve(state, schedule=inside, classes=[dict(CLASS_B, commit=5000)])["bandwidth"]["reserved"] == 90000
    with pytest.raises(IntentError) as exc:  # 90000 reserved + 42000 > 100000 inside their window
        resolve(state, schedule=inside)
    assert exc.value.slug == "insufficient-bandwidth" and exc.value.extra["max_capacity"] == 10000
    with pytest.raises(IntentError):  # the 3 month default window overlaps them as well
        resolve(state)


def test_hostqos_window_is_read_from_host_nic():
    day = 86400
    state = makeState({"hostqos": {"u:class+x": hqEntry(NOW - 100, NOW - 10, 60000), "u:class+y": hqEntry(NOW + 50 * day, NOW + 60 * day, 60000)}})
    assert usedBandwidth(state, "h1", "eth0", NOW + 10, NOW + 3600) == 0
    assert usedBandwidth(state, "h1", "eth0", NOW + 51 * day, NOW + 52 * day) == 60000
    assert resolve(state, schedule={"start": iso(NOW + 100 * day), "end": iso(NOW + 101 * day)})["bandwidth"]["reserved"] == 0


def test_reserve_is_not_taken_out_twice():
    # maximumCapacity is already published less reservedCapacity (NetInfo), so a class sees what a circuit sees
    intf = {"bwParams": {"maximumCapacity": 99000, "reservedCapacity": 1000}}
    state = makeState(hosts={"h1": {"hostinfo": {"NetInfo": {"interfaces": {"eth0": intf}}, "Summary": {"hostqos": True, "config": {"agent": {}}}}}})
    assert resolve(state, classes=[dict(CLASS_B, commit=99000, max=99000)])["bandwidth"]["available"] == 0
    with pytest.raises(IntentError) as exc:
        resolve(state, classes=[dict(CLASS_B, commit=50000, max=50000), dict(CLASS_A, commit=49001, max=50000)])
    assert exc.value.slug == "insufficient-bandwidth" and exc.value.extra["max_capacity"] == 99000
    avail = {"vsw": {"s1": entry(NOW, NOW + 10**8, 84000)}}
    state = SiteState("site", state.main, {}, state.hosts, {}, avail, NOW)
    assert resolve(state, classes=[dict(CLASS_B, commit=15000, max=15000)])["bandwidth"]["available"] == 0  # the same 15000 a circuit sees


def test_default_end_counts_from_given_start():
    start = NOW + 100 * 86400
    doc = resolve(makeState(), schedule={"start": iso(start)})
    assert doc["_internal"]["start"] == start and doc["_internal"]["end"] == start + 90 * 86400


def test_hostqos_entries_count_in_used_bandwidth():
    state = makeState({"hostqos": {"u:class+x": hqEntry(NOW, NOW + 1000, 25000), "u:class+y": hqEntry(NOW, NOW + 1000, 5000, nic="eth1")}})
    assert usedBandwidth(state, "h1", "eth0", NOW, NOW + 10) == 25000


def test_prefix_overlap_with_existing_class():
    state = makeState({"hostqos": {"u:class+x": hqEntry(NOW, NOW + 10**8, 1000, prefix="10.1.2.0/24")}})
    with pytest.raises(IntentError) as exc:
        resolve(state)
    assert exc.value.slug == "prefix-overlap" and exc.value.status == 409
    assert resolve(makeState({"hostqos": {"u:class+x": hqEntry(NOW, NOW + 10**8, 1000, prefix="10.1.2.0/24", nic="eth1")}}))  # other NIC
    assert resolve(makeState({"hostqos": {"u:class+x": hqEntry(NOW - 100, NOW - 10, 1000, prefix="10.1.2.0/24")}}))  # ended before the window
    assert withoutConnection(state, "x").active["hostqos"]  # kept: token does not match


def test_without_connection_drops_own_hostqos():
    active = {"hostqos": {f"{NIC_URI}:conn+local+abc:class+atlas": hqEntry(NOW, NOW + 10, 1), f"{NIC_URI}:conn+local+other:class+atlas": hqEntry(NOW, NOW + 10, 1)}}
    assert list(withoutConnection(makeState(active), "abc").active["hostqos"]) == [f"{NIC_URI}:conn+local+other:class+atlas"]


def test_pinned_roundtrip():
    doc = resolve(makeState())
    again = hq.resolveHostQoS(makeState(), hq.pinnedHostQoS(doc, NOW + 20, NOW + 5000))
    assert again["classes"] == doc["classes"] and again["_internal"]["end"] == NOW + 5000


# ---------------------------------------------------------------- delta
def test_delta_triples_match_contract():
    doc = resolve(makeState())
    ntriples, uris = buildHostQoSDelta(doc, "U1")
    graph = Graph().parse(data=ntriples, format="nt")
    tag = Literal("local+U1")
    nic = URIRef(NIC_URI)
    assert uris == [f"{NIC_URI}:conn+local+U1:class+atlas", f"{NIC_URI}:conn+local+U1:class+cms"]
    for uri, item in zip(uris, doc["classes"]):
        cls, svc, life = URIRef(uri), URIRef(f"{uri}:service+bw"), URIRef(f"{uri}:lifetime")
        assert (nic, NML.hasBidirectionalPort, cls) in graph
        assert (cls, RDF.type, NML.BidirectionalPort) in graph and (cls, MRS.tag, tag) in graph
        assert (cls, NML.existsDuring, life) in graph and (life, RDF.type, NML.Lifetime) in graph
        assert len(list(graph.objects(life, NML.start))) == 1 and len(list(graph.objects(life, NML.end))) == 1
        assert str(next(graph.objects(life, NML.start))).startswith("20")
        assert (cls, NML.hasService, svc) in graph and (svc, RDF.type, MRS.BandwidthService) in graph
        for key, val in (("type", "guaranteedCapped"), ("unit", "mbps"), ("priority", "0"), ("granularity", "100")):
            assert (svc, MRS[key], Literal(val)) in graph
        for key, val in (("reservableCapacity", item["commit"]), ("maximumCapacity", item["max"]), ("availableCapacity", item["commit"])):
            assert (svc, MRS[key], Literal(val, datatype=XSD.long)) in graph
        kind = "ipv6-prefix-list" if ":" in item["prefix"] else "ipv4-prefix-list"
        addrs = list(graph.objects(cls, MRS.hasNetworkAddress))
        assert len(addrs) == 1 and str(addrs[0]).startswith(f"{uri}:{kind}+")
        assert (addrs[0], RDF.type, MRS.NetworkAddress) in graph and (addrs[0], MRS.type, Literal(kind)) in graph and (addrs[0], MRS.value, Literal(item["prefix"])) in graph
    assert len(graph) == 2 * 20


# ---------------------------------------------------------------- REST dispatch
class FakeDB:
    """In-memory stand-in for the database."""

    def __init__(self):
        self.tables = {"intents": [], "instancestartend": []}

    def insert(self, table, rows):
        for row in rows:
            self.tables[table].append({"id": len(self.tables[table]) + 1, "respstatus": None, "response": None, "reductionid": None, "deltaid": None, **row})

    def get(self, table, search=None, limit=None, orderby=None, offset=0):
        rows = [row for row in self.tables[table] if all(row.get(k) == v for k, v in (search or []))]
        return rows[:limit] if limit else rows

    def update(self, table, rows):
        for upd in rows:
            for row in self.tables[table]:
                if row["uid"] == upd["uid"]:
                    row.update(upd)

    def delete(self, table, search):
        self.tables[table] = [row for row in self.tables[table] if not all(row.get(k) == v for k, v in search)]


class FakeRequest:
    """Minimal request with a JSON body."""

    def __init__(self, data=None, contentType="application/json"):
        self._raw = json.dumps(data).encode() if data is not None else b""
        self.headers = {"content-type": contentType, "content-length": str(len(self._raw))}

    async def body(self):
        return self._raw


def stub(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    return mod


@pytest.fixture
def rest(monkeypatch):
    """Import SiteFE.REST.Intent against fake dependency modules (the real ones need a configured host)."""
    import SiteRMLibs.MainUtilities as mu  # pylint: disable=import-outside-toplevel

    monkeypatch.setattr(mu, "getstartupconfig", lambda: {})
    sent = []

    async def submit(request, deps, sitename, item):
        sent.append(item)
        return {"State": "accepted"}

    class Api:
        """Api stub: only genResponse is used."""

        @staticmethod
        def genResponse(request, data, headers=None, status_code=200):
            return JSONResponse(content=data, status_code=status_code, headers=headers)

    fakes = {
        "SiteFE.REST.dependencies": stub(
            "SiteFE.REST.dependencies",
            DEFAULT_RESPONSES={},
            APIResponse=Api,
            StrictBool=bool,
            apiReadDeps=lambda: None,
            checkPermissions=lambda *a, **k: None,
            checkReadyState=lambda deps: True,
            checkSite=lambda *a, **k: None,
            depGetModel=lambda *a, **k: [{"uid": "model1"}],
            forbidExtraQueryParams=lambda *a: lambda: None,
        ),
        "SiteFE.REST.Delta": stub(
            "SiteFE.REST.Delta",
            DeltaItem=types.SimpleNamespace,
            _extract_sense_headers=lambda r: {},
            _getdeltas=lambda dbI, deltaID=None: {"state": "activated", "id": deltaID},
            _parseIdempotencyKey=lambda key: key,
            _record_delta_action=lambda *a, **k: None,
            _submitToPolicyService=submit,
        ),
        "SiteFE.REST.Topo": stub("SiteFE.REST.Topo", ARCHIFY_HEADERS={}, loadActiveDeltas=lambda deps: {}, loadTopology=lambda deps, site: {}),
    }
    for name, mod in fakes.items():
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "SiteFE.REST.Intent", raising=False)
    mod = importlib.import_module("SiteFE.REST.Intent")
    state = makeState()
    monkeypatch.setattr(mod, "loadSiteState", lambda deps, sitename: state)
    mod.sent, mod.state = sent, state
    deps = {"dbI": FakeDB(), "user": {"user_info": {"sub": "tester"}}, "stateMachine": types.SimpleNamespace(stateChangerDelta=lambda *a, **k: None, modelstatechanger=lambda *a, **k: None)}
    yield mod, deps
    monkeypatch.delitem(sys.modules, "SiteFE.REST.Intent", raising=False)


def call(coro):
    resp = asyncio.run(coro)
    return resp.status_code, json.loads(resp.body), resp


def submit(mod, deps, data, dry=False):
    return call(mod.submitIntent(FakeRequest(data), "site", dry, None, deps))


def test_dry_run_hostqos(rest):
    mod, deps = rest
    status, out, _ = submit(mod, deps, body(), dry=True)
    assert status == 200 and out["kind"] == "hostqos" and "_internal" not in out and not mod.sent and not deps["dbI"].tables["intents"]


def test_submit_get_delete_hostqos(rest):
    mod, deps = rest
    status, rec, _ = submit(mod, deps, body())
    assert status == 202 and rec["state"] in ("committed", "scheduled", "activating", "activated")
    assert rec["intent"]["kind"] == "hostqos" and rec["intent"]["host"] == "h1" and rec["intent"]["nic"] == "eth0" and len(rec["intent"]["classes"]) == 2
    uid = rec["id"]
    assert rec["connection_ids"] == [f"{NIC_URI}:conn+local+{uid}:class+atlas", f"{NIC_URI}:conn+local+{uid}:class+cms"]
    row = deps["dbI"].tables["intents"][0]
    assert (row["starttime"], row["endtime"]) == (NOW + 10, NOW + 90 * 86400)
    add = mod.sent[0]
    assert add.addition and Graph().parse(data=add.addition, format="nt")
    lifetimes = {str(o) for o in Graph().parse(data=add.addition, format="nt").objects(None, NML.start)}
    assert len(lifetimes) == 1
    status, got, _ = call(mod.getIntent(FakeRequest(), "site", uid, deps))
    assert status == 200 and got["intent"]["classes"][0]["name"] == "atlas" and "_internal" not in got["resolved"]
    status, deleted, _ = call(mod.deleteIntent(FakeRequest(), "site", uid, deps))
    assert status == 202 and deleted["state"] == "deleting"
    red = mod.sent[1]
    assert red.reduction and Graph().parse(data=red.reduction, format="nt").isomorphic(Graph().parse(data=add.addition, format="nt"))
    assert mod.sent[1].id != mod.sent[0].id


def test_submit_rejection_is_problem_and_failed_row(rest):
    mod, deps = rest
    status, out, _ = submit(mod, deps, body(host="nohost"))
    assert status == 422 and out["type"].endswith("unknown-host") and not mod.sent
    assert deps["dbI"].tables["intents"][0]["state"] == "failed"
    status, out, _ = submit(mod, deps, body(classes=[]), dry=True)
    assert status == 422 and out["errors"][0]["pointer"] == "/classes"
    status, out, _ = submit(mod, deps, {"kind": "bogus"})
    assert status == 422 and out["errors"][0]["pointer"] == "/kind"


def test_path_intents_unaffected(rest, monkeypatch):
    mod, deps = rest
    seen = []
    doc = {"alias": None, "schedule": {}, "connections": [{"_internal": {"start": NOW, "end": NOW + 100}}]}
    monkeypatch.setattr(mod, "resolveIntent", lambda state, intent: seen.append(intent) or doc)
    monkeypatch.setattr(mod, "buildDelta", lambda state, resolved, uid: ("<a> <b> <c> .\n", ["subnet1"]))
    path = {"connections": [{"name": "c1", "terminals": [{"node": "a", "port": "p1"}, {"node": "b", "port": "p2"}]}]}
    assert submit(mod, deps, path, dry=True)[0] == 200
    assert submit(mod, deps, {**path, "kind": "path"}, dry=True)[0] == 200
    assert len(seen) == 2 and "kind" not in seen[0]
    status, rec, _ = submit(mod, deps, path)
    assert status == 202 and rec["connection_ids"] == ["subnet1"] and (rec["intent"] == path)
    assert (deps["dbI"].tables["intents"][0]["starttime"], deps["dbI"].tables["intents"][0]["endtime"]) == (NOW, NOW + 100)
    assert submit(mod, deps, {**path, "bogus": 1}, dry=True)[0] == 422


def test_patch_hostqos_extends_window(rest):
    mod, deps = rest
    uid = submit(mod, deps, body())[1]["id"]
    row = deps["dbI"].tables["intents"][0]
    newEnd = "2031-01-01T00:00:00Z"

    async def run():
        req = FakeRequest({"schedule": {"end": newEnd}}, "application/merge-patch+json")
        return await mod.patchIntent(req, "site", uid, mod._etag(row), deps)

    status, out, _ = call(run())
    assert status == 200 and out["schedule"]["end"] == newEnd and out["resolved"]["schedule"]["end"] == newEnd
    assert {r["instanceid"] for r in deps["dbI"].tables["instancestartend"]} == set(out["connection_ids"])


def test_derive_state_checks_hostqos_active_key(rest):
    mod, deps = rest
    uid = submit(mod, deps, body())[1]["id"]
    row = deps["dbI"].tables["intents"][0]
    row["starttime"] = NOW - 10
    ids = json.loads(row["connids"])
    assert mod.deriveState(deps["dbI"], row, NOW, {"hostqos": {ids[0]: {}}})["state"] == "activated"
    assert mod.deriveState(deps["dbI"], row, NOW, {"hostqos": {"other": {}}})["state"] == "failed"
    # No hostqos key at all means no class runs: the intent failed. No activeDeltas row (empty) leaves it alone.
    assert mod.deriveState(deps["dbI"], row, NOW, {"vsw": {"other": {}}})["state"] == "failed" and uid
    assert mod.deriveState(deps["dbI"], row, NOW, {})["state"] == "activated"


def test_connwindow_of_other_kinds_is_unchanged():
    # kube and singleport entries hold their window only on the ports: they stay always active
    kube = {"h1": {"eth0": {"_params": {"existsDuring": {"start": NOW + 10, "end": NOW + 90 * 86400}}, "hasLabel": {"value": 100}}}}
    state = makeState({"kube": {"k1": kube}})
    far = (NOW + 120 * 86400, NOW + 121 * 86400)
    assert connWindow(kube) == (0, NO_END) and 100 in usedVlans(state, "h1", *far)


def test_agent_must_report_hostqos_and_enforce_qos():
    for summary, slug in (({"config": {"agent": {}}}, "hostqos-not-supported"), ({"hostqos": True, "config": {"agent": {"norules": True}}}, "qos-not-enforced")):
        state = makeState(hosts={"h1": {"hostinfo": {"NetInfo": {"interfaces": {"eth0": {"bwParams": {"maximumCapacity": 100000}}}}, "Summary": summary}}})
        with pytest.raises(IntentError) as exc:
            resolve(state)
        assert exc.value.status == 422 and exc.value.slug == slug


def test_class_count_is_checked_at_admission():
    many = {f"u{i}:class+c": hqEntry(NOW - 10, NOW + 10**6, 1, prefix=f"10.{i}.0.0/16") for i in range(HOSTQOS_MAX_CLASSES)}
    with pytest.raises(IntentError) as exc:
        resolve(makeState({"hostqos": many}), classes=[dict(CLASS_B, prefix="11.0.0.0/16")])
    assert exc.value.status == 409 and exc.value.slug == "too-many-classes"
    resolve(makeState({"hostqos": dict(list(many.items())[:-2])}), classes=[dict(CLASS_B, prefix="11.0.0.0/16")])
