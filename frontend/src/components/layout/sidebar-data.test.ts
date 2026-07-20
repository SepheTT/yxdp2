import assert from "node:assert/strict";

import { buildSidebarData } from "./sidebar-data";

function nestedTitles(data: ReturnType<typeof buildSidebarData>): string[] {
  return data.navGroups.flatMap((group) => group.items.flatMap((item) => [
    item.title,
    ...("items" in item && Array.isArray(item.items) ? item.items.map((child) => child.title) : []),
  ]));
}

function nestedUrls(data: ReturnType<typeof buildSidebarData>): string[] {
  return data.navGroups.flatMap((group) => group.items.flatMap((item) => [
    "url" in item ? item.url : undefined,
    ...("items" in item && Array.isArray(item.items) ? item.items.map((child) => child.url) : []),
  ])).filter((url): url is string => typeof url === "string");
}

const base = {
  chatEnabled: true,
  studioEnabled: true,
  marketEnabled: true,
  productShellEnabled: true,
  agentCatalogEnabled: true,
  accessProfile: "standard",
};

for (const role of ["viewer", "member", "admin"]) {
  const data = buildSidebarData({ ...base, role });
  assert.deepEqual(data.navGroups[0].items.map((item) => item.title), ["首页", "能力", "对话", "任务", "知识"]);
  assert.equal(nestedUrls(data).includes("/my-skills"), true);
  assert.equal(nestedUrls(data).includes("/agents"), false);
  assert.equal(nestedUrls(data).includes("/writing"), false);
  assert.equal(nestedTitles(data).includes(role === "viewer" ? "可用能力" : "我的能力"), true);
}

const viewer = buildSidebarData({ ...base, role: "viewer" });
assert.equal(nestedTitles(viewer).includes("能力广场"), false);
assert.equal(nestedTitles(viewer).includes("创建能力"), false);

const member = buildSidebarData({ ...base, role: "member" });
assert.equal(nestedUrls(member).includes("/my-skills?presentation=agent"), true);
assert.equal(nestedUrls(member).includes("/my-skills?presentation=skill"), true);
assert.equal(nestedUrls(member).includes("/market"), true);
assert.equal(nestedUrls(member).includes("/skill-studio/ai-create?returnTo=%2Fmy-skills"), true);

const noAgentCatalog = buildSidebarData({ ...base, agentCatalogEnabled: false, role: "member" });
assert.equal(nestedTitles(noAgentCatalog).includes("智能体"), false);
assert.equal(nestedTitles(noAgentCatalog).includes("技能"), true);
assert.equal(nestedUrls(noAgentCatalog).includes("/my-skills"), true);

const flagsOff = buildSidebarData({ ...base, studioEnabled: false, marketEnabled: false, role: "member" });
assert.equal(nestedTitles(flagsOff).includes("能力广场"), false);
assert.equal(nestedTitles(flagsOff).includes("创建能力"), false);

const admin = buildSidebarData({ ...base, role: "admin" });
assert.deepEqual(admin.navGroups.map((group) => group.title), ["导航", "管理"]);
for (const title of ["管理首页", "人员与权限", "能力治理与发布", "知识与规则", "平台与集成", "运维与审计"]) {
  assert.equal(nestedTitles(admin).includes(title), true, `missing ${title}`);
}

const chatFirst = buildSidebarData({ ...base, accessProfile: "chat_first", role: "member" });
assert.equal(chatFirst.navGroups.some((group) => group.title === "实验室"), true);
assert.equal(nestedUrls(chatFirst).includes("/writing"), false);

console.log("sidebar target-state tests passed");
