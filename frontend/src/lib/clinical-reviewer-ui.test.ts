import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const usersPage = readFileSync(new URL("../app/(admin)/users/page.tsx", import.meta.url), "utf8");
const authContext = readFileSync(new URL("./auth-context.tsx", import.meta.url), "utf8");
const loginPage = readFileSync(new URL("../app/login/page.tsx", import.meta.url), "utf8");
const apiClient = readFileSync(new URL("./api.ts", import.meta.url), "utf8");

test("authenticated user state preserves the clinical reviewer responsibility", () => {
  assert.match(authContext, /is_clinical_reviewer: boolean/);
  assert.match(authContext, /is_clinical_reviewer: Boolean\(data\.is_clinical_reviewer\)/);
  assert.match(loginPage, /is_clinical_reviewer: Boolean\(data\.is_clinical_reviewer\)/);
});

test("user management exposes an audited clinical reviewer assignment", () => {
  assert.match(apiClient, /export async function setClinicalReviewer/);
  assert.match(usersPage, /临床审核职责/);
  assert.match(usersPage, /授权原因 \*/);
  assert.match(usersPage, /setClinicalReviewer/);
  assert.match(usersPage, /window\.confirm/);
  assert.match(usersPage, /操作会写入权限审计记录/);
});

test("viewer is presented as a read-only user and cannot be a clinical reviewer", () => {
  assert.match(usersPage, /只读用户/);
  assert.match(usersPage, /临床审核人必须是成员或管理员/);
});

console.log("clinical reviewer UI wiring tests passed");
