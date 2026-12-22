# pylint: disable=missing-function-docstring,missing-module-docstring,too-many-instance-attributes,arguments-differ,protected-access,too-many-arguments,too-many-positional-arguments,line-too-long
"""Agent side of host QoS (hostqos delta): classes, merge into FireQOS blocks, install with rollback, Ruler wiring."""

import logging
import os

import pytest
from SiteRMAgent.Ruler.Components import QOS as qosmod
from SiteRMAgent.Ruler.Components.QOS import QOS
from SiteRMAgent.Ruler.OverlapLib import OverlapLib
from SiteRMAgent.Ruler.Ruler import Ruler
from SiteRMLibs.BWService import BWService
from SiteRMLibs.CustomExceptions import FailedInterfaceCommand, ServiceWarning
from SiteRMLibs.MainUtilities import getUTCnow, writeFileAtomic
from SiteRMLibs.timing import Timing

NIC = "eth0"
PREFIX6 = "fd00:a71a:1::/64"
NOW = getUTCnow()


class Cfg:
    """Minimal stand in for the SiteRM config object."""

    def __init__(self, policy="hostlevel", shaping="bidirectional", **agent):
        self.data = {("qos", "policy"): policy, ("qos", "shaping"): shaping, ("qos", "qos_params"): "balanced", ("qos", "class_max"): False}
        self.data.update({("agent", "norules"): False, ("agent", "noqos"): False, ("agent", "interfaces"): [NIC]})
        self.data.update({("agent", key): val for key, val in agent.items()})

    def get(self, key, sub, default=None):
        if key == NIC:
            return {"bwParams": {"maximumCapacity": 100000, "reservedCapacity": 1000}}
        return self.data.get((key, sub), default)

    def getboolean(self, key, sub):
        return bool(self.data.get((key, sub)))

    @staticmethod
    def has_option(_key, _sub):
        return False


class Harness(QOS, BWService, OverlapLib, Timing):
    """QOS with every outside effect (FE, fireqos, files in /etc) replaced by recorders."""

    def __init__(self, tmp, hostqos=None, activeNow=None, startFails=lambda content: False, **cfg):
        self.config = Cfg(**cfg)
        self.logger = logging.getLogger("t")
        self.workDir = str(tmp)
        self.sitename, self.hostname = "T2", "h1"
        QOS.__init__(self)
        self.activeDeltas = {}
        self.activeFromFE = {"output": {"hostqos": hostqos or {}}}
        self.activeNow = activeNow or {}
        self.startFails, self.starts, self.active = startFails, [], True

    def getQoSTotals(self):
        self.qosTotals = [{"10.0.0.0/8": 67000}]

    def fireqosActive(self):  # pylint: disable=invalid-overridden-method
        return [NIC] if self.active else []

    def restartQos(self):
        with open(qosmod.FIREQOS_CONF, encoding="utf-8") as fd:
            content = fd.read()
        self.starts.append(content)
        if self.startFails(content):
            raise FailedInterfaceCommand("Command: fireqos start, Err: bad line 3, ReturnCode: 1")


@pytest.fixture(autouse=True)
def patched(monkeypatch, tmp_path):
    monkeypatch.setattr(qosmod, "FIREQOS_CONF", str(tmp_path / "fireqos.conf"))
    monkeypatch.setattr(qosmod, "getInterfaceSpeed", lambda intf: 100000)


def hq(name, commit=32000, mx=100000, prefix=PREFIX6, start=NOW - 100, end=NOW + 3600, nic=NIC, uri=None, **extra):
    """One entry of output["hostqos"] as parseModel returns it. Returns (classURI, value)."""
    uri = uri or f"urn:ogf:network:t2:h1:{nic}:conn+local+u1:class+{name}"
    kind = "ipv6-prefix-list" if ":" in str(prefix) else "ipv4-prefix-list"
    nicVals = {
        "uri": uri,
        "_params": {"tag": "local+u1", "existsDuring": {"start": start, "end": end, "uri": f"{uri}:lifetime"}},
        "hasService": {
            "uri": f"{uri}:service+bw",
            "type": "guaranteedCapped",
            "unit": "mbps",
            "priority": "0",
            "granularity": "100",
            "reservableCapacity": commit,
            "maximumCapacity": mx,
            "availableCapacity": commit,
        },
        "hasNetworkAddress": {kind: {"uri": f"{uri}:{kind}", "type": kind, "value": prefix}},
    }
    nicVals.update(extra)
    return uri, {"h1": {nic: nicVals}}


