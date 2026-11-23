import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock } from "@/components/chat/entry-audit-test-support";
import type { ExternalApiReadinessStatus } from "@/lib/api";

let report: ExternalApiReadinessStatus;
const admin = { role: "admin" };
mock("@/lib/auth-context", { useAuth: () => ({ user: admin }) });
mock("@/lib/api", { ...require("@/lib/api"), fetchExternalApiReadinessStatus: async () => report });
mock("@/components/layout/header", { Header: ({ children }: React.PropsWithChildren) => <header>{children}</header> });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
const Page = require("./page").default;
const { render, cleanup } = require("@testing-library/react") as typeof import("@testing-library/react");
afterEach(cleanup);

for (const status of ["empty", "passed", "trial-failed", "blocked"] as const) {
  test(`external call check uses plain language and retains the raw report (${status})`, async () => {
    const blocked = status === "blocked";
    const empty = status === "empty";
    const blocker = "[current] synthetic-check: missing published skill version";
    report = {
      schema_version: "synthetic",
      manifest: null,
      deployment_profile: null,
      summary: {
        current_ok: blocked ? false : null, latest_readiness_ok: empty || blocked ? null : true,
        last_readiness_at: null, last_smoke_at: null,
        empty, ok: empty ? null : !blocked, latest_smoke_ok: status === "passed" || status === "trial-failed" ? status === "passed" : null,
        blocker_count: blocked ? 1 : 0, warning_count: 0,
      },
      latest_reports: { readiness: null, smoke: null },
      current_readiness: blocked ? {
        ok: false, profile_id: "synthetic", blockers: [blocker], warnings: [], next_actions: [],
        items: [{ skill_code: "synthetic-skill", published: false, external_skill_id: "synthetic-check", display_name: "合成检查", requiredness: "required", status: "blocker",
          blockers: ["missing published skill version"], exposure_status: "absent", contract_status: "missing" }],
      } : null,
      blockers: blocked ? [blocker] : [],
      warnings: [],
      next_actions: ["inspect deployment_profile and smoke"],
    };
    const view = render(<Page />);
    await view.findByText("开放检查结果");
    assert.ok(view.getByText("试调用结果"));
    const visible = view.container.cloneNode(true) as HTMLElement;
    for (const details of visible.querySelectorAll("details:not([open])")) {
      for (const child of Array.from(details.children)) {
        if (child.tagName !== "SUMMARY") child.remove();
      }
    }
    assert.doesNotMatch(visible.textContent || "", /readiness|smoke|blockers|deployment_profile|missing published skill version|External Skill|Runtime|Exposure|Token/);
    if (blocked) {
      assert.match(visible.textContent || "", /合成检查.*未通过/);
      assert.match(view.container.querySelector("details pre")?.textContent || "", /missing published skill version/);
    }
    if (status === "trial-failed") assert.match(visible.textContent || "", /最近一次试调用未通过/);
    if (empty) assert.match(visible.textContent || "", /暂无外部调用检查记录/);
  });
}
