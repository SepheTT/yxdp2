import assert from "node:assert/strict";

import { buildHomeCapabilityLinks, describeHomeCapabilityLinks } from "./home-capability-links";

const allFlags = { chat: true, skill_market: true, skill_studio: true };
const viewer = buildHomeCapabilityLinks("viewer", allFlags);
assert.deepEqual(viewer.map((item) => item.title), ["能力", "运行记录", "知识"]);
assert.equal(viewer.some((item) => item.href === "/chat" || item.href === "/market" || item.href.startsWith("/skill-studio")), false);

const member = buildHomeCapabilityLinks("member", allFlags);
for (const href of ["/chat", "/my-skills", "/market", "/skill-studio/create?returnTo=%2Fmy-skills", "/skill-runs", "/library"]) {
  assert.equal(member.some((item) => item.href === href), true, `missing ${href}`);
}

const admin = buildHomeCapabilityLinks("admin", allFlags);
assert.equal(admin.some((item) => item.href === "/platform-config"), true);
assert.equal(admin.some((item) => item.href === "/skill-studio/create?returnTo=%2Fmy-skills"), true);

const disabled = buildHomeCapabilityLinks("member", { chat: false, skill_market: false, skill_studio: false });
assert.deepEqual(disabled.map((item) => item.href), ["/my-skills", "/skill-runs", "/library"]);

console.log("home capability link tests passed");


for (const chat of [false, true]) {
  const flags = { chat, skill_market: true, skill_studio: true };
  assert.equal(describeHomeCapabilityLinks(buildHomeCapabilityLinks("viewer", flags)), "查看能力、运行记录与知识。");
  assert.equal(describeHomeCapabilityLinks(buildHomeCapabilityLinks("member", flags)), chat ? "查看对话、能力、运行记录与知识。" : "查看能力、运行记录与知识。");
  assert.match(describeHomeCapabilityLinks(buildHomeCapabilityLinks("admin", flags)), /也可进入管理中心/);
}
