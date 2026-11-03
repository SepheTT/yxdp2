import assert from "node:assert/strict";

import { PRODUCT_CAPABILITY_ITEM, PRODUCT_KNOWLEDGE_ITEM, MANAGEMENT_CENTER_ITEM, buildSidebarData } from "./sidebar-data";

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
  schedulerEnabled: true,
  accessProfile: "standard",
};

const viewer = buildSidebarData({ ...base, role: "viewer" });
assert.deepEqual(viewer.navGroups[0].items.map((item) => item.title), ["药师工作站", "患者病历", "智能体中心", "运行记录", "知识", "药学助手"]);
assert.equal(nestedUrls(viewer).includes("/scheduled-tasks"), false);
assert.equal(nestedUrls(viewer).includes("/platform-config"), false);

const member = buildSidebarData({ ...base, role: "member" });
assert.deepEqual(member.navGroups[0].items.map((item) => item.title), ["药师工作站", "患者病历", "智能体中心", "定时任务", "运行记录", "知识", "药学助手"]);

const admin = buildSidebarData({ ...base, role: "admin" });
assert.deepEqual(admin.navGroups.map((group) => group.title), ["导航"]);
assert.deepEqual(admin.navGroups[0].items.map((item) => item.title), ["药师工作站", "患者病历", "智能体中心", "定时任务", "运行记录", "知识", "药学助手", "用药写法词库", "管理中心"]);
assert.equal(admin.navGroups[0].items.every((item) => !("items" in item)), true);

const schedulerOff = buildSidebarData({ ...base, schedulerEnabled: false, role: "admin" });
assert.equal(nestedUrls(schedulerOff).includes("/scheduled-tasks"), false);

const chatOff = buildSidebarData({ ...base, chatEnabled: false, role: "member" });
assert.equal(nestedUrls(chatOff).includes("/chat"), false);
assert.deepEqual(chatOff.navGroups[0].items.map((item) => item.title), ["药师工作站", "患者病历", "智能体中心", "定时任务", "运行记录", "知识"]);

const chatFirst = buildSidebarData({ ...base, accessProfile: "chat_first", role: "member" });
assert.equal(chatFirst.navGroups.some((group) => group.title === "实验室"), true);
assert.equal(nestedUrls(chatFirst).includes("/writing"), false);
assert.equal(nestedUrls(chatFirst).includes("/patient-records"), false);

// The knowledge workspace owns the knowledge governance routes, so the real
// production item must carry the group matcher rather than plain URL matching.
assert.equal(PRODUCT_CAPABILITY_ITEM.activeMatch, "capability_group");
assert.equal(PRODUCT_KNOWLEDGE_ITEM.activeMatch, "knowledge_group");
assert.equal(MANAGEMENT_CENTER_ITEM.activeMatch, "management_group");
const productKnowledgeItem = admin.navGroups[0].items.find((item) => item.title === "知识");
assert.equal(productKnowledgeItem?.activeMatch, "knowledge_group");

console.log("sidebar target-state tests passed");
