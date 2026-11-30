import assert from "node:assert/strict";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import { JSDOM } from "jsdom";

function setupBrowserCrypto(t: TestContext, url: string): Crypto {
  const dom = new JSDOM("", { url });
  const original = Object.getOwnPropertyDescriptor(globalThis, "crypto");
  Object.defineProperty(globalThis, "crypto", { configurable: true, value: dom.window.crypto });
  t.after(() => {
    delete require.cache[join(__dirname, "secure-context-polyfill.ts")];
    if (original) {
      Object.defineProperty(globalThis, "crypto", original);
    } else {
      Reflect.deleteProperty(globalThis, "crypto");
    }
    dom.window.close();
  });
  return dom.window.crypto;
}

test("installs an RFC 4122 v4 randomUUID when unavailable", (t) => {
  const browserCrypto = setupBrowserCrypto(t, "http://192.0.2.1");
  // JSDOM exposes randomUUID even on HTTP, so reproduce its absence explicitly.
  Object.defineProperty(browserCrypto, "randomUUID", { configurable: true, value: undefined });

  require("./secure-context-polyfill");

  assert.match(browserCrypto.randomUUID(), /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
});

test("preserves the native randomUUID when available", (t) => {
  const browserCrypto = setupBrowserCrypto(t, "https://example.test");
  const nativeRandomUUID = browserCrypto.randomUUID;
  assert.equal(typeof nativeRandomUUID, "function");

  require("./secure-context-polyfill");

  assert.equal(browserCrypto.randomUUID, nativeRandomUUID);
});
