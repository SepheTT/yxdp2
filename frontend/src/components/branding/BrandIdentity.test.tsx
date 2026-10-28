import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

import {
  hasInstitutionIdentity,
  InstitutionIdentity,
  ProductIdentity,
} from "./BrandIdentity";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/",
});
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", {
  value: dom.window.HTMLElement,
  configurable: true,
});
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

async function run() {
  const { cleanup, render } = await import("@testing-library/react");

  assert.equal(hasInstitutionIdentity("", "hidden", null), false);
  assert.equal(hasInstitutionIdentity("", "custom", null), false);
  assert.equal(hasInstitutionIdentity("", "default", null), true);
  assert.equal(hasInstitutionIdentity("示例医院", "hidden", null), true);
  assert.equal(hasInstitutionIdentity("", "custom", "/institution.png"), true);

  const hiddenInstitution = render(
    <InstitutionIdentity name="" mode="hidden" imageUrl={null} />,
  );
  assert.equal(hiddenInstitution.container.innerHTML, "");
  cleanup();

  const missingCustomInstitution = render(
    <InstitutionIdentity name="" mode="custom" imageUrl={null} />,
  );
  assert.equal(missingCustomInstitution.container.innerHTML, "");
  cleanup();

  const customInstitution = render(
    <InstitutionIdentity name="示例医院" mode="custom" imageUrl="/institution.png" />,
  );
  assert.ok(customInstitution.container.querySelector("img"));
  assert.equal(customInstitution.container.querySelector("img")?.getAttribute("src"), "/institution.png");
  cleanup();

  const textOnlyInstitution = render(
    <InstitutionIdentity name="示例医院" mode="hidden" imageUrl={null} />,
  );
  assert.equal(textOnlyInstitution.container.querySelector("img, svg"), null);
  assert.match(textOnlyInstitution.container.textContent ?? "", /示例医院/);
  cleanup();

  const defaultInstitution = render(
    <InstitutionIdentity name="" mode="default" imageUrl={null} />,
  );
  assert.ok(defaultInstitution.container.querySelector("svg"));
  cleanup();

  const hiddenProduct = render(
    <ProductIdentity
      appName="示例产品"
      appSubtitle="Workspace"
      mode="hidden"
      imageUrl={null}
    />,
  );
  assert.equal(hiddenProduct.container.querySelector("img, svg"), null);
  assert.match(hiddenProduct.container.textContent ?? "", /示例产品/);
  cleanup();

  const missingCustomProduct = render(
    <ProductIdentity appName="示例产品" appSubtitle="" mode="custom" imageUrl={null} />,
  );
  assert.equal(missingCustomProduct.container.querySelector("img"), null);
  assert.match(missingCustomProduct.container.textContent ?? "", /示例产品/);
  cleanup();

  const defaultProduct = render(
    <ProductIdentity appName="示例产品" appSubtitle="" mode="default" imageUrl={null} />,
  );
  // 2026-09-28：默认产品标识从「蓝底 Activity 字形（svg）」改成平台内置标识图片
  // （DEFAULT_PRODUCT_LOGO_SRC = /portal-logo.svg），所以这里断言 img + 具体 src。
  const defaultMark = defaultProduct.container.querySelector("img");
  assert.ok(defaultMark);
  assert.equal(defaultMark.getAttribute("src"), "/portal-logo.svg");
  cleanup();

  console.log("brand identity rendering tests passed");
}

void run();
