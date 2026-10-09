import assert from "node:assert/strict";

import { buildHomeCapabilityLinks } from "./home-capability-links";

const allFlags = { chat: true, skill_market: true, skill_studio: true };
const viewer = buildHomeCapabilityLinks("viewer", allFlags);
assert.deepEqual(viewer.map((item) => item.title), ["可用能力", "查看任务", "知识"]);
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
