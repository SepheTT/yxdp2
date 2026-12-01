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
    lifecycle: { has_unpublished_changes: true, runnable_version_label: "v2" },
    updated_at: "2026-11-30T00:00:00Z",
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

  const runnable = await loadMySkills({ runnableOnly: true });
  assert.deepEqual(runnable.map(({ skill_id }) => skill_id), ["published"]);
  assert.equal(runnable[0].version_label, "v2");
  assert.equal(runnable[0].updated_at, "2026-11-30T00:00:00Z");
  assert.deepEqual(requestedPages.splice(0), [1, 2]);

  assert.deepEqual((await loadMySkills()).map(({ skill_id }) => skill_id), ["draft", "published", "missing"]);
  assert.deepEqual(requestedPages.splice(0), [1, 2]);

  secondPage = [missingVersion];
  assert.deepEqual(await loadMySkills({ runnableOnly: true }), []);
  assert.deepEqual(requestedPages, [1, 2]);
});

test("同名智能体附版本与更新时间区分，不同名的不加说明", async () => {
  const { duplicateNameDetail } = await import("./my-skills");
  const options = [
    { skill_id: "a1", skill_name: "住院PPI用药点评", version_label: "v3", updated_at: "2026-11-30T02:00:00Z" },
    { skill_id: "a2", skill_name: "住院PPI用药点评", version_label: null, updated_at: null },
    { skill_id: "b1", skill_name: "出院带药" },
  ];
  const detail = duplicateNameDetail(options);
  assert.match(detail(options[0]), /^版本 v3 · 更新于 /);
  assert.equal(detail(options[1]), "编号 a2");
  assert.equal(detail(options[2]), "");
});

test("版本标签只显示 vN，不露作者写的内部标签", async () => {
  const { versionLabel } = await import("./my-skills");
  assert.equal(versionLabel(4, "authoring-revise"), "v4");
  assert.equal(versionLabel(null, "authoring-revise"), null);
  assert.equal(versionLabel(undefined, "package-2026-11-29"), null);
  assert.equal(versionLabel(null, "3"), "v3");
  assert.equal(versionLabel(null, "V2"), "v2");
});
