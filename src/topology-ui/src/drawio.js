// draw.io export: plain mxfile XML (uncompressed, which diagrams.net opens directly) built from the diagram JSON.
// [stroke, fill] per node type; fills are the translucent tints of the strokes flattened onto white.
export const PALETTE = {
  cloud: ["#d97706", "#fef3d8"],
  site: ["#0891b2", "#def8fc"],
  switch: ["#ea580c", "#feefe2"],
  server: ["#059669", "#daf7ed"],
  lan: ["#94a3b8", "#eceef2"],
};

const esc = (value) =>
  String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/\n/g, "&#xa;");
const num = (value) => Math.round(value * 10) / 10;
const clamp = (value) => Math.min(1, Math.max(0, num(value)));

function cell(id, value, style, kind, geometry) {
  return `<mxCell id="${esc(id)}" value="${esc(value)}" style="${esc(style)}" ${kind} parent="1">${geometry}</mxCell>`;
}

export function toDrawio(diagram) {
  const marks = new Map(diagram.marks.map((mark) => [mark.id, mark]));
  const byId = new Map(diagram.nodes.map((node) => [node.id, node]));
  const cells = [];
  for (const node of diagram.nodes) {
    const [stroke, fill] = PALETTE[node.type] || PALETTE.lan;
    const mark = marks.get(node.id);
    const style = `rounded=1;whiteSpace=wrap;html=0;fontSize=12;fillColor=${fill};strokeColor=${mark ? mark.color : stroke};strokeWidth=${mark ? 3 : 1};`;
    const [x, y] = node.pos;
    const [w, h] = node.size;
    cells.push(
      cell(
        node.id,
        `${node.label}\n${node.sublabel}`,
        style,
        'vertex="1"',
        `<mxGeometry x="${num(x)}" y="${num(y)}" width="${w}" height="${h}" as="geometry"/>`,
      ),
    );
  }
  for (const edge of diagram.edges) {
    const upper = byId.get(edge.source);
    const lower = byId.get(edge.target);
    edge.lines.forEach((line, idx) => {
      const first = line.points[0];
      const last = line.points[line.points.length - 1];
      // Exit/entry constraints pin each end where the link was routed, so bundled links stay side by side.
      let style = `endArrow=none;html=0;strokeColor=${line.color};strokeWidth=${line.width};`;
      style += `exitX=${clamp((first[0] - upper.pos[0]) / upper.size[0])};exitY=${clamp((first[1] - upper.pos[1]) / upper.size[1])};exitPerimeter=0;`;
      style += `entryX=${clamp((last[0] - lower.pos[0]) / lower.size[0])};entryY=${clamp((last[1] - lower.pos[1]) / lower.size[1])};entryPerimeter=0;`;
      if (line.dash) style += `dashed=1;dashPattern=${line.dash};`;
      if (line.off) style += "opacity=22;";
      const via = line.points
        .slice(1, -1)
        .map((p) => `<mxPoint x="${num(p[0])}" y="${num(p[1])}"/>`)
        .join("");
      const geometry = `<mxGeometry relative="1" as="geometry">${via ? `<Array as="points">${via}</Array>` : ""}</mxGeometry>`;
      cells.push(
        `<mxCell id="${esc(`${edge.id}_${idx}`)}" value="" tooltip="${esc(line.title)}" style="${esc(style)}" edge="1" parent="1" source="${esc(edge.source)}" target="${esc(edge.target)}">${geometry}</mxCell>`,
      );
    });
    edge.rings.forEach((ring, idx) => {
      const geometry = `<mxGeometry x="${num(ring.cx - ring.rx)}" y="${num(ring.cy - ring.ry)}" width="${num(ring.rx * 2)}" height="${num(ring.ry * 2)}" as="geometry"/>`;
      cells.push(
        cell(
          `${edge.id}_ring${idx}`,
          "",
          "ellipse;fillColor=none;strokeColor=#64748b;html=0;",
          'vertex="1"',
          geometry,
        ),
      );
    });
  }
  const name = esc(diagram.title);
  return `<mxfile host="siterm"><diagram id="topology" name="${name}"><mxGraphModel grid="1" gridSize="10" page="0"><root><mxCell id="0"/><mxCell id="1" parent="0"/>${cells.join("")}</root></mxGraphModel></diagram></mxfile>`;
}

export function downloadDrawio(diagram) {
  const url = URL.createObjectURL(
    new Blob([toDrawio(diagram)], { type: "application/vnd.jgraph.mxfile" }),
  );
  const link = Object.assign(document.createElement("a"), {
    href: url,
    download: `${diagram.title.replace(/[^\w.-]+/g, "_")}.drawio`,
  });
  link.click();
  URL.revokeObjectURL(url);
}
