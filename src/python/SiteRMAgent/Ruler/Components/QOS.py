#!/usr/bin/env python3
# pylint: disable=line-too-long
"""
Throughput fairshare calculation:
In SENSE, there can be multiple QoS Requests:
End-to-End Path directly to a single DTN with QOS
L3 Path between Routers - where QoS is requested for an IP Range
(There might be 1 to many servers behind same IP Range)

Scenario 1:
Site uplink is 100gbps, 1 DTN - 100gbps.
If Requested path is End-To-End for 10gbps - SiteRM will create vlan with hard QoS for 10gbps for specific vlan.
Remaining 90gbps will be for any other traffic or default traffic.

Scenario 2:
Site uplink is 10gbps, 1 DTN - 10gbps.
If Requested path is End-To-End for 9gbps - SiteRM will create vlan with hard QoS for 9gbps for specific vlan.
Remaining 1gbps will be for any other traffic or default traffic.

Scenario 3:
Site uplink is 10gbps, 1 DTN - 10gbps.
If Requested path is End-To-End for 10gbps - SiteRM Agent will fail to apply rules and will not add QoS.
It exceeds the requirement, Frontend will not accept the request.

Scenario 4:
Site uplink is 100gbps, 10 DTN - each 10gbps.
Once End-To-End QoS added - all remaining traffic can be fairshared for L3 QoS (L3 Path between Routers).
In this case:
If only 1 new L3 Path requested for 50gbps - Site Uplink is capable. Formula in this case on DTN is:
    TotalDTNSpeed = 10*10 = 100
    Requested = 50gbps
    NewRate = 5gbps/server (5gbps/yeach)
In this case - All Agents (which have that specific IPv6 address) -
will put 5gbps priority for matching ipv6 addresses.

Scenario 5:
Site uplink is 100gbps, 10 DTN - each 10gbps.
Once End-To-End QoS added - all remaining traffic can be fairshared for L3 QoS (L3 Path between Routers).
In this case:
Lets say we have 3 L3 Path requested for diff ranges (1st - 10gbps, 2nd - 20gbps, 3rd - 50gbps).
Site uplink is capable to support that, but DTNs each are limited to 10gbps. Formula in this case on DTN is:
    TotalDTNSpeed = 10*10 = 100
    NewRate1st = 1gbps
    NewRate2nd = 2gbps
    NewRate3rd = 5gbps

Authors:
  Justas Balcas jbalcas (at) es (dot) net

Date: 2021/01/20
"""

import os
import re
import tempfile

from SiteRMLibs.CustomExceptions import (
    ConfigException,
    FailedGetDataFromFE,
    FailedInterfaceCommand,
    NotFoundError,
    OverSubscribeException,
)
from SiteRMLibs.ipaddr import getInterfaceSpeed
from SiteRMLibs.MainUtilities import (
    HOSTQOS_CLASS,
    HOSTQOS_MAX_CLASSES,
    HOSTQOS_MIN_PREFIXLEN,
)
from SiteRMLibs.MainUtilities import execute as executeCmd
from SiteRMLibs.MainUtilities import (
    externalCommand,
    generateMD5,
    getAllFileContent,
    getStrictNetwork,
    getUTCnow,
    removeFile,
    writeFileAtomic,
)

COMPONENT = "QOS"
FIREQOS_CONF = "/etc/firehol/fireqos.conf"
# Host QoS class name is the trailing segment of the class URI. Host QoS classes match the LOCAL prefix: src on output, dst on input.
HOSTQOS_MATCH = {"input": "dst", "output": "src"}
HOSTQOS_PREFIX = re.compile(r"[0-9a-fA-F:.]+/[0-9]{1,3}\Z")
# Seconds before FireQOS gets the same QoS rules again after it failed to start with them
FIREQOS_RETRY = 600
# Maps qos.shaping config value to the FireQOS interface direction keyword.
SHAPING_DIRECTIONS = {"bidirectional": "bidirectional", "ingress": "input", "egress": "output"}


