/* global $, SiteRMAuth, SiteRMTopology, fetchConfig, showAjaxWarning, escapeHtml */
SiteRMAuth.setupAjaxAuth();
var configdata = fetchConfig();
var sitename = configdata ? configdata["general"]["sitename"] : null;
var topoRequest = null;
var topoTimer = null;

// Fill the switch/server filters; runs synchronously so multiselect.js sees the options on window load.
function loadFilters() {
    $.ajax({
        url: "/api/" + sitename + "/topo/gettopology",
        dataType: "json",
        async: false,
        error: function(xhr, status, error) {
            showAjaxWarning(
                "Failed to load topology",
                escapeHtml(`HTTP ${xhr.status} – ${error} - xhr: ${xhr.responseText}`)
            );
            console.error("AJAX error:", status, xhr.responseText);
        },
        success: function(json) {
            Object.keys(json).sort().forEach(function(name) {
                var devtype = (json[name]["DeviceInfo"] || {})["type"];
                $("#filter" + devtype).append(
                    $("<option>", {
                        value: name,
                        text: name,
                    }),
                );
            });
        },
    });
}

// Fill the active path filter from active L2 connections; ?path=<connection id> preselects one.
function loadPaths() {
    var wanted = new URLSearchParams(window.location.search).get("path");
    $.ajax({
        url: "/api/" + sitename + "/topo/paths",
        dataType: "json",
        async: false,
        error: function(xhr, status, error) {
            showAjaxWarning(
                "Failed to load active paths",
                escapeHtml(`HTTP ${xhr.status} – ${error} - xhr: ${xhr.responseText}`)
            );
            console.error("AJAX error:", status, xhr.responseText);
        },
        success: function(paths) {
            paths.forEach(function(path) {
                var vlans = path["vlans"].length ? "VLAN " + path["vlans"].join(", ") : "no VLAN";
                $("#filterpath").append(
                    $("<option>", {
                        value: path["id"],
                        text: vlans + " (" + (path["state"] || "unknown") + "): " + path["devices"].join(", "),
                        title: path["id"],
                    }),
                );
            });
            var found = paths.some(function(path) {
                return path["id"] === wanted;
            });
            if (wanted && found) {
                $("#filterpath").val(wanted);
            } else if (wanted) {
                showAjaxWarning("Active path not found", escapeHtml(wanted));
            }
        },
    });
}

// Fetch the laid-out diagram and draw it with React Flow; ?intent=<id> shows that intent's resolved path instead of the filters.
function loadTopology() {
    if (topoRequest) {
        topoRequest.abort();
    }
    var intent = new URLSearchParams(window.location.search).get("intent");
    var url = "/api/" + sitename + "/topo/graph";
    var params = {
        switch: $("#filterswitch").val() || [],
        server: $("#filterserver").val() || [],
    };
    if ($("#filterpath").val()) {
        params.path = $("#filterpath").val();
    }
    if (intent) {
        url = "/api/" + sitename + "/intents/" + encodeURIComponent(intent) + "/diagram";
        params = {};
    }
    $("#topo-status").text("Loading topology...");
    topoRequest = $.ajax({
        url: url,
        data: params,
        traditional: true,
        dataType: "json",
        error: function(xhr, status, error) {
            if (status === "abort") {
                return;
            }
            $("#topo-status").text("");
            showAjaxWarning(
                "Failed to load topology diagram",
                escapeHtml(`HTTP ${xhr.status} – ${error} - xhr: ${xhr.responseText}`)
            );
            console.error("AJAX error:", status, xhr.responseText);
        },
        success: function(diagram) {
            $("#topo-status").text("");
            SiteRMTopology.render(document.getElementById("topo"), diagram);
        },
    });
}

function scheduleTopoLoad() {
    clearTimeout(topoTimer);
    topoTimer = setTimeout(loadTopology, 400);
}

if (sitename) {
    loadFilters();
    loadPaths();
    $(document).ready(loadTopology);
}

// The filters in the page call this by name.
window.scheduleTopoLoad = scheduleTopoLoad;
