/**
 * The advanced canvas inside the authoring candidate's review frame.
 * Run with: npx tsx "src/components/skill-editor/workflow-mode/v2/WorkflowV2CanvasEmbedded.dom.test.tsx"
 *
 * The failure this pins is the one that survived the previous round: a freshly
 * generated three-step flow opened its 高级画布 on a blank area, with the steps
 * laid out below and to the right of what the user could see.
 *
 * Two independent causes, both checked here:
 *
 * 1. Height. The shared canvas floored itself at `min-h-[32rem]` and its single
 *    grid row was sized by its tallest child — the step library, whose content
 *    runs past 800px. In a frame that clips at 32rem the graph panel therefore
 *    became ~800px tall, and `fitView` centred the flow inside a box whose
 *    lower half was cut off. Matching the two 32rem numbers by hand did not fix
 *    it, which is why this test asserts the *mechanism* on the rendered tree
 *    (no floor between the frame and React Flow, a `1fr` row that content
 *    cannot inflate) rather than comparing two numbers.
 *
 * 2. Width. `fitView` clamps at `minZoom`, and React Flow's default of 0.5 is
 *    too high for a flow ~850px wide in a review column: the "fit" left the
 *    last step outside the frame. The geometry case below runs React Flow's own
 *    documented fit formula over the shipped `WORKFLOW_V2_FIT_VIEW` and the
 *    real generated layout, and its negative control shows the default would
 *    still leave a step outside.
 *
 * jsdom has no layout engine, so pixel truth in a real browser stays Codex's
 * pass; what is proved here is the contract that makes it come out right.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

import { displayNodePositions, type WorkflowV2Definition } from "./workflow-v2-definition";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  DOMMatrixReadOnly: class { constructor(_t?: string) {} m22 = 1 },
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  requestAnimationFrame: (callback: FrameRequestCallback) => dom.window.setTimeout(() => callback(0), 0),
  cancelAnimationFrame: (handle: number) => dom.window.clearTimeout(handle),
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  localStorage: { getItem: () => null, setItem: () => undefined, removeItem: () => undefined },
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const { act } = React;
type ReactRoot = { render(node: React.ReactNode): void; unmount(): void };
const { createRoot } = require("react-dom/client") as {
  createRoot(container: Element | DocumentFragment): ReactRoot;
};

const { WorkflowV2Canvas, WORKFLOW_V2_FIT_VIEW, WORKFLOW_V2_NODE_WIDTH } = require("./WorkflowV2Canvas") as
  typeof import("./WorkflowV2Canvas");
const CATALOG = require("./__fixtures__/workflow-v2-catalog.json");
const { buildCatalogIndex } = require("./workflow-v2-definition") as
  typeof import("./workflow-v2-definition");

/** Exactly what the reported model output produces: three steps, two edges. */
const FRESH_CANDIDATE: WorkflowV2Definition = {
  format: "general_workflow_v2",
  schema_version: 1,
  frozen_dependencies: null,
  nodes: [
    {
      id: "start_1", type: "start_input", node_version: 1, label: "开始",
      position: { x: 120, y: 120 },
      config: { fields: [{ key: "question", label: "用户问题", type: "text", required: true, description: "" }] },
      error_policy: { mode: "stop", max_attempts: 1 },
    },
    {
      id: "gen_2", type: "llm", node_version: 1, label: "生成回答",
      position: { x: 440, y: 120 },
      config: {
        prompt_template: "回答 {{q}}",
        inputs: { q: { scope: "node", node_id: "start_1", output_key: "question", path: [] } },
        output: { mode: "text", json_schema: null },
        generation: { temperature: 0.2, max_tokens: 1024 },
      },
      error_policy: { mode: "stop", max_attempts: 1 },
    },
    {
      id: "out_3", type: "output", node_version: 1, label: "输出",
      position: { x: 760, y: 120 },
      config: {
        fields: [{
          key: "answer", label: "回答", primary: true, nullable: false,
          value_ref: { scope: "node", node_id: "gen_2", output_key: "text", path: [] },
        }],
      },
      error_policy: { mode: "stop", max_attempts: 1 },
    },
  ],
  edges: [
    { id: "e1", source: "start_1", source_port: "default", target: "gen_2", target_port: "control" },
    { id: "e2", source: "gen_2", source_port: "default", target: "out_3", target_port: "control" },
  ],
};

const catalog = buildCatalogIndex(CATALOG);

let container: HTMLElement;
let root: ReactRoot;

/** The candidate's review frame: a definite height that clips. */
function mount(props: { embedded?: boolean } = {}) {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root.render(React.createElement(
      "div",
      { "data-testid": "host-frame", className: "h-[32rem] overflow-hidden rounded-md border" },
      React.createElement(WorkflowV2Canvas, {
        definition: FRESH_CANDIDATE,
        catalog,
        selectedNodeId: null,
        onSelectNode: () => undefined,
        onChange: () => undefined,
        ...props,
      }),
    ));
  });
}

function cleanup() {
  act(() => { root.unmount(); });
  container.remove();
}

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  cleanup();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

