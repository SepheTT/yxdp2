import { strict as assert } from "node:assert";

import { requestedSkillIdForCurrentRequest } from "./ChatView";

assert.equal(
  requestedSkillIdForCurrentRequest({ requested_skill_id: " skill-exact " }),
  "skill-exact",
  "the clicked CTA should bind only its current request",
);
assert.equal(
  requestedSkillIdForCurrentRequest(undefined),
  null,
  "a later ordinary submit must not inherit the prior target",
);
assert.equal(
  requestedSkillIdForCurrentRequest({ requested_skill_id: 42, unrelated: "value" }),
  null,
  "only a current string target is allowlisted",
);

console.log("ChatView capability selection request tests passed");
