import assert from "node:assert/strict";
import test from "node:test";

import type { UpdateUserPayload, UserItem } from "@/lib/api";
import { applyClinicalReviewerUserUpdate } from "./clinical-reviewer-update";

function user(overrides: Partial<UserItem> = {}): UserItem {
  return {
    user_id: "user-1",
    username: "alice",
    display_name: "Alice",
    email: null,
    role: "member",
    access_profile: "standard",
    department: null,
    is_department_head: false,
    is_clinical_reviewer: false,
    is_active: true,
    created_at: null,
    ...overrides,
  };
}

function dependencies(calls: string[], options?: { failUpdate?: boolean; failReviewer?: boolean }) {
  return {
    updateUser: async (_userId: string, payload: UpdateUserPayload) => {
      calls.push("update_user");
      if (options?.failUpdate) throw new Error("update failed");
      return user({ role: payload.role || "member" });
    },
    setClinicalReviewer: async (_userId: string, payload: { granted: boolean; reason: string }) => {
      calls.push(payload.granted ? "grant_reviewer" : "revoke_reviewer");
      if (options?.failReviewer) throw new Error("reviewer update failed");
      return user({ is_clinical_reviewer: payload.granted });
    },
  };
}

test("revocation happens before a role downgrade", async () => {
  const calls: string[] = [];
  const result = await applyClinicalReviewerUserUpdate({
    userId: "user-1",
    updatePayload: { role: "viewer" },
    wasClinicalReviewer: true,
    willBeClinicalReviewer: false,
    reason: "role changed",
    dependencies: dependencies(calls),
  });
  assert.deepEqual(calls, ["revoke_reviewer", "update_user"]);
  assert.equal(result.role, "viewer");
});

test("grant happens only after the profile update succeeds", async () => {
  const calls: string[] = [];
  await applyClinicalReviewerUserUpdate({
    userId: "user-1",
    updatePayload: { role: "member" },
    wasClinicalReviewer: false,
    willBeClinicalReviewer: true,
    reason: "review duty",
    dependencies: dependencies(calls),
  });
  assert.deepEqual(calls, ["update_user", "grant_reviewer"]);
});

test("a failed profile update never grants reviewer privilege", async () => {
  const calls: string[] = [];
  await assert.rejects(() => applyClinicalReviewerUserUpdate({
    userId: "user-1",
    updatePayload: { role: "member" },
    wasClinicalReviewer: false,
    willBeClinicalReviewer: true,
    reason: "review duty",
    dependencies: dependencies(calls, { failUpdate: true }),
  }));
  assert.deepEqual(calls, ["update_user"]);
});

test("a failed revocation prevents the role downgrade", async () => {
  const calls: string[] = [];
  await assert.rejects(() => applyClinicalReviewerUserUpdate({
    userId: "user-1",
    updatePayload: { role: "viewer" },
    wasClinicalReviewer: true,
    willBeClinicalReviewer: false,
    reason: "role changed",
    dependencies: dependencies(calls, { failReviewer: true }),
  }));
  assert.deepEqual(calls, ["revoke_reviewer"]);
});

test("unchanged responsibility only updates the user profile", async () => {
  const calls: string[] = [];
  await applyClinicalReviewerUserUpdate({
    userId: "user-1",
    updatePayload: { display_name: "Alice Updated" },
    wasClinicalReviewer: true,
    willBeClinicalReviewer: true,
    reason: "",
    dependencies: dependencies(calls),
  });
  assert.deepEqual(calls, ["update_user"]);
});
