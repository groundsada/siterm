import { Background, Controls, Handle, Panel, Position, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { createRoot } from "react-dom/client";
import { downloadDrawio, PALETTE } from "./drawio.js";
import "./topology.css";

const KINDS = { cloud: "WAN peer", site: "Site", switch: "Switch", server: "Server", lan: "LAN" };
// Same 16x16 glyphs the Archify viewer drew, so node kinds stay recognisable.
const SIGILS = {
  cloud: <path d="M4.3 12.5h7.3a2.4 2.4 0 0 0 .2-4.8 4 4 0 0 0-7.5-1.3A3.1 3.1 0 0 0 4.3 12.5Z" />,
  switch: (
    <>
      <path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" />
      <circle cx="5" cy="4.5" r="1" className="fill" />
      <circle cx="10.5" cy="8" r="1" className="fill" />
      <circle cx="7" cy="11.5" r="1" className="fill" />
    </>
  ),
  server: <path d="M6 3 3 8l3 5M10 3l3 5-3 5" />,
  lan: (
    <>
      <rect x="2.5" y="5" width="8.5" height="8" rx="1.5" />
      <path d="M8 2.5h5.5V8M13.5 2.5 7.5 8.5" />
    </>
  ),
};

function Sigil({ type, className }) {
  return (
    SIGILS[type] && (
      <svg className={className || "siterm-sigil"} viewBox="0 0 16 16" aria-hidden="true" style={{ color: (PALETTE[type] || PALETTE.lan)[0] }}>
        {SIGILS[type]}
      </svg>
    )
  );
}

function DeviceNode({ data }) {
  const [stroke, fill] = PALETTE[data.type] || PALETTE.lan;
  return (
    <div className="siterm-node" style={{ width: data.w, height: data.h, background: fill, borderColor: data.mark ? data.mark.color : stroke, borderWidth: data.mark ? 3 : 1.5 }}>
      <Sigil type={data.type} />
      <Handle type="target" position={Position.Top} isConnectable={false} className="siterm-handle" />
      <div className="siterm-label">{data.label}</div>
      <div className="siterm-sub">{data.sublabel}</div>
      {data.mark && <span className="siterm-dot" style={{ background: data.mark.color }} title={data.mark.title} />}
      <Handle type="source" position={Position.Bottom} isConnectable={false} className="siterm-handle" />
    </div>
  );
}

// The layout already routed every link in flow coordinates, so the edge draws those paths instead of a React Flow bezier.
function LinkEdge({ data }) {
  return (
    <g>
      {data.lines.map((line, i) => (
        <path key={i} d={line.d} fill="none" stroke={line.color} strokeWidth={line.width} strokeDasharray={line.dash || undefined} strokeLinecap="round" opacity={line.off ? 0.22 : 1}>
          <title>{line.title}</title>
        </path>
      ))}
      {data.rings.map((ring, i) => (
        <ellipse key={i} cx={ring.cx} cy={ring.cy} rx={ring.rx} ry={ring.ry} fill="#fff" stroke="#64748b">
          <title>{ring.title}</title>
        </ellipse>
      ))}
    </g>
  );
}

const nodeTypes = { device: DeviceNode };
const edgeTypes = { link: LinkEdge };

function Item({ item }) {
  if (typeof item === "string") return <li>{item}</li>;
  return (
    <li>
      {item.ring && <span className="siterm-ring" />}
      {item.dot && <span className="siterm-dot" style={{ background: item.color }} />}
      {item.width && <span className="siterm-swatch" style={{ borderTopColor: item.color, borderTopWidth: item.width + 1, borderTopStyle: item.dash ? "dashed" : "solid" }} />}
      {item.text}
    </li>
  );
}

function Topology({ diagram }) {
  // Frame the canvas to the drawing (not the whole viewport) so small sites do not float in empty space.
  const bottom = Math.max(...diagram.nodes.map((node) => node.pos[1] + node.size[1]));
  const height = Math.min(Math.max(bottom + 100, 360), Math.round(window.innerHeight * 0.7));
  const cards = diagram.cards.length ? [...diagram.cards, { dot: "#64748b", title: `Nodes (${diagram.nodes.length})`, items: diagram.nodes.map((node) => `${node.label} - ${node.sublabel}`) }] : [];
  const marks = Object.fromEntries(diagram.marks.map((mark) => [mark.id, mark]));
  const nodes = diagram.nodes.map((node) => ({
    id: node.id,
    type: "device",
    position: { x: node.pos[0], y: node.pos[1] },
    width: node.size[0],
    height: node.size[1],
    data: { ...node, w: node.size[0], h: node.size[1], mark: marks[node.id] },
  }));
  const edges = diagram.edges.map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, type: "link", data: edge }));
  return (
    <div>
      <div className="siterm-head">
        <strong>{diagram.title}</strong>
        <small>{diagram.subtitle}</small>
      </div>
      <div className="siterm-flow" style={{ height }}>
        {/* Links are routed in absolute coordinates, so nodes stay put. */}
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} minZoom={0.1} fitView>
          <Background color="#e2e7ec" gap={20} size={1.5} />
          <Controls showInteractive={false} position="bottom-right" />
          <Panel position="bottom-left" className="siterm-kinds">
            {Object.keys(KINDS)
              .filter((kind) => diagram.nodes.some((node) => node.type === kind))
              .map((kind) => (
                <span key={kind}>
                  <Sigil type={kind} className="siterm-sigil siterm-sigil-inline" /> {KINDS[kind]} {diagram.nodes.filter((node) => node.type === kind).length}
                </span>
              ))}
          </Panel>
          <Panel position="top-right">
            <button type="button" className="siterm-export" onClick={() => downloadDrawio(diagram)}>
              Export draw.io
            </button>
          </Panel>
        </ReactFlow>
      </div>
      <div className="siterm-cards">
        {cards.map((card) => (
          <div className="siterm-card" key={card.title}>
            <h6>
              <span className="siterm-dot" style={{ background: card.dot, display: "inline-block" }} /> {card.title}
            </h6>
            <ul>
              {card.items.map((item, i) => (
                <Item key={i} item={item} />
              ))}
            </ul>
          </div>
        ))}
      </div>
    </div>
  );
}

const roots = new WeakMap();
let renders = 0;

// render(el, diagram) draws the diagram JSON from /topo/graph into el; clear(el) removes it.
window.SiteRMTopology = {
  render(el, diagram) {
    if (!roots.has(el)) roots.set(el, createRoot(el));
    // A new key remounts the flow so fitView frames each new diagram.
    roots.get(el).render(<Topology key={renders++} diagram={diagram} />);
  },
  clear(el) {
    roots.get(el)?.unmount();
    roots.delete(el);
  },
};
