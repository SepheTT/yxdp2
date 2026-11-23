import assert from "node:assert/strict";
import test from "node:test";
import { mock, React } from "../../../tests/entry-audit/dom-setup";
import type { SkillRunConfigV2 } from "@/lib/api";

const base: SkillRunConfigV2 = {
  skill_id: "skill_1", skill_name: "合成审核", skill_code: "fixture", skill_category: "general",
  skill_scope: "case", capability_type: "chart_qc", runtime_mode: "default", can_run: true,
  is_owner: false, preferred_entry_shell: "case_workspace",
  skill_config_json: { required_assets: ["rule_assets"] }, output_schema_json: {},
  launch_contract: {
    input_mode: "json_text", needs_rule_assets: true, mode: "job", entry_label: "运行",
    result_surface: "review_detail", supports_inline_edit: false, export_formats: [], history_mode: "runs",
  },
  input_schema: { fields: [{ key: "focus", label: "关注范围", type: "text", required: true }] },
};

test("普通成员用同一技能版本取规则、提交和读取运行记录", async () => {
  let role = "member";
  let canRun = true;
  let directoryFailure: 404 | 403 | "offline" | null = null;
  let posts = 0;
  let submitted: Record<string, unknown> | undefined;
  let readBack: Record<string, unknown> | undefined;
  const directoryCalls: Array<[string, string | null]> = [];
  const unexpectedCalls: string[] = [];
  let governanceCalls = 0;
  mock("@/lib/auth-context", { useAuth: () => ({ user: { user_id: "fixture", role } }) });
  mock("next/navigation", { useRouter: () => ({ push: () => undefined }) });
  mock("@/components/layout/header", { Header: () => React.createElement("header") });
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const url = new URL(String(input), "http://127.0.0.1/");
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const reply = (data: unknown) => Response.json({ success: true, data });
    const runRoute = path.match(/^\/skills\/([^/]+)\/(run-config-v2|run-rule-collections)$/);
    if (runRoute) {
      const skillId = runRoute[1];
      const requested = url.searchParams.get("version_id");
      const version = requested ?? "sv1";
      if (runRoute[2] === "run-config-v2") {
        return reply({ ...base, skill_id: skillId, selected_version_id: version, can_run: canRun, version_pinned: Boolean(requested) });
      }
      directoryCalls.push([skillId, requested]);
      if (directoryFailure === "offline") throw new Error("暂时无法确认当前版本是否可用，请重新加载配置。");
      if (directoryFailure) return Response.json({ detail: "当前技能版本无法使用，请选择可用版本后再试。" },
        { status: directoryFailure });
      return reply({ items: [{
        collection_id: "collection-" + version, collection_name: "本版规则 " + version,
        capability_type: "chart_qc", scope: "case", status: "published",
      }] });
    }
    if (path === "/rule-assets/collections") {
      governanceCalls++;
      return Response.json({ detail: "规则审核仅限授权用户" }, { status: 403 });
    }
    if (path === "/skills") return reply([]);
    if (path === "/skill-runs/maintenance-status") return reply(null);
    if (path === "/skill-runs" && init?.method === "POST") {
      posts++;
      submitted = JSON.parse(String(init.body));
      return reply({ run_id: "run_1" });
    }
    if (path === "/skill-runs/run_1") {
      readBack = { run_id: "run_1", status: "success", events: [],
        runner_scope: "case", skill_version_id: submitted?.skill_version_id };
      return reply(readBack);
    }
    unexpectedCalls.push(path);
    return Response.json({ detail: "no fixture for request" }, { status: 404 });
  };

  const { CaseSkillRunPage } = require("@/components/skill-run/CaseSkillRunPage");
  const { render, screen, fireEvent, waitFor, cleanup } = require("@testing-library/react");
  try {
    const page = render(<CaseSkillRunPage skillId="skill_1" />);
    await waitFor(() => assert.deepEqual(directoryCalls, [["skill_1", "sv1"]]));
    fireEvent.click(await screen.findByRole("checkbox", { name: /本版规则 sv1/ }));
    fireEvent.change(screen.getByLabelText("指定规则 ID（高级）"), { target: { value: "old-rule" } });
    page.rerender(<CaseSkillRunPage skillId="skill_1" versionId="sv2" />);
    const next = await screen.findByRole("checkbox", { name: /本版规则 sv2/ });
    assert.equal(next.getAttribute("aria-checked"), "false");
    assert.equal(screen.queryByRole("checkbox", { name: /本版规则 sv1/ }), null);
    assert.equal((screen.getByLabelText("指定规则 ID（高级）") as HTMLTextAreaElement).value, "");
    fireEvent.click(next);
    fireEvent.change(screen.getByLabelText(/关注范围/), { target: { value: "合成测试" } });
    fireEvent.click(screen.getByTestId("create-run-button"));
    await waitFor(() => assert.equal(readBack?.skill_version_id, "sv2"));
    assert.equal(submitted?.skill_version_id, "sv2");
    assert.deepEqual(submitted?.rule_scope, { collection_ids: ["collection-sv2"], rule_ids: [] });
    assert.deepEqual(directoryCalls, [["skill_1", "sv1"], ["skill_1", "sv2"]]);

    page.rerender(<CaseSkillRunPage skillId="skill_1" />);
    const defaultRule = await screen.findByRole("checkbox", { name: /本版规则 sv1/ });
    assert.equal(defaultRule.getAttribute("aria-checked"), "false");
    assert.deepEqual(directoryCalls, [["skill_1", "sv1"], ["skill_1", "sv2"], ["skill_1", "sv1"]]);
    fireEvent.click(defaultRule);
    page.rerender(<CaseSkillRunPage skillId="skill_2" />);
    await waitFor(() => assert.deepEqual(directoryCalls.at(-1), ["skill_2", "sv1"]));
    const newSkillRule = await screen.findByRole("checkbox", { name: /本版规则 sv1/ });
    assert.equal(newSkillRule.getAttribute("aria-checked"), "false");
    cleanup();

    for (const [nextRole, nextCanRun] of [["viewer", true], ["member", false]] as const) {
      role = nextRole;
      canRun = nextCanRun;
      render(<CaseSkillRunPage skillId="skill_1" />);
      await waitFor(() => assert.equal((screen.getByTestId("create-run-button") as HTMLButtonElement).disabled, true));
      assert.equal(directoryCalls.length, 4);
      cleanup();
    }
    assert.equal(governanceCalls, 0);
    assert.deepEqual(unexpectedCalls, []);

    role = "member";
    canRun = true;
    for (const failure of [404, 403, "offline"] as const) {
      directoryFailure = failure;
      render(<CaseSkillRunPage skillId="skill_1" versionId="sv2" />);
      await screen.findByText(failure === "offline" ? /请重新加载配置/ : /请选择可用版本/);
      fireEvent.change(screen.getByLabelText(/关注范围/), { target: { value: "合成测试" } });
      const create = screen.getByTestId("create-run-button") as HTMLButtonElement;
      assert.equal(create.disabled, true, String(failure));
      fireEvent.click(create);
      assert.equal(posts, 1, String(failure));
      if (failure === "offline") {
        directoryFailure = null;
        fireEvent.click(screen.getByRole("button", { name: "重新加载配置" }));
        await waitFor(() => assert.equal(
          (screen.getByTestId("create-run-button") as HTMLButtonElement).disabled, false,
        ));
      }
      cleanup();
    }
  } finally {
    cleanup();
    globalThis.fetch = originalFetch;
  }
});