def delta(*entries):
    return dict(entries)


def block(qosType, rate, classes, reserved=1000):
    """Expected FireQOS block text: classes is a list of (name, commit, max, matchline) strings."""
    out = f"\n# SENSE Host QoS Request\ninterface46 {NIC} {NIC}-{qosType} {qosType} rate {rate}mbit balanced minrate 1mbit\n"
    for name, commit, mx, match in classes:
        out += f"  class {name} commit {commit}mbit max {mx}mbit\n    {match}\n"
    return out + f"  # Default - all remaining traffic gets mapped to default class\n  class default commit {reserved}mbit max {rate}mbit\n    match all\n"


def run(harness):
    """getAllQOSed output text."""
    name = harness.getAllQOSed()
    with open(name, encoding="utf-8") as fd:
        text = fd.read()
    os.unlink(name)
    return text


def l3item(master=NIC, gbps=10):
    return {"uri-l3": {"master_intf": master, "rules": {"reservableCapacity": gbps, "unit": "gbps"}, "src_ipv4": "10.0.0.0/24", "src_ipv6": "", "dst_ipv4": ["10.1.0.0/24"], "dst_ipv6": []}}


def test_blocks_output_and_input(tmp_path):
    h = Harness(tmp_path, delta(hq("atlas"), hq("cms", 10000, 50000, "10.2.0.0/16")))
    text = run(h)
    # intf_max 99000 - 42000 commits = 57000; block rate = 57000 + 42000 + 1000 reserve
    classes = [("atlas", 32000, 100000, "match6 {} " + PREFIX6), ("cms", 10000, 50000, "match4 {} 10.2.0.0/16")]
    for qosType, mtype in (("input", "dst"), ("output", "src")):
        assert block(qosType, 100000, [(n, c, m, ml.format(mtype)) for n, c, m, ml in classes]) in text
    assert text.count("interface46") == 2


def test_shaping_direction_only_one_block(tmp_path):
    text = run(Harness(tmp_path, delta(hq("atlas")), shaping="egress"))
    assert "eth0-output output" in text and "input" not in text


def test_no_hostqos_is_legacy_output(tmp_path):
    text = run(Harness(tmp_path, activeNow={NIC: l3item()}))
    assert text.count("interface46") == 2 and "Host QoS" not in text
    assert "  class priority0 commit 10000mbit max 11000mbit\n    match dst 10.1.0.0/24\n" in text
    assert text.count("class default commit 1000mbit max 11000mbit") == 2


def test_merge_with_l3_item_hostlevel(tmp_path):
    text = run(Harness(tmp_path, delta(hq("atlas")), activeNow={NIC: l3item()}))
    assert text.count("interface46") == 2
    out = text[text.index("interface46 eth0 eth0-output") :]
    assert out.index("class priority0 commit 10000mbit max 100000mbit") < out.index("class atlas commit 32000mbit max 100000mbit")
    assert "interface46 eth0 eth0-output output rate 100000mbit balanced" in text
    # L3 keeps remote prefix semantics (output matches dst), host class matches the local prefix (output src)
    assert "match dst 10.1.0.0/24" in out and f"match6 src {PREFIX6}" in out
    assert out.count("class default") == 1


def test_privatens_merges_by_master_nic_hostlevel_does_not(tmp_path):
    items = {"eth0.100": l3item()}
    priv = run(Harness(tmp_path, delta(hq("atlas")), activeNow=items, policy="privatens"))
    assert priv.count("interface46") == 2 and priv.count("class atlas") == 2 and priv.count("class priority0") == 2
    host = run(Harness(tmp_path, delta(hq("atlas")), activeNow=items, policy="hostlevel"))
    assert host.count("interface46 eth0 ") == 2 and host.count("interface46 eth0.100 ") == 2


def test_policy_not_set_still_applies_host_classes(tmp_path):
    text = run(Harness(tmp_path, delta(hq("atlas")), activeNow={NIC: l3item()}, policy="default-not-set"))
    assert text.count("interface46") == 2 and "priority0" not in text and "class atlas" in text


def test_schedule_future_and_ended_skipped(tmp_path):
    h = Harness(tmp_path, delta(hq("now"), hq("future", prefix="10.3.0.0/16", start=NOW + 600, end=NOW + 900), hq("old", prefix="10.4.0.0/16", start=NOW - 900, end=NOW - 600)))
    text = run(h)
    assert "class now" in text and "future" not in text and "old" not in text
    assert [item["name"] for item in h.hostQoS[NIC]] == ["now"]


