import assert from "node:assert/strict";
import { safeCapabilityReturnTo } from "./capability-route-compat";

assert.equal(safeCapabilityReturnTo("/my-skills?presentation=agent&page=2"), "/my-skills?presentation=agent&page=2");
assert.equal(safeCapabilityReturnTo("https://example.com"), "/my-skills?presentation=agent");
assert.equal(safeCapabilityReturnTo("//example.com"), "/my-skills?presentation=agent");

console.log("capability route compatibility tests passed");
