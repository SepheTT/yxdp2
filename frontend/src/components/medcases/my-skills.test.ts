import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import { loadMySkills } from "./my-skills";

test("病案任务筛选可运行智能体时仍检查全部页面", async (t) => {
  const dom = new JSDOM("", { url: "http://127.0.0.1/" });
  const previousWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const previousStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
  Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
  t.after(() => {
    if (previousWindow) Object.defineProperty(globalThis, "window", previousWindow);
    else Reflect.deleteProperty(globalThis, "window");
    if (previousStorage) Object.defineProperty(globalThis, "localStorage", previousStorage);
    else Reflect.deleteProperty(globalThis, "localStorage");
    dom.window.close();
  });

  const draft = {
    skill_id: "draft",
    display: { name: "仅有草稿" },
    availability: { can_launch: false },
    resolved_version_id: null,
  };
  const published = {
    skill_id: "published",
    display: { name: "已有发布版本" },
    availability: { can_launch: true },
    resolved_version_id: "published-version",
    lifecycle: { has_unpublished_changes: true },
  };
  const missingVersion = { ...published, skill_id: "missing", resolved_version_id: null };
  const requestedPages: number[] = [];
  let secondPage = [published, missingVersion];
  t.mock.method(globalThis, "fetch", async (url: string) => {
    const page = Number(new URL(url, "http://127.0.0.1/").searchParams.get("page"));
    requestedPages.push(page);
    assert.ok(page === 1 || page === 2);
    return Response.json({
      success: true,
      data: { items: page === 1 ? [draft] : secondPage, total: 1 + secondPage.length },
    });
  });

  assert.deepEqual((await loadMySkills({ runnableOnly: true })).map(({ skill_id }) => skill_id), ["published"]);
  assert.deepEqual(requestedPages.splice(0), [1, 2]);

  assert.deepEqual((await loadMySkills()).map(({ skill_id }) => skill_id), ["draft", "published", "missing"]);
  assert.deepEqual(requestedPages.splice(0), [1, 2]);

  secondPage = [missingVersion];
  assert.deepEqual(await loadMySkills({ runnableOnly: true }), []);
  assert.deepEqual(requestedPages, [1, 2]);
});