def test_other_host_ignored(tmp_path):
    uri, vals = hq("atlas")
    vals["other"] = vals.pop("h1")
    assert run(Harness(tmp_path, {uri: vals})) == ""


def test_overcommit_skips_only_host_classes(tmp_path, caplog):
    h = Harness(tmp_path, delta(hq("a", 60000, 100000), hq("b", 50000, 100000, "10.2.0.0/16")), activeNow={NIC: l3item()})
    with caplog.at_level(logging.ERROR):
        text = run(h)
    assert "Host QoS classes of eth0 skipped" in caplog.text
    assert "class a " not in text and "class b " not in text and "Host QoS" not in text
    assert text.count("interface46 eth0 ") == 2 and "priority0" in text
    assert h.params[NIC]["intf_max"] == 99000


def test_skipped_classes_raise_warning(tmp_path):
    h = Harness(tmp_path, delta(hq("a", 60000, 100000), hq("b", 50000, 100000, "10.2.0.0/16")))
    run(h)
    assert "Host QoS classes of eth0 skipped" in h.qosWarning and "commit 110000" in h.qosWarning and "None" not in h.qosWarning
    unknown = Harness(tmp_path, delta(hq("a", nic="eth9")))
    run(unknown)
    assert "available unknown" in unknown.qosWarning


def test_too_many_classes_on_a_nic_skipped(tmp_path):
    many = [hq(f"c{i}", 1, 2, f"10.{i}.0.0/16") for i in range(65)]
    h = Harness(tmp_path, delta(*many))
    assert "class c0" not in run(h) and "65 classes" in h.qosWarning
    assert "class c0" in run(Harness(tmp_path, delta(*many[:64])))


def test_write_host_class_refuses_unsafe_prefix(tmp_path):
    h = Harness(tmp_path)
    out = tmp_path / "out"
    with open(out, "w", encoding="utf-8") as fd:
        h._writeHostClass(fd, {"name": "evil", "commit": 1, "max": 1, "prefix": "fe80::%a$(id)/64", "fixed": True}, "output", 1000, set())
        h._writeHostClass(fd, {"name": "ok", "commit": 1, "max": 1, "prefix": "10.0.0.0/8", "fixed": True}, "output", 1000, set())
    assert out.read_text() == "  class ok commit 1mbit max 1mbit\n    match4 src 10.0.0.0/8\n"


def test_floored_l3_item_does_not_push_commits_above_block_rate(tmp_path):
    text = run(Harness(tmp_path, delta(hq("big", 98900, 99000, "10.2.0.0/16")), activeNow={NIC: l3item()}))
    out = text[text.index("interface46 eth0 eth0-output") :]
    rate = int(out.split("rate ")[1].split("mbit")[0])
    commits = [int(line.split("commit ")[1].split("mbit")[0]) for line in out.splitlines() if line.startswith("  class ")]
    assert sum(commits) <= rate


def test_class_names_unique_per_block(tmp_path):
    entries = [
        hq("atlas", 1000, 2000, "10.1.0.0/16", uri="u1:class+atlas"),
        hq("atlas", 1000, 2000, "10.2.0.0/16", uri="u2:class+atlas"),
        hq("default", 1000, 2000, "10.3.0.0/16", uri="u3:class+default"),
        hq("priority0", 1000, 2000, "10.4.0.0/16", uri="u4:class+priority0"),
    ]
    text = run(Harness(tmp_path, delta(*entries), activeNow={NIC: l3item()}))
    out = text[text.index("interface46 eth0 eth0-output") :]
    names = [line.split()[1] for line in out.splitlines() if line.startswith("  class ")]
    assert len(names) == len(set(names)) == 6
    assert {"priority0", "atlas", "atlas-1", "default", "default-1", "priority0-1"} == set(names)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"uri": "u:class+bad name"},
        {"uri": "u:class+" + "a" * 33},
        {"uri": "u:class+atlas\n"},
        {"uri": "u:class+x\nclass evil commit 1mbit"},
        {"uri": "u:conn+nothing"},
        {"prefix": "10.0.0.1/24"},
        {"prefix": "10.0.0.1"},
        {"prefix": "0.0.0.0/0"},
        {"prefix": "10.0.0.0/24\nmatch all"},
        {"prefix": "not-a-prefix"},
        {"prefix": "fe80::%a$(id)b/64"},
        {"prefix": "fe80::%a\nclass evil commit 1mbit max 1mbit\n    match6 src ::/64"},
        {"prefix": "10.0.0.0/7"},
        {"prefix": "8000::/1"},
        {"commit": 0},
        {"commit": 200, "mx": 100},
        {"commit": "abc"},
    ],
)
def test_malformed_entries_dropped(tmp_path, kwargs):
    good = hq("good", 1000, 2000, "10.9.0.0/16")
    text = run(Harness(tmp_path, delta(good, hq("bad", **kwargs))))
    assert text.count("  class ") == 4  # good + default, input and output
    assert "class good" in text and "evil" not in text and "bad" not in text


