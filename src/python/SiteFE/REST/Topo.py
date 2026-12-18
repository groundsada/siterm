#!/usr/bin/env python3
# pylint: disable=line-too-long, too-many-arguments, too-many-positional-arguments
"""
Topology API Calls
Title                   : siterm
Author                  : Justas Balcas
Email                   : jbalcas (at) es (dot) net
@Copyright              : Copyright (C) 2025 ESnet
@License                : Apache License, Version 2.0
Date                    : 2025/07/14
"""

import json
import os
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.responses import HTMLResponse
from SiteFE.REST.dependencies import (
    DEFAULT_RESPONSES,
    APIResponse,
    apiReadDeps,
    checkSite,
    forbidExtraQueryParams,
)
from SiteRMLibs.MainUtilities import (
    evaldict,
    getFileContentAsJson,
    getstartupconfig,
    getUTCnow,
)
from SiteRMLibs.TopologyDiagram import (
    activePath,
    activePaths,
    buildDiagram,
    summarizeServiceStates,
)

router = APIRouter()

startupConfig = getstartupconfig()


def loadTopology(deps, sitename):
    """Load topology.json for the site or raise 404."""
    topodir = os.path.join(deps["config"].get(sitename, "privatedir"), "Topology")
    topofname = os.path.join(topodir, "topology.json")
    if not os.path.isfile(topofname):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Topology file not found for site '{sitename}'",
        )
    return getFileContentAsJson(topofname)


def loadActiveDeltas(deps):
    """Return the activeDeltas output (empty dict when there are none)."""
    rows = deps["dbI"].get("activeDeltas", orderby=["insertdate", "DESC"], limit=1)
    return evaldict(rows[0]["output"]) if rows else {}


# =========================================================
# /api/{sitename}/topo/gettopology
# =========================================================


@router.get(
    "/{sitename}/topo/gettopology",
    summary="Get Topology JSON",
    description=("Returns the topology in JSON format for the given site name. If the topology file is not found, a 404 error is returned."),
    tags=["Topology"],
    responses={
        **{
            200: {
                "description": "Topology JSON successfully returned",
                "content": {
                    "application/json": {
                        "example": {
                            "switchname1": {
                                "topo": {},
                                "DeviceInfo": {"type": "switch", "name": "switchname1"},
                                "_id": 0,
                            },
                            "wan2": {
                                "_id": 2,
                                "topo": {
                                    "PortChannel500": {
                                        "device": "switchname1",
                                        "port": {
                                            "capacity": 800000,
                                            "isAlias": "urn:ogf:network:sense-isAlias-sdn-sense.dev:2025:switchname2:PortChannel500",
                                            "wanlink": True,
                                            "vlan_range": ["3611-3619"],
                                            "vlan_range_list": [
                                                3616,
                                                3617,
                                                3618,
                                                3619,
                                                3611,
                                                3612,
                                                3613,
                                                3614,
                                                3615,
                                            ],
                                        },
                                    }
                                },
                                "DeviceInfo": {
                                    "type": "cloud",
                                    "name": "urn:ogf:network:sense-isAlias-sdn-sense.dev:2025:switchname2:PortChannel500",
                                },
                            },
                            "wan3": {
                                "_id": 3,
                                "topo": {
                                    "Port-Channel502": {
                                        "device": "switchname1",
                                        "port": {
                                            "capacity": 400000,
                                            "isAlias": "urn:ogf:network:sense-isAlias-sdn-sense.dev:2025:switchname2:Port-Channel502",
                                            "wanlink": True,
                                            "vlan_range": ["3611-3619"],
                                            "vlan_range_list": [
                                                3616,
                                                3617,
                                                3618,
                                                3619,
                                                3611,
                                                3612,
                                                3613,
                                                3614,
                                                3615,
                                            ],
                                        },
                                    }
                                },
                                "DeviceInfo": {
                                    "type": "cloud",
                                    "name": "urn:ogf:network:sense-isAlias-sdn-sense.dev:2025:switchname2:Port-Channel502",
                                },
                            },
                        }
                    }
                },
            },
            404: {
                "description": "Topology file not found",
                "content": {"application/json": {"example": {"detail": "Topology file not found for site"}}},
            },
        },
        **DEFAULT_RESPONSES,
    },
)
async def gettopology(
    request: Request,
    sitename: str = Path(
        ...,
        description="The site name whose topology is requested.",
        examples=[startupConfig.get("SITENAME", "default")],
    ),
    deps=Depends(apiReadDeps),
    _forbid=Depends(forbidExtraQueryParams()),
):
    """
    Get topology in JSON format for the given site.

    - **sitename**: The site name whose topology is requested.
    - Returns topology as JSON if found, else 404 if file is missing.
    """
    checkSite(deps, sitename)
    return APIResponse.genResponse(request, loadTopology(deps, sitename))


# =========================================================
# /api/{sitename}/topo/graph
# =========================================================


