#!/usr/bin/env python3
"""Host QoS intent resolver: host, NIC, QoS enforcement, window, bandwidth and prefix admission, dry-run document."""

import ipaddress

from SiteFE.Intents.network import (
    SiteState,
    _dict,
    _hostIntf,
    _nodePorts,
    _overlaps,
    capacity,
    findPort,
    nodeType,
    portUri,
    qosEnforced,
    usedBandwidth,
)
from SiteFE.Intents.resolver import _err, _rfc3339, _schedule
from SiteRMLibs.MainUtilities import getUTCnow

DEFAULT_START = {"seconds": 10}
DEFAULT_END = {"months": 3}


def defaultWindow(state: SiteState) -> tuple[int, int]:
    """Return the site default (start, end) like PolicyService applies from default_params."""
    params = _dict(_dict(state.main.get(state.sitename)).get("default_params"))
    return getUTCnow(**(_dict(params.get("starttime")) or DEFAULT_START)), getUTCnow(**(_dict(params.get("endtime")) or DEFAULT_END))


def _activePrefixes(state: SiteState, host: str, nic: str, start: int, end: int):
    """Yield (prefix network, connection id) of host QoS classes on host nic overlapping start..end."""
    for connid, entry in _dict(state.active.get("hostqos")).items():
        if not isinstance(entry, dict) or not _overlaps(entry, start, end):
            continue
        for port, data in _nodePorts(entry, host):
            if port != nic:
                continue
            for addr in _dict(data.get("hasNetworkAddress")).values():
                try:
                    yield ipaddress.ip_network(str(_dict(addr).get("value")), strict=False), str(connid)
                except ValueError:
                    continue


def resolveHostQoS(state: SiteState, intent: dict) -> dict:
    """Resolve a hostqos intent dict into a dry-run document or raise IntentError."""
    host = intent["host"]
    if nodeType(state, host) != "server":
        raise _err(422, "unknown-host", "Unknown host", "/host", f"{host} is not a known server")
    nic = findPort(state, host, intent["nic"])
    if not nic:
        raise _err(422, "unknown-nic", "Unknown NIC", "/nic", f"Unknown NIC {intent['nic']} on {host}")
    if not qosEnforced(state, host, nic):
        raise _err(422, "qos-not-enforced", "QoS not enforced", "/host", f"QoS is not enforced on {host}")
    cap = capacity(state, host, nic)
    if cap is None:
        raise _err(422, "unknown-capacity", "Unknown capacity", "/nic", f"{host} did not report a capacity for {nic}")
    sched = _dict(intent.get("schedule"))
    defStart, defEnd = defaultWindow(state)
    start = sched.get("start") or defStart
    # Without an end, the default lifetime counts from the start
    end = sched.get("end") or (start + defEnd - getUTCnow() if sched.get("start") else defEnd)
    start, end = _schedule({"schedule": {"start": start, "end": end}}, state.now)
    classes = intent["classes"]
    for idx, item in enumerate(classes):
        if item["max"] > cap:
            raise _err(422, "invalid-capacity", "Invalid capacity", f"/classes/{idx}/max", f"max {item['max']} Mbit/s is above the {cap} Mbit/s capacity of {host} {nic}", {"max_capacity": cap})
    # The Agent commits at most maximumCapacity less reservedCapacity (default 1000) to a NIC
    usable = cap - int(_dict(_dict(_hostIntf(state, host, nic)).get("bwParams")).get("reservedCapacity", 1000))
    used, commit = usedBandwidth(state, host, nic, start, end), sum(item["commit"] for item in classes)
    if used + commit > usable:
        avail = max(usable - used, 0)
        raise _err(
            409,
            "insufficient-bandwidth",
            "Insufficient bandwidth",
            "/classes",
            f"Insufficient bandwidth on {host} {nic}: {avail} Mbit/s available, {commit} Mbit/s committed in the request",
            {"bottleneck": {"node": host, "port": nic, "available": avail}, "max_capacity": avail},
        )
    taken = list(_activePrefixes(state, host, nic, start, end))
    for idx, item in enumerate(classes):
        net = ipaddress.ip_network(item["prefix"])
        for other, connid in taken:
            if net.version == other.version and net.overlaps(other):
                raise _err(409, "prefix-overlap", "Prefix overlap", f"/classes/{idx}/prefix", f"{net} overlaps {other} of an existing class ({connid}) on {host} {nic}")
    return {
        "kind": "hostqos",
        "alias": intent.get("alias"),
        "host": host,
        "nic": nic,
        "unit": "mbps",
        "schedule": {"start": _rfc3339(start), "end": _rfc3339(end)},
        "classes": [{"name": item["name"], "prefix": item["prefix"], "commit": item["commit"], "max": item["max"]} for item in classes],
        "bandwidth": {"capacity": cap, "reserved": used, "committed": commit, "available": usable - used - commit},
        "_internal": {"start": start, "end": end, "uri": portUri(state, host, nic)},
    }


def pinnedHostQoS(resolved: dict, start: int, end: int) -> dict:
    """Return a resolver input that reproduces the resolved classes in a new window."""
    return {
        "kind": "hostqos",
        "alias": resolved.get("alias"),
        "host": resolved["host"],
        "nic": resolved["nic"],
        "schedule": {"start": int(start), "end": int(end)},
        "classes": resolved["classes"],
    }