class QOS:
    """QOS class to install new limit rules."""

    # pylint: disable=E1101
    def __init__(self):
        self.activeDeltas = {}
        self.activeL2 = []
        self.params = {}
        self.qosPolicy = self.config.get("qos", "policy")
        self._shapingDirection()
        self.qosparams = self.config.get("qos", "qos_params")
        self.classmax = self.config.get("qos", "class_max")
        self.qosTotals = []
        self.qosStop = {}
        self.hostQoS = {}
        self.qosWarning = ""

    @staticmethod
    def fireqosActive():
        """Return interfaces with FireQOS applied. fireqos status without an interface lists them on stdout."""
        out, _err = externalCommand("fireqos status")
        return out.split()

    def qosStopped(self):
        """Return the QoS stop in effect for the site, or an empty dict.
        While stopped, clear FireQOS only if it still has rules applied."""
        try:
            self.qosStop = self.getData(f"/api/{self.sitename}/qosstop")
        except FailedGetDataFromFE as ex:
            self.logger.warning(f"Failed to get QoS stop from FE. Keep previous state. Error: {ex}")
        if int(self.qosStop.get("endtime", 0)) <= getUTCnow():
            if self.qosStop:
                self.logger.info("QoS stop finished. Re-applying QoS rules.")
            self.qosStop = {}
            return self.qosStop
        activeIntfs = self.fireqosActive()
        if activeIntfs:
            self.logger.info(f"QoS is stopped site wide. Clearing FireQOS rules on {activeIntfs}.")
            executeCmd("fireqos clear_all_qos", self.logger)
        return self.qosStop

    def restartQos(self):
        """Restart QOS service"""
        self.logger.info("Restarting fireqos rules")
        executeCmd("fireqos clear_all_qos", self.logger)
        executeCmd("fireqos start", self.logger)

    def getQoSTotals(self):
        """Get Delta information."""
        self.qosTotals = self.getData(f"/api/{self.sitename}/frontend/qosdata")

    def _shapingDirection(self):
        """Return FireQOS direction (bidirectional/input/output) for qos.shaping; raise if invalid."""
        shaping = self.config.get("qos", "shaping", "bidirectional")
        if shaping not in SHAPING_DIRECTIONS:
            raise ConfigException(f"QoS shaping {shaping} is not supported. Use one of {list(SHAPING_DIRECTIONS)}.")
        return SHAPING_DIRECTIONS[shaping]

    def _getvlanlistqos(self):
        """Get vlan qos dict"""
        self.activeL2 = []
        for actkey in ["vsw", "kube", "singleport"]:
            for _key, vals in self.activeDeltas.get("output", {}).get(actkey, {}).items():
                if self.hostname not in vals:
                    continue
                if not self._started(vals):
                    # This resource has not started yet. Continue.
                    continue
                for key, vals1 in vals[self.hostname].items():
                    if not vals1.get("hasLabel", {}).get("value", ""):
                        self.logger.warning("This specific vlan request did not provided vlan id.Ignoring QOS Rules for it")
                        self.logger.warning(f"Resource: {vals1}")
                        continue
                    self.activeL2.append(
                        {
                            "destport": key,
                            "vlan": vals1.get("hasLabel", {}).get("value", ""),
                            "params": vals1.get("hasService", {}),
                        }
                    )

    def getParams(self):
        """Get all params from Host Config"""
        self.logger.info("Getting All Params from config file.")
        self.params = {}
        for interface in self.config.get("agent", "interfaces"):
            params = self.params.setdefault(interface, {})
            params["intf_max"] = int(self.config.get(interface, "bwParams").get("maximumCapacity", getInterfaceSpeed(interface)))
            params["intf_reserve"] = int(self.config.get(interface, "bwParams").get("reservedCapacity", 1000))
            # Take out reserved from intf_max
            self.params[interface]["intf_max"] -= self.params[interface]["intf_reserve"]

    def calculateTotalPerInterface(self, useMasterIntf=False):
        """Calculate total allocated per interface (or per master interface)"""
        for intf, intfDict in self.activeNow.items():
            for _, bwDict in intfDict.items():
                self.params.setdefault(bwDict["master_intf"], {})
                self.params[bwDict["master_intf"]].setdefault("total_allocated", 0)
                self.params[bwDict["master_intf"]].setdefault("total_requests", 0)
                rate = self.convertToRate(bwDict["rules"])
                self.params[bwDict["master_intf"]]["total_allocated"] += rate[0]
                self.params[bwDict["master_intf"]]["total_requests"] += 1
                intfKey = bwDict["master_intf"] if useMasterIntf else intf
                self.params[bwDict["master_intf"]].setdefault(intfKey, 0)
                self.params[bwDict["master_intf"]][intfKey] += rate[0]

    def getTotalAvailableForIP(self, ipaddr):
        """Get total Available for specific IP Rangein range"""
        if ipaddr:
            for iprange, thrg in self.qosTotals[0].items():
                if self.networkOverlap(iprange, ipaddr):
                    return thrg
        return None

    @staticmethod
    def reqRatio(nicAvail, totalReq, reqVal):
        """Calculate request Ratio"""
        return (nicAvail * totalReq) / reqVal

    def calculateRSTFairshare(self, reqRules):
        """Calculate L3 RST Fairshare throughput of this node, not yet fitted to the interface."""
        self.getQoSTotals()
        reqRate, _ = self.convertToRate(reqRules["rules"])
        totalRate = None
        for key in ["src_ipv4", "src_ipv6"]:
            totalRate = self.getTotalAvailableForIP(reqRules[key])
            if totalRate:
                break
        if not totalRate:
            return None
        reserved = int(self.params[reqRules["master_intf"]]["intf_reserve"])
        intfMax = self.params[reqRules["master_intf"]]["intf_max"]
        # Formula 1: Find ratio between all servers total capacity
        # (individualRate/totalRates) = ratio, never above 1 even if the Frontend total misses this host
        ratio = min(round(float(intfMax) / float(totalRate), 4), 1)
        # Formula 2: Find individual node fairshare
        # ratio * reqRate = nodeThrgShare
        return {"reqRate": int(ratio * reqRate), "reserved": reserved}

    def _fitToInterface(self, allQoS):
        """Scale down all shares of a master interface if they do not fit, and apply the minimum rate."""
        needed = {}
        for items in allQoS.values():
            needed.setdefault(items["master_intf"], 0)
            needed[items["master_intf"]] += sum(item["reqRate"] for item in items["items"] if not item.get("fixed"))
        for items in allQoS.values():
            intfMax = self.params[items["master_intf"]]["intf_max"]
            total = needed[items["master_intf"]]
            for item in items["items"]:
                if item.get("fixed"):
                    continue
                if total > intfMax:
                    item["reqRate"] = self.reqRatio(intfMax, item["reqRate"], total)
                # Min for QoS we use 1Gb/s.
                item["reqRate"] = max(int(item["reqRate"]), 1000)

    @staticmethod
    def addMatchEntry(tmpFD, match, mtype, val):
        """Add match entry for ip"""
        tmpFD.write(f"    {match} {mtype} {val}\n")

    def _calcTotalMax(self, items, slaveIntf):
        """Calculate total Max based on flags in config, never below all committed rates"""
        params = self.params[items["master_intf"]]
        totalAll = sum(item["reqRate"] for item in items["items"] if not item.get("fixed")) + items["reserved"]
        if self.classmax and params.get("total_allocated"):
            total = int(params["intf_max"] * params.get(slaveIntf, 0) / params["total_allocated"]) + items["reserved"]
            totalAll = max(total, totalAll)
        # Host QoS commits were taken out of intf_max, so the block rate is the full interface again
        hostCommit = sum(item["commit"] for item in items["items"] if item.get("fixed"))
        if hostCommit:
            # L3 items floored to the minimum rate may add up to more than intf_max, so all commits must fit the rate
            totalAll = max(totalAll + hostCommit, params["intf_max"] + hostCommit + items["reserved"])
        return totalAll

    def _overcommitCheck(self, intf, reqRate, totalRate):
        """Allow QoS Overcommit. Default, yes (return totalRate)
        If allowOvercommit flag defined, then:
          true - means yes (return totalRate)
          false - means no (return reqRate)
        """
        if self.config.has_option(intf, "allowOvercommit"):
            if self.config.getboolean(intf, "allowOvercommit"):
                return totalRate
            return reqRate
        return totalRate

    @staticmethod
    def _minrate(items):
        """FireQOS raises every class to 1% of the block rate, which would inflate small host classes. Blocks with host classes lower that floor."""
        return " minrate 1mbit" if any(item.get("fixed") for item in items["items"]) else ""

    def _ifbCollision(self, owners, intf, allQoS):
        """FireQOS names the IFB device of an input block <first 11 characters of the NIC>-ifb, so NICs sharing them share one
        IFB and the later block replaces the first. Skip the later block if host classes are involved. True if skipped."""
        owner = owners.setdefault(intf[:11], intf)
        if owner == intf or not any(item.get("fixed") for nic in (owner, intf) for item in allQoS[nic]["items"]):
            return False
        msg = f"QoS of {intf} not written. It shares the FireQOS IFB device name {intf[:11]}-ifb with {owner}"
        self.logger.error(msg)
        self.qosWarning = f"{self.qosWarning} {msg}".strip()
        return True

    def prepareQoSFileL3(self, tmpFD, allQoS):
        """Add L3 QoS TC Rules"""
        added, ifbOwner = {}, {}
        for qosType, mtype in {"input": "src", "output": "dst"}.items():
            if self._shapingDirection() not in (qosType, "bidirectional"):
                continue
            for intf, items in allQoS.items():
                if qosType == "input" and self._ifbCollision(ifbOwner, intf, allQoS):
                    continue
                names = {"default"} | {f"priority{num}" for num in range(len(items["items"]))}
                for item in items["items"]:
                    if intf not in added or added[intf][qosType] == 0:
                        added.setdefault(intf, {"input": 0, "output": 0})
                        tmpFD.write(f"\n# SENSE {'Host QoS' if item.get('fixed') else 'L3 Routing Private NS'} Request\n")
                        tmpFD.write(f"interface46 {intf} {intf}-{qosType} {qosType} rate {items['total']}mbit {self.qosparams}{self._minrate(items)}\n")
                    if item.get("fixed"):
                        self._writeHostClass(tmpFD, item, qosType, items["total"], names)
                        added[intf][qosType] += 1
                        continue
                    tmpFD.write(f"  # priority{added[intf][qosType]} belongs to {item['uri']} service\n")
                    totalRate = self._overcommitCheck(items["master_intf"], item["reqRate"], items["total"])
                    tmpFD.write(f"  class priority{added[intf][qosType]} commit {item['reqRate']}mbit max {totalRate}mbit\n")
                    added[intf][qosType] += 1
                    for key, match in {
                        "dst_ipv4": "match",
                        "dst_ipv6": "match6",
                    }.items():
                        for ipval in item["bwDict"].get(key, []):
                            self.addMatchEntry(tmpFD, match, mtype, ipval)
                tmpFD.write("  # Default - all remaining traffic gets mapped to default class\n")
                tmpFD.write(f"  class default commit {items['reserved']}mbit max {items['total']}mbit\n")
                tmpFD.write("    match all\n")

    def _writeHostClass(self, tmpFD, item, qosType, total, names):
        """Write one host QoS class, with a block unique name. Only validated name and prefix reach the file."""
        if not HOSTQOS_PREFIX.match(item["prefix"]):
            self.logger.error(f"Host QoS class {item['name']} not written: invalid prefix")
            return
        name, num = item["name"], 0
        while name in names:
            num += 1
            name = f"{item['name']}-{num}"
        names.add(name)
        tmpFD.write(f"  class {name} commit {item['commit']}mbit max {min(item['max'], total)}mbit\n")
        self.addMatchEntry(tmpFD, "match6" if ":" in item["prefix"] else "match4", HOSTQOS_MATCH[qosType], item["prefix"])

    def _writeQoS(self, tmpFD, allQoS):
        """Add host QoS classes to the interface blocks, fit them to the interface and write them"""
        for nic, classes in self.hostQoS.items():
            block = allQoS.setdefault(nic, {"items": [], "total": 0, "reserved": int(self.params[nic]["intf_reserve"]), "master_intf": nic})
            block["items"].extend(classes)
        self._fitToInterface(allQoS)
        for intf, items in allQoS.items():
            items["total"] = self._calcTotalMax(items, intf)
        if allQoS:
            self.prepareQoSFileL3(tmpFD, allQoS)

    def _calculateQoS(self, tmpFD, useMasterIntf=False):
        """Calculate and Prepare QoS File"""
        self.calculateTotalPerInterface(useMasterIntf)
        allQoS = {}
        for intf, intfDict in self.activeNow.items():
            newThrg = {}
            for uri, bwDict in intfDict.items():
                newThrg = self.calculateRSTFairshare(bwDict)
                if not newThrg:
                    continue
                newThrg["uri"] = uri
                newThrg["bwDict"] = bwDict
                intfKey = bwDict["master_intf"] if useMasterIntf else intf
                allQoS.setdefault(intfKey, {"items": [], "total": 0, "reserved": 0})
                allQoS[intfKey]["reserved"] = newThrg["reserved"]
                allQoS[intfKey]["master_intf"] = bwDict["master_intf"]
                allQoS[intfKey]["items"].append(newThrg)
        self._writeQoS(tmpFD, allQoS)

    def addRSTQoS(self, tmpFD):
        """BW Requests do not reach Agent. Loop over all RST definitions and
        if any our range is with-in network namespace, we add QoS as defined for RST
        """
        if self.qosPolicy == "privatens":
            self._calculateQoS(tmpFD, useMasterIntf=True)
        elif self.qosPolicy == "hostlevel":
            self._calculateQoS(tmpFD)
        elif self.qosPolicy == "default-not-set":
            self.logger.info("QoS Policy not set in configuration. set one of privatens or hostlevel.")
            self._writeQoS(tmpFD, {})
        else:
            raise ConfigException(f"QoS Policy {self.qosPolicy} is not supported.")

    def addVlanQoS(self, tmpFD):
        """Add Vlan BW Request parameters"""
        self._getvlanlistqos()
        alllines = {}
        counter = 0
        for l2req in self.activeL2:
            interface = l2req["destport"]
            intfLine = f"interface vlan.{l2req['vlan']} {interface}-{l2req['vlan']} {self._shapingDirection()} rate"
            if not l2req["params"]:
                self.logger.info(
                    "This specific vlan request did not provided any QOS. \
                                 Ignoring QOS Rules for it"
                )
                continue
            outrate, outtype = self.convertToRate(l2req["params"])
            if self.params[interface]["intf_max"] - outrate < 0:
                raise OverSubscribeException(f"Node is oversubscribed. Will not modify present QoS Rules. Max Rate: {self.params[interface]['intf_max']} Requested Rate: {outrate}")
            self.params[interface]["intf_max"] -= outrate
            # Get params from request
            reqclass = l2req["params"].get("type", "undefined")
            uri = l2req["params"].get("uri", "undefined")
            outlines = []
            outlines.append(f"# SENSE VLAN {l2req['vlan']} {l2req['destport']} {outrate}{outtype} Class: {reqclass}\n")
            outlines.append(f"# Request: {uri}\n")
            outlines.append("# " + "-" * 80 + "\n")
            # In case it is: guaranteedCapped,softCapped,bestEffort - we add diff class
            if reqclass == "guaranteedCapped":
                outlines.append(f"{intfLine} {outrate}{outtype}\n")
            elif reqclass == "softCapped":
                outlines.append(f"{intfLine} ##REPLACEME##mbit\n")
                outlines.append(f"  class default rate {outrate}{outtype}\n")
                # interface vlan.2074 bond0-2074 bidirectional rate 20gbit
                #   class default commit 100mbit
            elif reqclass == "bestEffort":
                outlines.append(f"{intfLine} ##REPLACEME##mbit\n")
                outlines.append(f"  class default rate {outrate}{outtype}\n")
            else:
                outlines.append(f"{intfLine} {outrate}{outtype}\n")
                outlines.append(f"  class default rate {outrate}{outtype}\n")
            outlines.append("# " + "-" * 80 + "\n\n")
            alllines[counter] = {
                "outlines": outlines,
                "outrate": outrate,
                "destport": interface,
                "outtype": outtype,
                "uri": uri,
                "reqclass": reqclass,
            }
            counter += 1
        # Write everything into file
        for counter, l2req in alllines.items():
            maxintf = self.params[l2req["destport"]]["intf_max"] + l2req["outrate"]
            # In case request is bestEffort, we want it to be lower than softCapped or guaranteedCapped
            # So we check which ones evaluates first 1/10, 1/9, 1/8, 1/7, 1/6, 1/5, 1/4, 1/3, 1/2 (and last one is 1)
            # and take the max
            # Loop via range from 10 to 1
            if l2req["reqclass"] == "bestEffort":
                for i in range(10, 0, -1):
                    maxintf = max(maxintf // i, l2req["outrate"])
                    if maxintf > l2req["outrate"]:
                        break
            for line in l2req["outlines"]:
                line = line.replace("##REPLACEME##", str(maxintf))
                tmpFD.writelines(line)

    @staticmethod
    def _hostQoSItem(classUri, vals):
        """Return a validated host QoS class as fixed QoS item, None if the delta entry is malformed."""
        match = HOSTQOS_CLASS.search(classUri)
        svc, addrs = vals.get("hasService"), vals.get("hasNetworkAddress")
        if not match or not isinstance(svc, dict) or not isinstance(addrs, dict):
            return None
        try:
            commit, maxrate = int(svc["reservableCapacity"]), int(svc["maximumCapacity"])
        except (KeyError, TypeError, ValueError):
            return None
        for addr in addrs.values():
            net = getStrictNetwork(addr.get("value") if isinstance(addr, dict) else None, HOSTQOS_MIN_PREFIXLEN)
            if net and 0 < commit <= maxrate:
                return {"name": match.group(1), "commit": commit, "max": maxrate, "prefix": str(net), "fixed": True}
        return None

    def addHostQoS(self):
        """Host QoS classes (Delta hostqos) of this host which are active now, taken from fresh FE active deltas.
        Commits are taken out of the interface rate. Classes of an interface which does not fit are skipped."""
        self.hostQoS = {}
        for classUri, vals in sorted(self.activeFromFE.get("output", {}).get("hostqos", {}).items()):
            if not isinstance(vals, dict) or not isinstance(vals.get(self.hostname), dict):
                continue
            for nic, nicVals in vals[self.hostname].items():
                if not isinstance(nicVals, dict):
                    continue
                timing = nicVals if "_params" in nicVals else vals
                item = self._hostQoSItem(classUri, nicVals)
                # The end is exclusive here, a class ending when the next one starts must not count twice
                if item and self._started(timing) and getUTCnow() < self._getTimings(timing)["end"]:
                    self.hostQoS.setdefault(nic, []).append(item)
        for nic in list(self.hostQoS):
            commit = sum(item["commit"] for item in self.hostQoS[nic])
            if nic not in self.params or commit > self.params[nic]["intf_max"] or len(self.hostQoS[nic]) > HOSTQOS_MAX_CLASSES:
                msg = f"Host QoS classes of {nic} skipped. {len(self.hostQoS[nic])} classes, commit {commit}, available {self.params.get(nic, {}).get('intf_max', 'unknown')}"
                self.logger.error(msg)
                self.qosWarning = f"{self.qosWarning} {msg}".strip()
                del self.hostQoS[nic]
            else:
                self.params[nic]["intf_max"] -= commit

    def getAllQOSed(self):
        """Read all configs and prepare qos doc."""
        self.logger.info("Getting All QoS rules.")
        self.getParams()
        fName = ""
        try:
            with tempfile.NamedTemporaryFile(delete=False, mode="w+") as tmpFile:
                fName = tmpFile.name
                self.addVlanQoS(tmpFile)
                self.addHostQoS()
                self.addRSTQoS(tmpFile)
        except BaseException:
            removeFile(fName)
            raise
        return fName

    def installFireqos(self, newFile):
        """Replace fireqos.conf with the content of newFile and restart FireQOS. If FireQOS does not start,
        put the previous file back, and do not try the same content again."""
        content = getAllFileContent(newFile)
        try:
            old = getAllFileContent(FIREQOS_CONF)
        except NotFoundError:
            old = None
        failedFile = f"{self.workDir}/fireqos.failed"
        if content == old:
            removeFile(failedFile)
            if content and not self.fireqosActive():
                self.logger.info("QoS rules are equal, but FireQOS has no rules applied. Restarting fireqos")
                self.restartQos()
            else:
                self.logger.info("QoS rules are equal. NTD")
            return
        digest = generateMD5(content)
        if self._failedBefore(failedFile, digest):
            self.qosWarning = f"{self.qosWarning} FireQOS failed to start with these QoS rules before. Not trying them again for {FIREQOS_RETRY} seconds unless they change.".strip()
            if old and not self.fireqosActive():
                self._restartRestored()
            return
        self.logger.info("QoS rules are not equal. putting new config file")
        if old is not None:
            writeFileAtomic(f"{self.workDir}/fireqos.conf.bak", old)
        writeFileAtomic(FIREQOS_CONF, content)
        try:
            self.restartQos()
            removeFile(failedFile)
        except (FailedInterfaceCommand, OSError) as ex:
            self.logger.error(f"FireQOS failed to start with new QoS rules. Restoring previous rules. Error: {ex}")
            if old is None:
                removeFile(FIREQOS_CONF)
            else:
                writeFileAtomic(FIREQOS_CONF, old)
            try:
                writeFileAtomic(failedFile, digest)
            except OSError as exmark:
                self.logger.error(f"Could not write {failedFile}. FireQOS will try these rules again. Error: {exmark}")
            self._restartRestored()
            # As before, a failing start fails the Ruler run. Command output stays in the log, not in the exception the Agent reports.
            raise FailedInterfaceCommand("FireQOS failed to start with the new QoS rules. Previous rules restored. See the Ruler log.") from ex

    @staticmethod
    def _failedBefore(failedFile, digest):
        """True if FireQOS failed to start with these rules less than FIREQOS_RETRY seconds ago. An unreadable marker counts as none."""
        try:
            return digest == getAllFileContent(failedFile) and abs(getUTCnow() - int(os.path.getmtime(failedFile))) < FIREQOS_RETRY
        except (NotFoundError, OSError, ValueError):
            return False

    def _restartRestored(self):
        """Restart FireQOS with the previous rules, which are back in fireqos.conf"""
        try:
            self.restartQos()
        except (FailedInterfaceCommand, OSError) as ex:
            self.logger.error(f"FireQOS failed to start with previous QoS rules. Error: {ex}")

    def startqos(self):
        """Main Start."""
        self.qosWarning = ""
        newFile = self.getAllQOSed()
        try:
            self.installFireqos(newFile)
        finally:
            removeFile(newFile)
