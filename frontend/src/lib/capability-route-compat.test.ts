import assert from "node:assert/strict";

import {
  buildAgentsRedirectHref,
  buildWritingRedirectHref,
  safeCapabilityReturnTo,
} from "./capability-route-compat";

assert.equal(buildAgentsRedirectHref(), "/my-skills?presentation=agent");
assert.equal(
  buildAgentsRedirectHref({ q: "质控", category: "clinical_quality", filter: "installed", page: "2", ignored: "x" }),
  "/my-skills?presentation=agent&q=%E8%B4%A8%E6%8E%A7&category=clinical_quality&relation=installed&page=2",
);
assert.equal(
  buildAgentsRedirectHref({ relation: "shared", filter: "created" }),
  "/my-skills?presentation=agent&relation=shared",
);
assert.equal(buildAgentsRedirectHref({ filter: "all", page: "0" }), "/my-skills?presentation=agent");
assert.equal(buildWritingRedirectHref(), "/my-skills?presentation=skill&q=%E5%86%99%E4%BD%9C");
assert.equal(safeCapabilityReturnTo("/my-skills?presentation=agent&page=2"), "/my-skills?presentation=agent&page=2");
assert.equal(safeCapabilityReturnTo("https://example.com"), "/my-skills?presentation=agent");
assert.equal(safeCapabilityReturnTo("//example.com"), "/my-skills?presentation=agent");

console.log("capability route compatibility tests passed");
