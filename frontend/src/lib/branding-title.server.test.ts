import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { DEFAULT_PLATFORM_APP_NAME } from "./branding-defaults";
import { readPlatformTitle } from "./branding-title.server";

const existingBase = process.env.API_INTERNAL_URL;
const existingFetch = globalThis.fetch;

afterEach(() => {
  if (existingBase === undefined) delete process.env.API_INTERNAL_URL;
  else process.env.API_INTERNAL_URL = existingBase;
  globalThis.fetch = existingFetch;
});

test("the title uses the runtime internal URL and the public branding name", async () => {
  process.env.API_INTERNAL_URL = "http://127.0.0.1:1/api/v1/";
  globalThis.fetch = async (input, init) => {
    assert.equal(input, "http://127.0.0.1:1/api/v1/branding");
    assert.equal(init?.cache, "no-store");
    assert.equal(init?.headers, undefined);
    return Response.json({ success: true, data: { app_name: " 合成品牌 ", product_logo_url: "/api/v1/branding/product-logo" } });
  };
  assert.equal(await readPlatformTitle(), "合成品牌");
});

test("missing URL, unavailable API, and unusable name use the shared default", async () => {
  delete process.env.API_INTERNAL_URL;
  let requested = 0;
  globalThis.fetch = async () => {
    requested += 1;
    return new Response(null, { status: 503 });
  };
  assert.equal(await readPlatformTitle(), DEFAULT_PLATFORM_APP_NAME);
  assert.equal(requested, 0);
  process.env.API_INTERNAL_URL = "http://127.0.0.1:1/api/v1";
  assert.equal(await readPlatformTitle(), DEFAULT_PLATFORM_APP_NAME);
  assert.equal(requested, 1);
  globalThis.fetch = async () => Response.json({ success: true, data: { app_name: " " } });
  assert.equal(await readPlatformTitle(), DEFAULT_PLATFORM_APP_NAME);
});

test("a stalled branding request aborts and uses the shared default", async () => {
  process.env.API_INTERNAL_URL = "http://127.0.0.1:1/api/v1";
  let aborted = false;
  globalThis.fetch = async (_input, init) => new Promise((_resolve, reject) => {
    const guard = setTimeout(() => reject(new Error("missed branding deadline")), 2000);
    init?.signal?.addEventListener("abort", () => {
      clearTimeout(guard);
      aborted = true;
      reject(init.signal?.reason);
    }, { once: true });
  });
  assert.equal(await readPlatformTitle(), DEFAULT_PLATFORM_APP_NAME);
  assert.equal(aborted, true);
});