// -- 1. nothing between the frame and React Flow may set its own height ------

test("embedded: no element between the clipping frame and the graph carries a height floor", () => {
  mount({ embedded: true });

  const frame = container.querySelector('[data-testid="host-frame"]') as HTMLElement;
  const canvasRoot = container.querySelector('[data-testid="workflow-v2-canvas-root"]') as HTMLElement;
  const panel = container.querySelector('[data-testid="workflow-v2-canvas-panel"]') as HTMLElement;
  assert.ok(frame && canvasRoot && panel, "the embedded canvas renders its frame, root and graph panel");
  assert.equal(canvasRoot.dataset.canvasFrame, "embedded");

  // Walk the real rendered chain, not the source file.
  for (let node: HTMLElement | null = panel; node && node !== frame; node = node.parentElement) {
    assert.equal(
      /min-h-\[[^\]]+\]/.test(node.className),
      false,
      `a floor on ${node.dataset.testid ?? node.tagName} can make the graph taller than the frame it lives in`,
    );
    assert.match(node.className, /\bmin-h-0\b/, "every level has to be allowed to shrink to the frame");
  }

  // The row itself must not be sized by its content.
  assert.match(canvasRoot.className, /grid-rows-\[minmax\(0,1fr\)\]/);
  assert.match(canvasRoot.className, /\bh-full\b/);
  assert.match(canvasRoot.className, /\boverflow-hidden\b/);
  assert.match(panel.className, /\bh-full\b/);
});

test("embedded: the step library is not rendered, so its content cannot size the row", () => {
  mount({ embedded: true });
  assert.equal(
    container.querySelector('aside[aria-label="节点库"]'),
    null,
    "the review frame is too narrow to hold the library and a usable graph, and has no inspector to configure what the library adds",
  );
  assert.equal(
    /lg:grid-cols-/.test(
      (container.querySelector('[data-testid="workflow-v2-canvas-root"]') as HTMLElement).className,
    ),
    false,
    "a viewport-width media query is what put a 16rem column inside a 540px panel",
  );
});

test("page-hosted: the same component keeps its library and its floor", () => {
  mount();

  const canvasRoot = container.querySelector('[data-testid="workflow-v2-canvas-root"]') as HTMLElement;
  const panel = container.querySelector('[data-testid="workflow-v2-canvas-panel"]') as HTMLElement;
  assert.equal(canvasRoot.dataset.canvasFrame, "page");
  assert.ok(container.querySelector('aside[aria-label="节点库"]'), "the editor still adds steps from the library");
  // The editor and the iteration dialog host it with a `min-height` only, so a
  // percentage height there resolves to content: without the floor the canvas
  // would collapse whenever the library is hidden.
  assert.match(canvasRoot.className, /min-h-\[32rem\]/);
  assert.match(panel.className, /min-h-\[32rem\]/);
  assert.match(canvasRoot.className, /lg:grid-cols-\[16rem_minmax\(0,1fr\)\]/);
});

// -- 2. a step card has a real upper bound, not just a floor ------------------

test("every step card carries the width bound the fit arithmetic relies on", () => {
  mount({ embedded: true });

  const cards = [...container.querySelectorAll('[data-testid="workflow-v2-node-card"]')] as HTMLElement[];
  assert.equal(cards.length, FRESH_CANDIDATE.nodes.length, "each step draws a card");
  for (const card of cards) {
    const style = dom.window.getComputedStyle(card);
    // Read back off the element, so this is the constraint the browser will
    // apply — not a class name that happens to look like a width.
    assert.equal(style.maxWidth, `${WORKFLOW_V2_NODE_WIDTH.max}px`, "a card without an upper bound grows to its text");
    assert.equal(style.minWidth, `${WORKFLOW_V2_NODE_WIDTH.min}px`);
    assert.ok(
      WORKFLOW_V2_NODE_WIDTH.max >= WORKFLOW_V2_NODE_WIDTH.min,
      "the bound has to leave the card its designed width",
    );
  }
  // `truncate` on the label and the description only truncates against a bound;
  // unbounded, the description is what made a card 506px wide.
  assert.ok(
    cards[0].querySelector(".truncate"),
    "the card still relies on truncation for long step names",
  );
});

// -- 3. the first fit lands inside the frame ---------------------------------

/**
 * React Flow's documented `fitView`, over the parameters this canvas ships.
 *
 * Returns each node's rectangle in frame coordinates, so "is the step visible"
 * is answered with the same arithmetic the library uses rather than by opinion.
 */