@router.get(
    "/{sitename}/topo/graph",
    summary="Get Topology as a diagram",
    description=(
        "Returns the laid-out site topology (nodes, routed links, health marks, cards) as JSON for the React Flow viewer. "
        "Optional repeated `switch` and `server` query parameters limit the diagram to those devices; WAN peers follow their switches. "
        "`path` limits it to one active L2 connection; `view=graph` returns the diagram without the legend, health and link cards."
    ),
    tags=["Topology"],
    responses={
        **{
            200: {"description": "Diagram JSON: title, subtitle, nodes, edges, marks, cards"},
            404: {
                "description": "Topology file not found or no devices match the filters",
                "content": {"application/json": {"example": {"detail": "Topology file not found for site"}}},
            },
        },
        **DEFAULT_RESPONSES,
    },
)
async def gettopograph(
    sitename: str = Path(
        ...,
        description="The site name whose topology is requested.",
        examples=[startupConfig.get("SITENAME", "default")],
    ),
    switch: Optional[List[str]] = Query(None, description="Only include these switches (repeatable)."),
    server: Optional[List[str]] = Query(None, description="Only include these servers (repeatable)."),
    path: Optional[str] = Query(None, max_length=1024, description="Only show the devices and links of this active L2 connection id."),
    view: Literal["full", "graph"] = Query("full", description="full: diagram with legend, health, path and link cards; graph: the diagram only (for embedding)."),
    deps=Depends(apiReadDeps),
    _forbid=Depends(forbidExtraQueryParams("switch", "server", "path", "view")),
):
    """
    Get the topology as diagram JSON.

    - **sitename**: The site name whose topology is requested.
    - **switch** / **server**: Optional device filters.
    - **path**: Optional active L2 connection id; **view**: full (default) or graph (diagram only).
    """
    return siteDiagram(deps, sitename, switch, server, path, view)


def siteDiagram(deps, sitename, switch, server, path, view):
    """Build the diagram for one site, sharing the filters and 404s of both the JSON and legacy URL."""
    checkSite(deps, sitename)
    filters = {"switch": switch, "server": server}
    if path:
        filters["path"] = activePath(loadActiveDeltas(deps), path)
        if filters["path"] is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Active connection '{path}' not found for site '{sitename}'")
    health = summarizeServiceStates(deps["dbI"].get("servicestates"), getUTCnow())
    diagram = buildDiagram(loadTopology(deps, sitename), sitename, filters, health, cards=view == "full")
    if not diagram["nodes"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No topology devices match the selected filters for site '{sitename}'",
        )
    return diagram


def viewerHtml(diagram):
    """Self-contained viewer page for legacy diagram URLs.

    The graph JSON is embedded with < and > escaped, so device names and topology
    content cannot close the script tag or inject markup into the page.
    """
    payload = json.dumps(diagram).replace("<", "\\u003c").replace(">", "\\u003e")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{json.dumps(diagram['title'])[1:-1].replace('<', '&lt;').replace('>', '&gt;')}</title>"
        '<link rel="stylesheet" href="/assets/js/topology.bundle.css">'
        "</head><body>"
        '<div id="topo" class="topo-view"></div>'
        f'<script type="application/json" id="siterm-diagram">{payload}</script>'
        '<script src="/assets/js/topology.bundle.js"></script>'
        '<script>SiteRMTopology.render(document.getElementById("topo"),JSON.parse(document.getElementById("siterm-diagram").textContent));</script>'
        "</body></html>"
    )


# Kept so existing consumers (monitoring, bookmarks) do not break: the same viewer,
# served on the historical URL, with deprecation headers pointing at /topo/graph.
LEGACY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    # The viewer is our own code, but it needs its own origin for the fonts and the download.
    "Content-Security-Policy": "sandbox allow-scripts allow-same-origin allow-downloads",
    "Deprecation": "true",
    "Sunset": "Wed, 17 Feb 2027 00:00:00 GMT",
}


def legacyHeaders(sitename):
    """Deprecated-URL headers plus the successor-version link for this site."""
    return {**LEGACY_HEADERS, "Link": f'</api/{sitename}/topo/graph>; rel="successor-version"'}


# =========================================================
# /api/{sitename}/topo/archify (deprecated alias)
# =========================================================


@router.get(
    "/{sitename}/topo/archify",
    summary="Get Topology diagram HTML (deprecated alias of /topo/graph)",
    description="Deprecated: serves the same React Flow diagram as /topo/graph, as an HTML page, until the sunset date.",
    tags=["Topology"],
    deprecated=True,
    responses={200: {"description": "Diagram HTML page", "content": {"text/html": {}}}, **DEFAULT_RESPONSES},
)
async def getlegacyhtml(
    sitename: str = Path(..., description="The site name whose topology is requested.", examples=[startupConfig.get("SITENAME", "default")]),
    switch: Optional[List[str]] = Query(None, description="Only include these switches (repeatable)."),
    server: Optional[List[str]] = Query(None, description="Only include these servers (repeatable)."),
    path: Optional[str] = Query(None, max_length=1024, description="Only show the devices and links of this active L2 connection id."),
    view: Literal["full", "graph"] = Query("full", description="full: diagram with cards; graph: diagram only."),
    deps=Depends(apiReadDeps),
    _forbid=Depends(forbidExtraQueryParams("switch", "server", "path", "view")),
):
    """Deprecated alias: same filters as /topo/graph, returning the viewer page."""
    diagram = siteDiagram(deps, sitename, switch, server, path, view)
    return HTMLResponse(content=viewerHtml(diagram), headers=legacyHeaders(sitename))


# =========================================================
# /api/{sitename}/topo/paths
# =========================================================


@router.get(
    "/{sitename}/topo/paths",
    summary="List active L2 paths",
    description="Lists active L2 connections (activeDeltas vsw) with their VLANs, state and devices, for the topology path filter.",
    tags=["Topology"],
    responses={
        200: {"description": "Active L2 connections", "content": {"application/json": {"example": [{"id": "urn:...:conn+abc", "state": "activated", "vlans": [3610], "devices": ["sw1", "dtn1"]}]}}},
        **DEFAULT_RESPONSES,
    },
)
async def getpaths(
    request: Request,
    sitename: str = Path(
        ...,
        description="The site name whose active paths are requested.",
        examples=[startupConfig.get("SITENAME", "default")],
    ),
    deps=Depends(apiReadDeps),
    _forbid=Depends(forbidExtraQueryParams()),
):
    """
    List active L2 connections for the topology path filter.
    """
    checkSite(deps, sitename)
    return APIResponse.genResponse(request, activePaths(loadActiveDeltas(deps)))
