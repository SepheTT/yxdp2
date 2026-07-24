import assert from "node:assert/strict";
import { JSDOM } from "jsdom";

import {
  getPageScrollContainer,
  getPageScrollTop,
  scrollPageTo,
} from "./page-scroll";

const dom = new JSDOM("<!doctype html><html><body><div data-page-scroll-container></div></body></html>");
const previousWindow = globalThis.window;
const previousDocument = globalThis.document;

Object.defineProperty(globalThis, "window", {
  configurable: true,
  value: dom.window,
});
Object.defineProperty(globalThis, "document", {
  configurable: true,
  value: dom.window.document,
});

try {
  const container = getPageScrollContainer();
  assert.ok(container);

  container.scrollTop = 412;
  assert.equal(getPageScrollTop(), 412);

  let received: ScrollToOptions | undefined;
  container.scrollTo = (options?: ScrollToOptions | number, y?: number) => {
    if (typeof options === "number") {
      received = { left: options, top: y };
      return;
    }
    received = options;
  };

  scrollPageTo({ top: 0, behavior: "smooth" });
  assert.deepEqual(received, { top: 0, behavior: "smooth" });
} finally {
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: previousWindow,
  });
  Object.defineProperty(globalThis, "document", {
    configurable: true,
    value: previousDocument,
  });
  dom.window.close();
}

console.log("page scroll tests: ok");
