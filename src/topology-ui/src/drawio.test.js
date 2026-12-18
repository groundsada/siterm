import assert from "node:assert/strict";
import test from "node:test";
import { toDrawio } from "./drawio.js";

const diagram = {
  title: "T0 <topology>",
  nodes: [
    {
      id: "switch0",
      type: "switch",
      label: "sw0",
      sublabel: "1 link",
      pos: [60, 100],
      size: [140, 60],
    },
    {
      id: "server0",
      type: "server",
      label: "host&0",
      sublabel: "1 link",
      pos: [60, 300],
      size: [140, 60],
    },
  ],
  marks: [{ id: "server0", color: "#d03b3b" }],
  edges: [
    {
      id: "e0",
      source: "switch0",
      target: "server0",
      lines: [
        {
          points: [
            [90, 160],
            [90, 230],
            [120, 230],
            [120, 300],
          ],
          color: "#2a78d6",
          width: 2.2,
          dash: "4 3",
          title: "Eth1 <-> eth0",
          off: true,
        },
      ],
      rings: [{ cx: 90, cy: 168, rx: 3.5, ry: 3.5 }],
    },
  ],
};

test("draw.io export has escaped cells, pinned link ends and waypoints", () => {
  const xml = toDrawio(diagram);
  assert.match(xml, /name="T0 &lt;topology&gt;"/);
  assert.match(xml, /value="host&amp;0&#xa;1 link"/);
  assert.match(xml, /strokeColor=#d03b3b;strokeWidth=3/);
  assert.match(xml, /exitX=0\.2;exitY=1;.*entryX=0\.4;entryY=0;/);
  assert.match(xml, /dashed=1;dashPattern=4 3;opacity=22;/);
  assert.match(
    xml,
    /<Array as="points"><mxPoint x="90" y="230"\/><mxPoint x="120" y="230"\/><\/Array>/,
  );
  assert.match(xml, /source="switch0" target="server0"/);
  assert.equal((xml.match(/<mxCell /g) || []).length, 2 + 2 + 1 + 1);
});