def test_malformed_structure_dropped(tmp_path):
    uri, vals = hq("x")
    vals["h1"][NIC]["hasService"] = "nope"
    uri2, vals2 = hq("y")
    vals2["h1"][NIC]["hasNetworkAddress"] = []
    assert run(Harness(tmp_path, {uri: vals, uri2: vals2, "z": "junk", "w": {"h1": "junk"}})) == ""


def test_class_level_timing_fallback(tmp_path):
    uri, vals = hq("atlas")
    vals["_params"] = vals["h1"][NIC].pop("_params")
    vals["_params"]["existsDuring"]["start"] = NOW + 600
    assert run(Harness(tmp_path, {uri: vals})) == ""


def test_fixed_items_not_scaled_or_floored(tmp_path):
    # commit below the 1000 mbit floor stays; L3 item scaled into what is left (99000 - 90000 = 9000) while host commit is untouched
    h = Harness(tmp_path, delta(hq("small", 500, 800), hq("big", 89500, 99000, "10.2.0.0/16")), activeNow={NIC: l3item(gbps=100)})
    text = run(h)
    assert "class small commit 500mbit max 800mbit" in text and "class big commit 89500mbit max 99000mbit" in text
    assert "class priority0 commit 9000mbit" in text


def test_host_only_block_with_classmax_has_no_division_error(tmp_path):
    h = Harness(tmp_path, delta(hq("atlas")))
    h.classmax = True
    assert "class atlas" in run(h)


def test_temp_file_removed_when_qos_build_raises(tmp_path, monkeypatch):
    seen = []
    h = Harness(tmp_path, delta(hq("atlas")))

    def boom(tmpFD):
        seen.append(tmpFD.name)
        raise RuntimeError("boom")

    monkeypatch.setattr(h, "addRSTQoS", boom)
    with pytest.raises(RuntimeError):
        h.getAllQOSed()
    assert seen and not os.path.exists(seen[0])


def test_temp_file_removed_when_install_raises(tmp_path, monkeypatch):
    h = Harness(tmp_path, delta(hq("atlas")))
    newFile = tmp_path / "new.conf"
    monkeypatch.setattr(h, "getAllQOSed", lambda: (newFile.write_text("x"), str(newFile))[1])
    monkeypatch.setattr(h, "installFireqos", lambda _f: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        h.startqos()
    assert not newFile.exists()


def test_atomic_write_cleans_up_and_keeps_old(tmp_path, monkeypatch):
    target = tmp_path / "f.conf"
    target.write_text("old")
    monkeypatch.setattr(os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("nope")))
    with pytest.raises(OSError):
        writeFileAtomic(str(target), "new")
    assert target.read_text() == "old" and os.listdir(tmp_path) == ["f.conf"]


def test_install_new_content_and_backup(tmp_path):
    (tmp_path / "fireqos.conf").write_text("old rules\n")
    h = Harness(tmp_path, delta(hq("atlas")))
    h.startqos()
    conf = (tmp_path / "fireqos.conf").read_text()
    assert "class atlas" in conf and h.starts == [conf] and h.qosWarning == ""
    assert (tmp_path / "fireqos.conf.bak").read_text() == "old rules\n"
    assert sorted(os.listdir(tmp_path)) == ["fireqos.conf", "fireqos.conf.bak"]
    h.startqos()  # equal rules and active: nothing to do
    assert len(h.starts) == 1


def test_equal_rules_restart_when_fireqos_inactive(tmp_path):
    h = Harness(tmp_path, delta(hq("atlas")))
    h.startqos()
    h.active = False
    h.startqos()
    assert len(h.starts) == 2


