import assert from "node:assert/strict";
import test from "node:test";

// eslint-disable-next-line @typescript-eslint/no-var-requires
const { buildVersion, PATTERN } = require("../../build-version.js");

test("生产构建：构建时间（北京时间）+ 提交号前 7 位，子进程沿用同一个值", () => {
  const env: Record<string, string> = { NODE_ENV: "production", BUILD_GIT_SHA: "ABCDEF1234567890" };
  const version = buildVersion({ env, now: new Date("2026-12-01T02:03:04Z") });
  assert.equal(version, "20261201100304-abcdef1");
  assert.match(version, PATTERN);
  assert.equal(env.NEXT_PUBLIC_BUILD_VERSION, version);
  assert.equal(buildVersion({ env: { ...env, BUILD_GIT_SHA: "0000000" } }), version);
});

test("拿不到提交号不让构建失败，页面不显示；开发与测试显示“开发版本”", () => {
  assert.equal(buildVersion({ env: { NODE_ENV: "production", BUILD_GIT_SHA: "not-a-sha" } }), "");
  assert.equal(buildVersion({ env: { NODE_ENV: "development" } }), "开发版本");
  assert.equal(buildVersion({ env: {} }), "开发版本");
});

test("next.config.js 带出版本号环境变量且仍导出对象", () => {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const config = require("../../next.config.js");
  assert.equal(typeof config, "object");
  assert.equal(config.env.NEXT_PUBLIC_BUILD_VERSION, "开发版本");
});