function fitNodeRects(
  frame: { width: number; height: number },
  nodes: Array<{ id: string; x: number; y: number; width: number; height: number }>,
  options: { padding: number; minZoom: number; maxZoom?: number },
) {
  const left = Math.min(...nodes.map((node) => node.x));
  const top = Math.min(...nodes.map((node) => node.y));
  const right = Math.max(...nodes.map((node) => node.x + node.width));
  const bottom = Math.max(...nodes.map((node) => node.y + node.height));
  const bounds = { x: left, y: top, width: right - left, height: bottom - top };

  const xZoom = frame.width / (bounds.width * (1 + options.padding));
  const yZoom = frame.height / (bounds.height * (1 + options.padding));
  const zoom = Math.min(
    Math.max(Math.min(xZoom, yZoom), options.minZoom),
    options.maxZoom ?? 2,
  );
  const offsetX = frame.width / 2 - (bounds.x + bounds.width / 2) * zoom;
  const offsetY = frame.height / 2 - (bounds.y + bounds.height / 2) * zoom;

  return nodes.map((node) => ({
    id: node.id,
    left: node.x * zoom + offsetX,
    top: node.y * zoom + offsetY,
    right: (node.x + node.width) * zoom + offsetX,
    bottom: (node.y + node.height) * zoom + offsetY,
  }));
}

/**
 * The widest a step card may be, read from the constraint the card itself
 * carries — the case above proves the rendered element really enforces it.
 *
 * A previous version of this test used the card's `min-w-[13rem]` as if it were
 * the card's width. It is a floor: a React Flow node shrinks to fit, and the
 * step descriptions pushed real cards to 506px, so every fit computed from
 * 208px was describing a graph that did not exist. The bounding box has to be
 * built from the upper bound, which is the only number the layout guarantees.
 */
const NODE_BOX = { width: WORKFLOW_V2_NODE_WIDTH.max, height: 80 };

function laidOutNodes(definition: WorkflowV2Definition) {
  const positions = displayNodePositions(definition);
  return definition.nodes.map((node) => {
    const point = positions.get(node.id) ?? node.position;
    return { id: node.id, x: point.x, y: point.y, ...NODE_BOX };
  });
}

function outside(
  rects: ReturnType<typeof fitNodeRects>,
  frame: { width: number; height: number },
): string[] {
  return rects
    .filter((rect) => rect.left < 0 || rect.top < 0 || rect.right > frame.width || rect.bottom > frame.height)
    .map((rect) => rect.id);
}

test("embedded: the first fit puts every step and both connections inside the frame", () => {
  mount({ embedded: true });

  const nodes = laidOutNodes(FRESH_CANDIDATE);
  // The review column at 1280x800 once the 16rem library is gone, and the same
  // frame at 1440. Height is the frame's own 32rem.
  for (const frame of [{ width: 540, height: 512 }, { width: 620, height: 512 }]) {
    const rects = fitNodeRects(frame, nodes, {
      padding: WORKFLOW_V2_FIT_VIEW.fitViewOptions.padding,
      minZoom: WORKFLOW_V2_FIT_VIEW.minZoom,
    });
    assert.deepEqual(outside(rects, frame), [], `steps hang outside a ${frame.width}px frame`);
    // Both connections are drawn between those rectangles, so an edge can only
    // be off-frame if one of its endpoints is.
    for (const edge of FRESH_CANDIDATE.edges) {
      assert.ok(rects.some((rect) => rect.id === edge.source), "the edge's source step is placed");
      assert.ok(rects.some((rect) => rect.id === edge.target), "the edge's target step is placed");
    }
  }
});

test("the zoom floor is load-bearing: React Flow's default would still crop the flow", () => {
  const nodes = laidOutNodes(FRESH_CANDIDATE);
  // What the user actually had: the library kept 16rem of the review column and
  // React Flow's own `minZoom` of 0.5 refused to zoom out far enough to fit.
  const cropped = { width: 272, height: 512 };
  const withLibraryDefaults = fitNodeRects(cropped, nodes, { padding: 0.1, minZoom: 0.5 });
  assert.notDeepEqual(
    outside(withLibraryDefaults, cropped),
    [],
    "this control must reproduce the reported crop, otherwise the case below proves nothing",
  );

  const shipped = fitNodeRects(cropped, nodes, {
    padding: WORKFLOW_V2_FIT_VIEW.fitViewOptions.padding,
    minZoom: WORKFLOW_V2_FIT_VIEW.minZoom,
  });
  assert.deepEqual(
    outside(shipped, cropped),
    [],
    "even in the old cropped strip the shipped floor lets fitView actually fit",
  );
});

test("a flow whose steps were all persisted at one point fits too", () => {
  const allZero: WorkflowV2Definition = {
    ...FRESH_CANDIDATE,
    nodes: FRESH_CANDIDATE.nodes.map((node) => ({ ...node, position: { x: 0, y: 0 } })),
  };
  const frame = { width: 540, height: 512 };
  const rects = fitNodeRects(frame, laidOutNodes(allZero), {
    padding: WORKFLOW_V2_FIT_VIEW.fitViewOptions.padding,
    minZoom: WORKFLOW_V2_FIT_VIEW.minZoom,
  });
  assert.equal(rects.length, 3);
  assert.deepEqual(outside(rects, frame), [], "the display fallback has to land inside the frame as well");
  const points = new Set(rects.map((rect) => `${Math.round(rect.left)}:${Math.round(rect.top)}`));
  assert.equal(points.size, 3, "and it must not stack them back onto one point");
});

console.log(`WorkflowV2Canvas embedded: ${passed} passed`);