def test_rollback_after_failed_start_and_no_retry(tmp_path):
    (tmp_path / "fireqos.conf").write_text("old rules\n")
    h = Harness(tmp_path, delta(hq("atlas")), startFails=lambda content: "class atlas" in content)
    with pytest.raises(FailedInterfaceCommand) as exc:
        h.startqos()
    assert (tmp_path / "fireqos.conf").read_text() == "old rules\n"
    assert len(h.starts) == 2 and h.starts[1] == "old rules\n"  # failed start, then restart with restored file
    assert "Previous rules restored" in str(exc.value) and "bad line 3" not in str(exc.value) + h.qosWarning
    assert sorted(os.listdir(tmp_path)) == ["fireqos.conf", "fireqos.conf.bak", "fireqos.failed"]
    # same failing content again: not retried, warning stays
    h.startqos()
    assert len(h.starts) == 2 and "not trying" in h.qosWarning.lower()
    # content changed: tried again
    h.activeFromFE = {"output": {"hostqos": delta(hq("atlas", 1000, 2000, "10.8.0.0/16"))}}
    with pytest.raises(FailedInterfaceCommand):
        h.startqos()
    assert len(h.starts) == 4
    # failing rules are gone, old rules come back as wanted: marker cleared, success
    h.activeFromFE = {"output": {"hostqos": {}}}
    h.startFails = lambda content: False
    h.startqos()
    assert h.qosWarning == "" and not (tmp_path / "fireqos.failed").exists()


def test_failed_content_is_retried_after_the_retry_time(tmp_path):
    (tmp_path / "fireqos.conf").write_text("old rules\n")
    h = Harness(tmp_path, delta(hq("atlas")), startFails=lambda content: "class atlas" in content)
    with pytest.raises(FailedInterfaceCommand):
        h.startqos()
    h.startqos()
    assert len(h.starts) == 2
    old = getUTCnow() - qosmod.FIREQOS_RETRY - 1
    os.utime(tmp_path / "fireqos.failed", (old, old))
    h.startFails = lambda content: False
    h.startqos()
    assert len(h.starts) == 3 and "class atlas" in h.starts[2] and not (tmp_path / "fireqos.failed").exists()


def test_failed_start_without_previous_conf_removes_new_one(tmp_path):
    h = Harness(tmp_path, delta(hq("atlas")), startFails=bool)
    with pytest.raises(FailedInterfaceCommand):
        h.startqos()
    assert not (tmp_path / "fireqos.conf").exists()


class RulerHarness(Ruler):
    """Ruler.startwork with FE and component calls stubbed."""

    def __init__(self, tmp, **agent):  # pylint: disable=super-init-not-called
        self.config = Cfg(**agent)
        self.logger = logging.getLogger("t")
        self.workDir = str(tmp)
        self.sitename, self.hostname = "T2", "h1"
        self.activeDeltas, self.activeFromFE, self.activeNew, self.activeNow = {}, {}, {}, {}
        self.layer2 = self.layer3 = None
        self.qosWarning, self.calls = "", []

    def getAllOverlaps(self, _deltas):
        return {}

    def getActiveDeltas(self):
        return {}

    def activeComparison(self, *_a):
        pass

    def activeEnsure(self, *_a):
        pass

    def qosStopped(self):
        return {}

    def startqos(self):
        self.calls.append("qos")
        self.qosWarning = "FireQOS failed"

    def startdscp(self):
        self.calls.append("dscp")


def test_ruler_raises_warning_after_dscp(tmp_path):
    ruler = RulerHarness(tmp_path)
    with pytest.raises(ServiceWarning, match="FireQOS failed"):
        ruler.startwork()
    assert ruler.calls == ["qos", "dscp"]


def test_ruler_noqos_unaffected(tmp_path):
    ruler = RulerHarness(tmp_path, noqos=True)
    ruler.startwork()
    assert ruler.calls == ["dscp"]


def test_ipv4_and_ipv6_matches_use_the_family_keyword(tmp_path):
    # FireQOS writes an IPv6 filter for a plain match inside interface46, which tc rejects for an IPv4 prefix
    text = run(Harness(tmp_path, delta(hq("atlas"), hq("cms", 10000, 50000, "10.2.0.0/16"))))
    for line in (line.split() for line in text.splitlines() if line.strip().startswith("match") and "all" not in line):
        assert (line[0], ":" in line[2]) in (("match4", False), ("match6", True))


