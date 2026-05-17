import assert from "node:assert/strict";

import { canEditClinicalOverlay, getClinicalOverlayPolicy } from "./clinicalOverlayPolicy";

const policy = getClinicalOverlayPolicy();

assert.equal(policy.state, "disabled");
assert.equal(canEditClinicalOverlay(policy), false);
assert(policy.allowedPath.includes("新的 skill_version"));
assert(policy.requirements.some((item) => item.includes("method_compile_hash")));
assert(policy.requirements.some((item) => item.includes("method_source_doc_id")));
assert(policy.requirements.some((item) => item.includes("dryrun approval")));
assert(policy.requirements.some((item) => item.includes("第二审批")));
assert(policy.forbiddenActions.some((item) => item.includes("历史版本")));
assert(policy.forbiddenActions.some((item) => item.includes("客户端声明")));

console.log("clinicalOverlayPolicy tests passed");
