/* eslint-disable react/prop-types -- the viewer takes its data from the diagram JSON */
import {
  Handle,
  Panel,
  Position,
  ReactFlow,
  useReactFlow,
  ViewportPortal,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { downloadDrawio } from "./drawio.js";
import "./topology.css";

const KIND_LABELS = {
  cloud: "WAN peer",
  site: "Site",
  switch: "Switch",
  server: "Server",
  lan: "LAN",
};
const SIGILS = {
  cloud: (
    <path d="M4.3 12.5h7.3a2.4 2.4 0 0 0 .2-4.8 4 4 0 0 0-7.5-1.3A3.1 3.1 0 0 0 4.3 12.5Z" />
  ),
  switch: (
    <>
      <path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" />
      <circle cx="5" cy="4.5" r="1" className="sigil-fill" />
      <circle cx="10.5" cy="8" r="1" className="sigil-fill" />
      <circle cx="7" cy="11.5" r="1" className="sigil-fill" />
    </>
  ),
  server: <path d="M6 3 3 8l3 5M10 3l3 5-3 5" />,
  lan: (
    <>
      <rect x="2.5" y="5" width="8.5" height="8" rx="1.5" />
      <path d="M8 2.5h5.5V8M13.5 2.5 7.5 8.5" />
    </>
  ),
  site: (
    <>
      <rect x="2" y="3" width="12" height="10" rx="2" />
      <path d="M2 6.5h12" />
      <circle cx="4.1" cy="4.8" r=".7" className="sigil-fill" />
      <circle cx="6.3" cy="4.8" r=".7" className="sigil-fill" />
    </>
  ),
};
const LEGEND_H = 68;

// Archify node markup: opaque mask rect, tinted kind rect, sigil, centred label/sublabel, health restroke/dot.
function DeviceNode({ data }) {
  const [w, h] = data.size;
  return (
    <div
      className={`siterm-node${data.selected ? " sel" : ""}`}
      style={{ width: w, height: h }}
      tabIndex={0}
      role="button"
      aria-pressed={!!data.selected}
      aria-label={`Focus ${data.label}, ${data.sublabel}`}
      title={`${data.label} · ${data.sublabel} · Architecture component`}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          data.onFocus(data.id);
        }
      }}
    >
      <Handle
        type="target"
        position={Position.Top}
        isConnectable={false}
        className="siterm-handle"
      />
      <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`}>
        <rect width={w} height={h} rx="8" className="c-mask" />
        <rect width={w} height={h} rx="8" className={`c-kind c-${data.type}`} />
        {data.mark && (
          <rect
            width={w}
            height={h}
            rx="8"
            className="c-health"
            style={{ stroke: data.mark.color }}
          />
        )}
        <g
          aria-hidden="true"
          className={`semantic-sigil s-${data.type}`}
          transform="translate(6 6) scale(0.6875)"
        >
          {SIGILS[data.type]}
        </g>
        <text
          x={w / 2}
          y="28"
          className="t-primary"
          fontSize="11"
          fontWeight="600"
          textAnchor="middle"
        >
          {data.label}
        </text>
        <text
          x={w / 2}
          y="44"
          className="t-muted"
          fontSize="9"
          textAnchor="middle"
        >
          {data.sublabel}
        </text>
        {data.mark && (
          <circle
            className="st-dot"
            cx={w - 10}
            cy="10"
            r="4"
            fill={data.mark.color}
          >
            <title>{data.mark.title}</title>
          </circle>
        )}
      </svg>
      <Handle
        type="source"
        position={Position.Bottom}
        isConnectable={false}
        className="siterm-handle"
      />
    </div>
  );
}

// All physical links of every device pair, drawn in the diagram's own coordinates under the nodes.
function EdgePlane({ edges, size, opacityFor }) {
  return (
    <ViewportPortal>
      <svg
        className="edge-plane"
        width={size.width}
        height={size.height}
        viewBox={`0 0 ${size.width} ${size.height}`}
      >
        {edges.map((edge) => (
          <g
            key={edge.id}
            data-edge={edge.id}
            style={{ opacity: opacityFor(edge) }}
          >
            {edge.lines.map((line, i) => (
              <path
                key={i}
                className={`st-link${line.off ? " st-off" : ""}`}
                d={line.d}
                stroke={line.color}
                strokeWidth={line.width}
                strokeDasharray={line.dash || undefined}
              >
                <title>{line.title}</title>
              </path>
            ))}
            {edge.rings.map((ring, i) => (
              <ellipse
                key={i}
                className="st-lag"
                cx={ring.cx}
                cy={ring.cy}
                rx={ring.rx}
                ry={ring.ry}
              >
                <title>{ring.title}</title>
              </ellipse>
            ))}
          </g>
        ))}
      </svg>
    </ViewportPortal>
  );
}

function LegendNode({ data }) {
  return (
    <div className="siterm-legend">
      <div className="legend-title">Legend</div>
      <div className="legend-entries">
        {data.kinds.map((kind) => (
          <button
            type="button"
            key={kind.type}
            className={`legend-entry t-${kind.type}`}
            onMouseEnter={() => data.onPreview(kind.type)}
            onMouseLeave={() => data.onPreview(null)}
            onClick={() => data.onSelect(kind.type)}
            aria-pressed={data.selected === kind.type}
          >
            <svg width="16" height="10">
              <rect
                width="16"
                height="10"
                rx="2.5"
                className={`c-kind c-${kind.type}`}
              />
            </svg>
            <span>{kind.label}</span>
            <span className="legend-count">{kind.count}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

const nodeTypes = { device: DeviceNode, legend: LegendNode };

const SearchIcon = () => (
  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
    <circle
      cx="7"
      cy="7"
      r="4.5"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
    />
    <path
      d="M10.5 10.5 14 14"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
    />
  </svg>
);
const PresentIcon = () => (
  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
    <path
      d="M2 6V2h4M14 6V2h-4M2 10v4h4M14 10v4h-4"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);
const matches = (node, text, useRegex) => {
  const q = text.trim();
  if (!q) return true;
  if (useRegex) {
    try {
      const pattern = new RegExp(q, "i");
      return pattern.test(node.label) || pattern.test(node.sublabel);
    } catch {
      return true;
    }
  }
  const lower = q.toLowerCase();
  return (
    node.label.toLowerCase().includes(lower) ||
    node.sublabel.toLowerCase().includes(lower)
  );
};

function bfsRoute(picks, neighbours) {
  if (picks.length < 2) return null;
  const [from, to] = picks;
  const queue = [[from]];
  const seen = new Set([from]);
  while (queue.length) {
    const path = queue.shift();
    const last = path[path.length - 1];
    if (last === to) return new Set(path);
    for (const next of neighbours[last] || []) {
      if (!seen.has(next)) {
        seen.add(next);
        queue.push([...path, next]);
      }
    }
  }
  return new Set();
}

function Root({ diagram }) {
  const [theme, setTheme] = useState("light");
  const [focused, setFocused] = useState(null);
  const [routeMode, setRouteMode] = useState(false);
  const [routePicks, setRoutePicks] = useState([]);
  const [lens, setLens] = useState(false);
  const [previewKind, setPreviewKind] = useState(null);
  const [selectedKind, setSelectedKind] = useState(null);
  const [dialog, setDialog] = useState(null);
  const [exportOpen, setExportOpen] = useState(false);
  const flowWrap = useRef(null);
  const container = useRef(null);
  const [zoom, setZoom] = useState(1);
  const [baseZoom, setBaseZoom] = useState(1);
  const [canvas, setCanvas] = useState({ width: 0, height: 0 });
  const [focusTarget, setFocusTarget] = useState(null);
  const [query, setQuery] = useState("");
  const [useRegex, setUseRegex] = useState(false);

  const { neighbours, size, marks, byId, edgeEnds } = useMemo(() => {
    const neighbours = {};
    const edgeEnds = {};
    for (const e of diagram.edges) {
      (neighbours[e.source] ||= new Set()).add(e.target);
      (neighbours[e.target] ||= new Set()).add(e.source);
      edgeEnds[e.id] = [e.source, e.target];
    }
    const right = Math.max(
      0,
      ...diagram.nodes.map((n) => n.pos[0] + n.size[0]),
    );
    const bottom = Math.max(
      0,
      ...diagram.nodes.map((n) => n.pos[1] + n.size[1]),
    );
    return {
      neighbours,
      edgeEnds,
      byId: new Map(diagram.nodes.map((n) => [n.id, n])),
      marks: Object.fromEntries(diagram.marks.map((m) => [m.id, m])),
      size: {
        width: Math.ceil(right + 40),
        height: Math.ceil(bottom + 40 + 28 + LEGEND_H),
      },
    };
  }, [diagram]);

  // The diagram is drawn in its own coordinates and mapped onto the canvas width, exactly like the old SVG viewBox.
  useEffect(() => {
    const el = flowWrap.current;
    if (!el) return undefined;
    const apply = () => {
      const width = el.clientWidth;
      if (width) {
        setBaseZoom(width / size.width);
        setCanvas({ width, height: el.clientHeight });
      }
    };
    apply();
    const observer = new ResizeObserver(apply);
    observer.observe(el);
    return () => observer.disconnect();
  }, [size.width]);

  const routeNodes = bfsRoute(routePicks, neighbours);
  const routeEdges = new Set(
    diagram.edges
      .filter((e) => routeNodes?.has(e.source) && routeNodes?.has(e.target))
      .map((e) => e.id),
  );
  const highlightKind = previewKind || selectedKind;

  function nodeOpacity(id, type) {
    if (highlightKind) return type === highlightKind ? 1 : 0.11;
    if (routeNodes) return routeNodes.has(id) ? 1 : 0.13;
    if (routePicks.length) return routePicks.includes(id) ? 1 : 0.13;
    if (routeMode) return 1;
    if (query.trim()) return matches(byId.get(id), query, useRegex) ? 1 : 0.13;
    if (focused)
      return id === focused ? 1 : neighbours[focused]?.has(id) ? 0.62 : 0.13;
    return 1;
  }
  function edgeOpacity(edge) {
    const [a, b] = edgeEnds[edge.id];
    if (highlightKind)
      return byId.get(a)?.type === highlightKind ||
        byId.get(b)?.type === highlightKind
        ? 1
        : 0.11;
    if (routeNodes) return routeEdges.has(edge.id) ? 1 : 0.13;
    if (routePicks.length) return 0.13;
    if (focused) return a === focused || b === focused ? 1 : 0.13;
    return 1;
  }

  function clickNode(id) {
    if (routeMode) {
      setRoutePicks((prev) =>
        prev.length === 1 && prev[0] !== id ? [...prev, id] : [id],
      );
      return;
    }
    setFocused((prev) => (prev === id ? null : id));
  }
  const clearFocus = () => {
    setFocused(null);
    setRoutePicks([]);
    setSelectedKind(null);
  };

  const nodes = [
    ...diagram.nodes.map((node) => ({
      id: node.id,
      type: "device",
      position: { x: node.pos[0], y: node.pos[1] },
      width: node.size[0],
      height: node.size[1],
      draggable: false,
      connectable: false,
      style: { opacity: nodeOpacity(node.id, node.type) },
      data: {
        ...node,
        mark: marks[node.id],
        selected: focused === node.id,
        onFocus: clickNode,
      },
    })),
    {
      id: "__legend",
      type: "legend",
      position: { x: 40, y: size.height - LEGEND_H - 16 },
      width: 300,
      height: LEGEND_H,
      draggable: false,
      connectable: false,
      zIndex: 2,
      data: {
        kinds: [...new Set(diagram.nodes.map((n) => n.type))].map((type) => ({
          type,
          label: KIND_LABELS[type],
          count: diagram.nodes.filter((n) => n.type === type).length,
        })),
        selected: selectedKind,
        onPreview: setPreviewKind,
        onSelect: (k) => setSelectedKind(selectedKind === k ? null : k),
      },
    },
  ];
  const edges = diagram.edges;

  function handleSearchSelect(id) {
    setFocused(id);
    setFocusTarget({ id, nonce: Date.now() });
  }

  return (
    <div className="siterm-view" data-theme={theme} ref={container}>
      <div
        className="siterm-toolbar"
        role="toolbar"
        aria-label="Diagram actions"
      >
        <button
          type="button"
          className={`theme-switch ${theme}`}
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
          title="Toggle light/dark theme"
        >
          <span className="theme-knob" />
        </button>
        <span className="preset-pill" title="Classic style (Archify default)">
          Classic ▾
        </span>
        <span className="motion-pill">Still</span>
        <button
          type="button"
          className="tool-icon"
          onClick={() =>
            document.fullscreenElement
              ? document.exitFullscreen()
              : container.current?.requestFullscreen?.()
          }
          aria-label="Present fullscreen"
          title="Present (fullscreen)"
        >
          <PresentIcon />
        </button>
        <div className="export-wrap">
          <button
            type="button"
            className="export-pill"
            onClick={() => setExportOpen(!exportOpen)}
            aria-expanded={exportOpen}
          >
            Export
          </button>
          {exportOpen && (
            <div className="export-menu" role="menu">
              <button
                type="button"
                onClick={() => {
                  setExportOpen(false);
                  downloadDrawio(diagram);
                }}
              >
                Download draw.io (.drawio)
              </button>
            </div>
          )}
        </div>
      </div>
      <header className="siterm-header">
        <div className="siterm-title-row">
          <span className="pulse-dot" />
          <h1>{diagram.title}</h1>
        </div>
        <p className="siterm-subtitle">{diagram.subtitle}</p>
      </header>
      <div className="diagram-container">
        <div
          className="flow-wrap"
          ref={flowWrap}
          style={{ aspectRatio: `${size.width} / ${size.height}` }}
        >
          <ReactFlow
            nodes={nodes}
            edges={[]}
            nodeTypes={nodeTypes}
            nodesDraggable={false}
            nodesConnectable={false}
            nodesFocusable={false}
            edgesFocusable={false}
            elementsSelectable={false}
            selectNodesOnDrag={false}
            minZoom={0.05}
            maxZoom={4}
            defaultViewport={{ x: 0, y: 0, zoom: 1 }}
            onNodeClick={(_, node) =>
              node.id !== "__legend" && clickNode(node.id)
            }
            onPaneClick={clearFocus}
            onMove={(_, viewport) => setZoom(viewport.zoom)}
            proOptions={{ hideAttribution: true }}
            aria-label={`${diagram.title}: ${diagram.subtitle}`}
          >
            <EdgePlane edges={edges} size={size} opacityFor={edgeOpacity} />
            <FlowChrome
              baseZoom={baseZoom}
              zoom={zoom}
              canvas={canvas}
              focusTarget={focusTarget}
              nodes={diagram.nodes}
              routeMode={routeMode}
              setRouteMode={setRouteMode}
              setRoutePicks={setRoutePicks}
              setFocused={setFocused}
              lens={lens}
              setLens={setLens}
              setDialog={setDialog}
            />
            {routeMode && (
              <Panel position="top-left">
                <span className="siterm-hint">
                  {routePicks.length
                    ? "Pick an end device"
                    : "Pick a start device"}
                </span>
              </Panel>
            )}
          </ReactFlow>
        </div>
        {lens && (
          <div className="lens-panel">
            <div className="lens-head">
              <strong>Kinds</strong>
              <button
                type="button"
                onClick={() => setLens(false)}
                aria-label="Close lens"
              >
                ×
              </button>
            </div>
            {nodes
              .find((n) => n.id === "__legend")
              .data.kinds.map((kind) => (
                <button
                  type="button"
                  key={kind.type}
                  className={`lens-row t-${kind.type}`}
                  onClick={() =>
                    setSelectedKind(
                      selectedKind === kind.type ? null : kind.type,
                    )
                  }
                  aria-pressed={selectedKind === kind.type}
                >
                  <span className={`lens-swatch c-${kind.type}`} />
                  <span>{kind.label}</span>
                  <span className="lens-count">{kind.count}</span>
                </button>
              ))}
          </div>
        )}
        {routeNodes && (
          <div className="route-panel">
            <strong>
              {routeNodes.size
                ? `Route: ${routeNodes.size} devices`
                : "No route between these devices"}
            </strong>
            <button type="button" onClick={() => setRoutePicks([])}>
              Clear
            </button>
          </div>
        )}
      </div>
      <Cards cards={diagram.cards} />
      <NodeIndex
        diagram={diagram}
        focused={focused}
        onFocus={handleSearchSelect}
      />
      {dialog === "search" && (
        <Dialog title="Find a node" onClose={() => setDialog(null)}>
          <SearchList
            diagram={diagram}
            onSelect={handleSearchSelect}
            query={query}
            setQuery={setQuery}
            useRegex={useRegex}
            setUseRegex={setUseRegex}
          />
        </Dialog>
      )}
      {dialog === "help" && (
        <Dialog title="Diagram guide" onClose={() => setDialog(null)}>
          <ul className="siterm-help">
            <li>
              Click a device to focus it: its links and neighbours stay clear,
              everything else fades.
            </li>
            <li>ROUTE then click two devices to trace the shortest route.</li>
            <li>LENS or a Legend row highlights one device kind.</li>
            <li>Scroll to zoom, drag to pan. View resets the view.</li>
            <li>Export downloads the diagram as a .drawio file.</li>
            <li>The switch toggles light and dark theme.</li>
          </ul>
        </Dialog>
      )}
    </div>
  );
}

// Keeps the diagram mapped onto the canvas exactly like the old SVG viewBox, and owns the zoom controls.
function FlowChrome({
  baseZoom,
  zoom,
  canvas,
  focusTarget,
  nodes,
  routeMode,
  setRouteMode,
  setRoutePicks,
  setFocused,
  lens,
  setLens,
  setDialog,
}) {
  const { setViewport, zoomIn, zoomOut } = useReactFlow();

  useEffect(() => {
    if (baseZoom) setViewport({ x: 0, y: 0, zoom: baseZoom });
  }, [baseZoom, setViewport]);

  // Centring a device keeps the current zoom, like clicking it in the diagram.
  useEffect(() => {
    if (!focusTarget || !canvas.width) return;
    const node = nodes.find((item) => item.id === focusTarget.id);
    if (!node) return;
    const scale = zoom || baseZoom;
    setViewport({
      x: canvas.width / 2 - (node.pos[0] + node.size[0] / 2) * scale,
      y: canvas.height / 2 - (node.pos[1] + node.size[1] / 2) * scale,
      zoom: scale,
    });
  }, [focusTarget, canvas, nodes, zoom, baseZoom, setViewport]);

  return (
    <>
      <Panel position="bottom-right" className="diagram-nav">
        <button
          type="button"
          className={`nav-text${routeMode ? " active-route" : ""}`}
          onClick={() => {
            setRouteMode(!routeMode);
            setRoutePicks([]);
            setFocused(null);
          }}
          aria-pressed={routeMode}
          title="Trace a route: click two devices (R)"
        >
          ROUTE
        </button>
        <button
          type="button"
          className={`nav-text${lens ? " active-lens" : ""}`}
          onClick={() => setLens(!lens)}
          aria-pressed={lens}
          title="Compare device kinds (L)"
        >
          LENS
        </button>
        <button
          type="button"
          className="nav-icon"
          onClick={() => setDialog("search")}
          aria-label="Find a node"
          title="Find a node (/)"
        >
          <SearchIcon />
        </button>
        <button
          type="button"
          className="nav-icon"
          onClick={() => setDialog("help")}
          aria-label="Diagram guide"
          title="Diagram guide (?)"
        >
          ?
        </button>
        <span className="nav-divider" />
        <button
          type="button"
          className="nav-icon"
          onClick={() => zoomOut()}
          aria-label="Zoom out"
        >
          −
        </button>
        <button
          type="button"
          className="zoom-reset"
          onClick={() => setViewport({ x: 0, y: 0, zoom: baseZoom })}
          title="Fit the whole diagram"
        >
          {Math.round((zoom / (baseZoom || 1)) * 100)}%
        </button>
        <button
          type="button"
          className="nav-icon"
          onClick={() => zoomIn()}
          aria-label="Zoom in"
        >
          +
        </button>
      </Panel>
    </>
  );
}

function Dialog({ title, onClose, children }) {
  return (
    <div className="siterm-dialog-back" onClick={onClose}>
      <div
        className="siterm-dialog"
        role="dialog"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="siterm-dialog-head">
          <strong>{title}</strong>
          <button type="button" onClick={onClose} aria-label="Close dialog">
            ×
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

function SearchList({
  diagram,
  onSelect,
  query,
  setQuery,
  useRegex,
  setUseRegex,
}) {
  return (
    <>
      <input
        autoFocus
        className="siterm-search"
        placeholder={useRegex ? "Regular expression…" : "Search devices…"}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      <label className="siterm-regex">
        <input
          type="checkbox"
          checked={useRegex}
          onChange={(e) => setUseRegex(e.target.checked)}
        />
        Regular expression
      </label>
      <ul className="siterm-results">
        {diagram.nodes
          .filter((n) => matches(n, query, useRegex))
          .slice(0, 14)
          .map((n) => (
            <li key={n.id}>
              <button type="button" onClick={() => onSelect(n.id)}>
                <span className={`node-outline-dot c-${n.type}`} />
                <strong>{n.label}</strong>
                <small>{n.sublabel}</small>
              </button>
            </li>
          ))}
      </ul>
    </>
  );
}

function Cards({ cards }) {
  if (!cards?.length) return null;
  return (
    <div className="siterm-cards">
      {cards.map((card) => (
        <div
          className="card"
          key={card.title}
          style={{ "--card-tone": card.dot }}
        >
          <div className="card-header">
            <div className="card-dot" style={{ background: card.dot }} />
            <h3>{card.title}</h3>
          </div>
          <ul>
            {card.items.map((item, i) =>
              typeof item === "string" ? (
                <li key={i}>{item}</li>
              ) : (
                <li key={i} className="st-legend">
                  {item.ring && <span className="st-ring" />}
                  {item.dot && (
                    <span
                      className="st-state"
                      style={{ background: item.color }}
                    />
                  )}
                  {item.width != null && (
                    <span
                      className="st-swatch"
                      style={{
                        borderTopColor: item.color,
                        borderTopWidth: item.width,
                        borderTopStyle: item.dash
                          ? item.dash === "1 5"
                            ? "dotted"
                            : "dashed"
                          : "solid",
                      }}
                    />
                  )}
                  {item.text}
                </li>
              ),
            )}
          </ul>
        </div>
      ))}
    </div>
  );
}

function NodeIndex({ diagram, focused, onFocus }) {
  if (!diagram.nodes.length) return null;
  return (
    <nav className="node-outline" aria-label="Node index">
      <div className="node-outline-head">
        <strong>Node index</strong>
        <span className="node-outline-count">{diagram.nodes.length}</span>
      </div>
      <ol className="node-outline-list">
        {diagram.nodes.map((node) => (
          <li key={node.id}>
            <button
              type="button"
              className={`node-outline-item t-${node.type}${focused === node.id ? " current" : ""}`}
              onClick={() => onFocus(node.id)}
            >
              <span className={`node-outline-dot c-${node.type}`} />
              <strong>{node.label}</strong>
              <small>{node.sublabel}</small>
            </button>
          </li>
        ))}
      </ol>
    </nav>
  );
}

const roots = new WeakMap();
let lastReceived = null;
let lastTarget = null;
const render = (el, diagram) => {
  if (!roots.has(el)) roots.set(el, createRoot(el));
  roots
    .get(el)
    .render(
      <Root
        key={`${diagram.title}-${diagram.nodes.length}-${diagram.edges.length}`}
        diagram={diagram}
      />,
    );
};

window.SiteRMTopology = {
  render,
  clear(el) {
    roots.get(el)?.unmount();
    roots.delete(el);
  },
  // A Grafana panel posts the diagram it fetched from the datasource proxy into this frame.
  // The panel keeps posting until the frame answers, so the same diagram may arrive twice.
  receive(data, el) {
    if (!data || !Array.isArray(data.nodes) || !Array.isArray(data.edges))
      return false;
    const target = el || document.getElementById("topo");
    if (lastReceived === data && lastTarget === target) return true;
    lastReceived = data;
    lastTarget = target;
    render(target, data);
    return true;
  },
};
