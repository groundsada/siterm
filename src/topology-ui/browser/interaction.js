// Interaction checks for the topology viewer, run in headless Chrome.
const results = [];
const check = (name, ok, detail) =>
  results.push({
    name,
    ok: !!ok,
    detail: detail === undefined ? "" : String(detail),
  });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nodeEl = (id) =>
  document.querySelector(`.react-flow__node[data-id="${id}"]`);
const opacity = (el) => (el ? Number(getComputedStyle(el).opacity) : null);
const edgeOpacity = (id) => {
  const g = document.querySelector(`.edge-plane g[data-edge="${id}"]`);
  return g ? Number(getComputedStyle(g).opacity) : null;
};

(async () => {
  await sleep(1200);
  // The checks below are topology aware: neighbours of the focused device stay visible by design.
  const diagram = await fetch(
    new URLSearchParams(location.search).get("f"),
  ).then((r) => r.json());
  const adjacency = {};
  diagram.edges.forEach((edge) => {
    (adjacency[edge.source] ||= new Set()).add(edge.target);
    (adjacency[edge.target] ||= new Set()).add(edge.source);
  });
  const firstServer = diagram.nodes.find((n) => n.type === "server");
  const firstSwitch = diagram.nodes.find((n) => n.type === "switch");
  const firstOther = diagram.nodes.find(
    (n) => n.type !== "server" && n.id !== (firstSwitch || {}).id,
  );
  const searchTerm = (
    firstServer ||
    firstSwitch ||
    diagram.nodes[0]
  ).label.slice(0, 4);
  // A route is only expected between devices that are actually connected.
  const linked = diagram.edges[0];
  const nodes = [...document.querySelectorAll(".react-flow__node")];
  check("nodes rendered", nodes.length >= 3, `${nodes.length} nodes`);
  const links = document.querySelectorAll(".edge-plane path.st-link");
  check("links rendered", links.length > 0, `${links.length} link paths`);
  check(
    "legend rendered",
    !!document.querySelector(".siterm-legend .legend-entry"),
  );
  check(
    "cards rendered",
    document.querySelectorAll(".siterm-cards .card").length >= 3,
  );
  check(
    "node index rendered",
    document.querySelectorAll(".node-outline-item").length >= 3,
  );

  // Focus: clicking a node dims the others and its links stay clear.
  const target = nodeEl((firstSwitch || firstOther).id);
  target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(400);
  const neighbours = adjacency[target.dataset.id] || new Set();
  const others = [...document.querySelectorAll(".react-flow__node")].filter(
    (n) => n !== target && n.dataset.id !== "__legend",
  );
  const dimmed = others.filter(
    (n) => !neighbours.has(n.dataset.id) && opacity(n) < 0.2,
  );
  const unrelated = others.filter((n) => !neighbours.has(n.dataset.id));
  const keptNeighbours = others.filter(
    (n) => neighbours.has(n.dataset.id) && opacity(n) > 0.2,
  );
  check(
    "focus dims unrelated nodes",
    unrelated.length === 0 || dimmed.length === unrelated.length,
    `${dimmed.length}/${unrelated.length} unrelated dimmed`,
  );
  check(
    "focus keeps neighbours visible",
    keptNeighbours.length === neighbours.size,
    `${keptNeighbours.length}/${neighbours.size} neighbours kept`,
  );
  check("focused node stays visible", opacity(target) === 1, opacity(target));
  const edgeGroups = [...document.querySelectorAll(".edge-plane g[data-edge]")];
  const unrelatedEdges = edgeGroups.filter((g) => {
    const edge = diagram.edges.find(
      (e) => `e${diagram.edges.indexOf(e)}` === g.dataset.edge,
    );
    return (
      edge &&
      edge.source !== target.dataset.id &&
      edge.target !== target.dataset.id
    );
  });
  const dimmedEdges = unrelatedEdges.filter((g) => opacity(g) < 0.2).length;
  check(
    "focus dims unrelated links",
    unrelatedEdges.length === 0 || dimmedEdges === unrelatedEdges.length,
    `${dimmedEdges}/${unrelatedEdges.length} unrelated links dimmed`,
  );
  target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(300);
  check(
    "click again clears focus",
    opacity(others[0]) === 1,
    opacity(others[0]),
  );

  // Legend kind preview dims other kinds.
  const legendEntry = document.querySelector(".legend-entry");
  legendEntry.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
  await sleep(300);
  const previewDim = [...document.querySelectorAll(".react-flow__node")].some(
    (n) => opacity(n) < 0.2,
  );
  check("legend preview dims other kinds", previewDim);
  legendEntry.dispatchEvent(new MouseEvent("mouseout", { bubbles: true }));
  await sleep(200);

  // Theme toggle.
  const themeButton = document.querySelector(".theme-switch");
  themeButton.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(200);
  check(
    "theme toggles",
    document.querySelector(".siterm-view").dataset.theme === "dark",
    document.querySelector(".siterm-view").dataset.theme,
  );
  themeButton.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(200);
  check(
    "theme toggles back",
    document.querySelector(".siterm-view").dataset.theme === "light",
  );

  // Search dialog.
  document
    .querySelector(".nav-icon[aria-label='Find a node']")
    .dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(250);
  check(
    "search dialog opens",
    !!document.querySelector(".siterm-dialog .siterm-search"),
  );
  const input = document.querySelector(".siterm-search");
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  ).set;
  setter.call(input, searchTerm);
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await sleep(300);
  const hits = document.querySelectorAll(".siterm-results li").length;
  check(
    "search filters devices",
    hits > 0 && hits < diagram.nodes.length,
    `${hits} results for "${searchTerm}"`,
  );
  document
    .querySelector(".siterm-dialog-head button")
    .dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(200);
  check("search dialog closes", !document.querySelector(".siterm-dialog"));

  // Route: pick two devices and get a route.
  const routeButton = [...document.querySelectorAll(".nav-text")].find(
    (b) => b.textContent.trim() === "ROUTE",
  );
  routeButton.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(150);
  nodeEl(linked.source).dispatchEvent(
    new MouseEvent("click", { bubbles: true }),
  );
  await sleep(150);
  nodeEl(linked.target).dispatchEvent(
    new MouseEvent("click", { bubbles: true }),
  );
  await sleep(400);
  const routePanel = document.querySelector(".route-panel");
  check(
    "route reports a path",
    !!routePanel && /Route: \d+ devices/.test(routePanel.textContent),
    routePanel ? routePanel.textContent.trim() : "no panel",
  );

  // Lens panel.
  const lensButton = [...document.querySelectorAll(".nav-text")].find(
    (b) => b.textContent.trim() === "LENS",
  );
  lensButton.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(250);
  check("lens lists kinds", document.querySelectorAll(".lens-row").length >= 2);

  // Export menu.
  document
    .querySelector(".export-pill")
    .dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(200);
  check(
    "export menu opens",
    !!document.querySelector(".export-menu .drawio, .export-menu button"),
  );
  const menuText = document.querySelector(".export-menu")?.textContent || "";
  check("export offers draw.io", /draw\.io/i.test(menuText), menuText.trim());

  // Zoom controls.
  const zoomBefore = document.querySelector(".zoom-reset").textContent;
  document
    .querySelector(".nav-icon[aria-label='Zoom in']")
    .dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(300);
  const zoomAfter = document.querySelector(".zoom-reset").textContent;
  check(
    "zoom in changes the scale",
    zoomBefore !== zoomAfter,
    `${zoomBefore} -> ${zoomAfter}`,
  );
  document
    .querySelector(".zoom-reset")
    .dispatchEvent(new MouseEvent("click", { bubbles: true }));
  await sleep(300);
  check(
    "zoom reset restores fit",
    document.querySelector(".zoom-reset").textContent === zoomBefore,
    document.querySelector(".zoom-reset").textContent,
  );

  const failed = results.filter((r) => !r.ok);
  const out = document.createElement("pre");
  out.id = "results";
  out.textContent = JSON.stringify({
    total: results.length,
    failed: failed.length,
    results,
  });
  document.body.appendChild(out);
})();