def test_host_blocks_have_minrate_and_legacy_blocks_do_not(tmp_path):
    # FireQOS raises every class to 1% of the block rate unless minrate is given
    assert run(Harness(tmp_path, delta(hq("atlas")))).count(" balanced minrate 1mbit\n") == 2
    legacy = run(Harness(tmp_path, activeNow={"eth0": l3item()}))
    assert "interface46 eth0 eth0-input input" in legacy and "minrate" not in legacy


def test_ifb_name_collision_skips_the_later_host_block(tmp_path):
    h = Harness(tmp_path)
    cls = {"name": "a", "commit": 1000, "max": 2000, "prefix": PREFIX6, "fixed": True}
    allQoS = {nic: {"items": [dict(cls)], "total": 10000, "reserved": 1000, "master_intf": nic} for nic in ("enp175s0f0np0", "enp175s0f0np1")}
    with open(tmp_path / "out", "w+", encoding="utf-8") as fd:
        h.prepareQoSFileL3(fd, allQoS)
        fd.seek(0)
        text = fd.read()
    assert text.count("enp175s0f0np0-input input") == 1 and "enp175s0f0np1-input" not in text
    assert text.count("enp175s0f0np1-output output") == 1  # only the shared IFB is a problem
    assert "enp175s0f0n-ifb" in h.qosWarning


def test_class_end_is_exclusive(tmp_path, monkeypatch):
    # Class A ends and class B starts at second T: the Frontend counts them as back to back, so must the Agent
    t = NOW + 1000
    for mod in (qosmod, __import__("SiteRMLibs.timing", fromlist=["x"])):
        monkeypatch.setattr(mod, "getUTCnow", lambda: t)
    h = Harness(tmp_path, delta(hq("a", 60000, 60000, "10.1.0.0/16", end=t), hq("b", 60000, 60000, "10.2.0.0/16", start=t, uri="urn:ogf:network:t2:h1:eth0:conn+local+u2:class+b")))
    text = run(h)
    assert "class b " in text and "class a " not in text and h.qosWarning == ""


def test_failed_marker_does_not_block_restoring_the_old_rules(tmp_path):
    (tmp_path / "fireqos.conf").write_text("old rules\n")
    h = Harness(tmp_path, delta(hq("atlas")), startFails=bool)
    with pytest.raises(FailedInterfaceCommand):
        h.startqos()  # new rules fail and the restore start fails too
    h.startFails, h.active = lambda content: False, False
    h.startqos()
    assert len(h.starts) == 3 and h.starts[2] == "old rules\n" and "not trying" in h.qosWarning.lower()


@pytest.mark.parametrize("marker", ["binary", "future"])
def test_unusable_failed_marker_is_ignored(tmp_path, marker):
    (tmp_path / "fireqos.conf").write_text("old rules\n")
    h = Harness(tmp_path, delta(hq("atlas")), startFails=lambda content: "class atlas" in content)
    with pytest.raises(FailedInterfaceCommand):
        h.startqos()
    path = tmp_path / "fireqos.failed"
    if marker == "binary":
        path.write_bytes(b"\xff\xfe\x00")
    else:
        os.utime(path, (NOW + 10**7, NOW + 10**7))
    h.startFails = lambda content: False
    h.startqos()
    assert "class atlas" in h.starts[-1] and not path.exists()


def test_failed_marker_write_error_still_restores_the_old_rules(tmp_path, monkeypatch):
    (tmp_path / "fireqos.conf").write_text("old rules\n")
    h = Harness(tmp_path, delta(hq("atlas")), startFails=lambda content: "class atlas" in content)
    real = qosmod.writeFileAtomic

    def write(path, content):
        if path.endswith("fireqos.failed"):
            raise OSError("no space")
        real(path, content)

    monkeypatch.setattr(qosmod, "writeFileAtomic", write)
    with pytest.raises(FailedInterfaceCommand):
        h.startqos()
    assert (tmp_path / "fireqos.conf").read_text() == "old rules\n" and h.starts[-1] == "old rules\n"


def test_failed_start_reports_no_command_output(tmp_path):
    h = Harness(tmp_path, delta(hq("atlas")), startFails=lambda content: "class atlas" in content)
    with pytest.raises(FailedInterfaceCommand) as exc:
        h.startqos()
    assert "Err:" not in str(exc.value) and "Err:" not in h.qosWarning
