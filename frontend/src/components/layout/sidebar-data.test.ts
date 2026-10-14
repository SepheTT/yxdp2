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

// UI v2：产品壳菜单改名为 新建会话/能力库/知识库/定时任务，并去掉「运行记录」。
// 这些断言锁的就是侧栏可读文案，改文案必须同步改这里（有意为之的契约）。
// 2026-09-28 变更：用户口径"把定时任务隐藏左侧栏的" —— 「定时任务」不再出现在侧栏
//（入口改到新建会话页的快捷标签），所以下面三处期望列表里去掉了它。
// 2026-10-02 变更：用户口径"把病例改成工作台，图标也要对应修改" →
//   原「病历」改名「工作台」并指向新的工作台页 /workbench；
//   同日又改："把侧边栏的工作台放到第二个吧，新建会话放在第一个" ⇒ 顺序 = 新建会话、工作台。 */
const viewer = buildSidebarData({ ...base, role: "viewer" });
assert.deepEqual(viewer.navGroups[0].items.map((item) => item.title), ["新建会话", "工作台", "能力库", "知识库"]);
assert.equal(nestedUrls(viewer).includes("/scheduled-tasks"), false);
assert.equal(nestedUrls(viewer).includes("/platform-config"), false);

const member = buildSidebarData({ ...base, role: "member" });
// 合并取舍：侧栏信息架构按本地 UI v2（用户口径 2026-09-28/10-02 确认：只留四项，
// 运行记录/定时任务移出、病历与用药写法词库收进工作台、管理中心放侧栏底部）。
// 上游 main 的期望值是 ["任务","能力","知识","病历","定时任务","运行记录",…]，与合并后的
// sidebar-data.ts（本地四项）不符，故此处维持本地口径。
assert.deepEqual(member.navGroups[0].items.map((item) => item.title), ["新建会话", "工作台", "能力库", "知识库"]);

const admin = buildSidebarData({ ...base, role: "admin" });
assert.deepEqual(admin.navGroups.map((group) => group.title), ["导航"]);
assert.deepEqual(admin.navGroups[0].items.map((item) => item.title), ["新建会话", "工作台", "能力库", "知识库"]);
assert.equal(admin.navGroups[0].items.every((item) => !("items" in item)), true);

const schedulerOff = buildSidebarData({ ...base, schedulerEnabled: false, role: "admin" });
assert.equal(nestedUrls(schedulerOff).includes("/scheduled-tasks"), false);

const chatOff = buildSidebarData({ ...base, chatEnabled: false, role: "member" });
assert.equal(nestedUrls(chatOff).includes("/chat"), false);
assert.deepEqual(chatOff.navGroups[0].items.map((item) => item.title), ["工作台", "能力库", "知识库"]);

const chatFirst = buildSidebarData({ ...base, accessProfile: "chat_first", role: "member" });
assert.equal(chatFirst.navGroups.some((group) => group.title === "实验室"), true);
assert.equal(nestedUrls(chatFirst).includes("/writing"), false);
assert.equal(nestedUrls(chatFirst).includes("/patient-records"), false);

// The knowledge workspace owns the knowledge governance routes, so the real
// production item must carry the group matcher rather than plain URL matching.
assert.equal(PRODUCT_CAPABILITY_ITEM.activeMatch, "capability_group");
assert.equal(PRODUCT_KNOWLEDGE_ITEM.activeMatch, "knowledge_group");
assert.equal(MANAGEMENT_CENTER_ITEM.activeMatch, "management_group");
const productKnowledgeItem = admin.navGroups[0].items.find((item) => item.title === "知识库");
assert.equal(productKnowledgeItem?.activeMatch, "knowledge_group");

console.log("sidebar target-state tests passed");
