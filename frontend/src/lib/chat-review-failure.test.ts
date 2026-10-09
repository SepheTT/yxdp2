import assert from "node:assert/strict";
import { chatReviewFailureMessage } from "./chat-review-failure";
for (const code of ["retrieval_deadline_exceeded", "agent_tool_deadline_expired", "agent_tool_deadline_expired_after_dispatch"]) {
  assert.match(chatReviewFailureMessage(code)!, /查资料超时/);
}
for (const code of ["agent_source_read_consumption_unknown", "agent_finalizer_host_state_invalid"]) {
  assert.match(chatReviewFailureMessage(code)!, /资料读取未完成/);
}
assert.match(chatReviewFailureMessage("completion_default_tasks_open")!, /任务未能正常收尾/);
assert.equal(chatReviewFailureMessage("private error message"), undefined);
