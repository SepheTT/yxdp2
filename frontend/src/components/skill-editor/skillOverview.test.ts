/**
 * Run with: npx tsx src/components/skill-editor/skillOverview.test.ts
 */
import assert from "node:assert/strict";
import type { SkillItem, SkillRunConfigV2, SkillVersion } from "@/lib/api";
import { runConfigToOverview, skillVersionToOverview } from "./skillOverview";

let passed = 0;
let failed = 0;

async function test(name: string, fn: () => void | Promise<void>) {
  try {
    await fn();
    console.log(`  OK ${name}`);
    passed++;
  } catch (error) {
    console.error(`  FAIL ${name}`);
    console.error(`    ${error}`);
    failed++;
  }
}

function skill(partial: Partial<SkillItem> = {}): SkillItem {
  return {
    skill_id: "skill-1",
    skill_name: "Evidence Helper",
    skill_code: "evidence-helper",
    skill_category: "general",
    applicable_review_type: "general_task",
    status: "published",
    execution_profile: "general_flexible",
    created_at: "2026-06-24T00:00:00Z",
    updated_at: "2026-06-24T00:00:00Z",
    skill_scope: "general",
    ...partial,
  };
}

function version(partial: Partial<SkillVersion> = {}): SkillVersion {
  return {
    skill_version_id: "version-1",
    skill_id: "skill-1",
    version_label: "v1",
    skill_scope: "general",
    input_schema: { source: "prompt_editor", fields: [{ key: "query", label: "问题" }] },
    output_schema: {},
    rule_templates: [],
    risk_mapping_rules: [],
    compiled_dsl: {},
    validation_messages: [],
    is_published: true,
    created_at: "2026-06-24T00:00:00Z",
    runtime_mode: "default",
    execution_protocol: "code_block_v1",
    runtime_status: "ready",
    launch_contract: {
      mode: "chat",
      entry_label: "开始对话",
      result_surface: "chat_session",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "session",
    },
    output_object_types: ["consult_answer"],
    ...partial,
  };
}

function runConfig(partial: Partial<SkillRunConfigV2> = {}): SkillRunConfigV2 {
  return {
    skill_id: "skill-1",
    skill_name: "Evidence Helper",
    skill_code: "evidence-helper",
    skill_category: "general",
    execution_profile: "general_flexible",
    skill_scope: "general",
    selected_version_id: "version-1",
    selected_version_label: "v1",
    clinical_intent: "回答证据问题",
    runtime_mode: "default",
    runtime_status: "ready",
    output_object_types: ["consult_answer"],
    input_schema: { source: "prompt_editor", fields: [{ key: "query", label: "问题", required: true }] },
    skill_config_json: { run_contract: { needs_kb_selector: true } },
    output_schema_json: {},
    preferred_entry_shell: "chat",
    launch_contract: {
      mode: "chat",
      entry_label: "开始对话",
      result_surface: "chat_session",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "session",
    },
    can_run: true,
    is_owner: false,
    ...partial,
  };
}

function capability(
  overview: ReturnType<typeof skillVersionToOverview>,
  label: string,
) {
  const item = overview.capabilities.find((candidate) => candidate.label === label);
  assert.ok(item, `missing capability ${label}`);
  return item;
}

function requirement(
  overview: ReturnType<typeof skillVersionToOverview>,
  label: string,
) {
  const item = overview.requirements.find((candidate) => candidate.label === label);
  assert.ok(item, `missing requirement ${label}`);
  return item;
}

console.log("Skill overview mapper tests:");

void (async () => {
  await test("material runtime displays the host budget instead of the generic agent policy", () => {
    const materialVersion = version({
      runtime_mode: "deep_agent",
      execution_protocol: "tool_runtime_v1",
      output_schema: { result_contract: { kind: "patient_record_report" } },
      skill_config: { template: { id: "check_one_record", version: 1, variant: "medication_review" } },
      agent_policy_json: JSON.stringify({ max_steps: 10, timeout_seconds: 120 }),
      material_runtime_limits: { max_run_seconds: 900, max_model_attempts_total: 12 },
    });
    const overview = skillVersionToOverview(skill(), materialVersion);
    assert.equal(capability(overview, "最长运行时间").note, "900 秒");
    assert.equal(capability(overview, "最大模型请求").note, "12 次");
    assert.equal(overview.capabilities.some(c => c.label === "最大执行步骤"), false);
    const lower = skillVersionToOverview(skill(), { ...materialVersion,
      material_runtime_limits: { max_run_seconds: 300, max_model_attempts_total: 7 } });
    assert.equal(capability(lower, "最长运行时间").note, "300 秒");
    assert.equal(capability(lower, "最大模型请求").note, "7 次");
    const unavailable = skillVersionToOverview(skill(), { ...materialVersion, material_runtime_limits: null });
    assert.equal(capability(unavailable, "最长运行时间").state, "unknown");
    assert.notEqual(capability(unavailable, "最长运行时间").note, "120 秒");
  });
  await test("maps default prompt skill to direct LLM overview", () => {
    const overview = skillVersionToOverview(skill(), version());

    assert.equal(overview.readiness.status, "ready");
    assert.equal(capability(overview, "运行方式").note, "大模型直答");
    assert.equal(capability(overview, "运行方式").badgeLabel, "方式");
    assert.equal(capability(overview, "显示任务进度").state, "not_applicable");
    assert.equal(overview.requirements.some((item) => item.label === "表单字段"), false);
    assert.equal(requirement(overview, "输入内容").action, "1 个表单字段");
    assert.equal(overview.output.label, "对话答复");
  });

  await test("an unpublished version of a published skill is never labelled published", () => {
    // Apply deep-links to the new unpublished version of an already published
    // Skill; readiness must describe that version, not the Skill's status.
    const overview = skillVersionToOverview(
      skill({ status: "published" }),
      version({ skill_version_id: "e673e125-db72-4a5d-81d0-f7b93d5f3447", is_published: false }),
    );

    assert.equal(overview.readiness.status, "draft");
    assert.equal(overview.readiness.label, "草稿未发布");
    assert.equal(overview.readiness.nextAction, "保存并发布");
    // The skill-level fact stays visible, it just cannot impersonate the version.
    assert.match(overview.readiness.detail ?? "", /另有已发布版本/);
  });

  await test("a published version of a published skill still reads as published", () => {
    const overview = skillVersionToOverview(skill({ status: "published" }), version({ is_published: true }));

    assert.equal(overview.readiness.status, "ready");
    assert.equal(overview.readiness.label, "当前版本已发布");
  });

  await test("an unpublished version of an unpublished skill keeps the plain draft copy", () => {
    const overview = skillVersionToOverview(skill({ status: "draft" }), version({ is_published: false }));

    assert.equal(overview.readiness.label, "草稿未发布");
    assert.doesNotMatch(overview.readiness.detail ?? "", /另有已发布版本/);
  });

  await test("null version maps to draft readiness without crashing", () => {
    const overview = skillVersionToOverview(skill({ status: "draft" }), null);

    assert.equal(overview.readiness.status, "draft");
    assert.equal(overview.readiness.label, "还没有版本");
    assert.ok(overview.requirements.length > 0);
    assert.ok(overview.capabilities.length > 0);
  });

  await test("maps deep agent code-block skill without requiring a bundle", () => {
    const overview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "code_block_v1",
        agent_policy_json: JSON.stringify({
          allow_code_execution: true,
          network_enabled: false,
          max_steps: 12,
          timeout_seconds: 300,
        }),
      }),
    );

    assert.equal(capability(overview, "运行方式").note, "沙箱脚本执行");
    assert.equal(capability(overview, "允许脚本执行").state, "enabled");
    assert.equal(capability(overview, "允许访问互联网").state, "disabled");
    assert.equal(capability(overview, "最大执行步骤").note, "12 步");
    assert.equal(overview.requirements.some((item) => item.label === "运行 bundle"), false);
  });

  await test("maps deep agent tool-runtime skill with bundle as sandbox tool execution", () => {
    const overview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        has_bundle: true,
        agent_policy_json: JSON.stringify({
          allow_code_execution: true,
          network_enabled: true,
          max_steps: 24,
          timeout_seconds: 600,
          task_tools_enabled: false,
        }),
      }),
    );

    assert.equal(capability(overview, "运行方式").note, "沙箱工具执行");
    assert.equal(requirement(overview, "运行 bundle").status, "ready");
    assert.equal(capability(overview, "工具调用").state, "enabled");
  });

  await test("shows task progress as enabled only when policy enables it", () => {
    const overview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        has_bundle: true,
        agent_policy_json: JSON.stringify({
          allow_code_execution: true,
          network_enabled: true,
          max_steps: 24,
          timeout_seconds: 600,
          task_tools_enabled: true,
        }),
      }),
    );

    const taskProgress = capability(overview, "显示任务进度");
    assert.equal(taskProgress.state, "enabled");
    assert.match(taskProgress.note ?? "", /工具步骤预算/);
  });

  await test("marks missing tool-runtime bundle as a missing requirement", () => {
    const overview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        has_bundle: false,
        agent_policy_json: JSON.stringify({
          allow_code_execution: true,
          network_enabled: true,
          max_steps: 24,
          timeout_seconds: 600,
          task_tools_enabled: true,
        }),
      }),
    );

    assert.equal(requirement(overview, "运行 bundle").status, "missing");
    assert.equal(capability(overview, "工具调用").state, "unknown");
  });

  await test("surfaces runtime validation failure without rewriting it as runnable", () => {
    const overview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        runtime_status: "failed",
        runtime_error_text: "bundle import failed",
      }),
    );

    assert.equal(overview.readiness.status, "failed");
    assert.match(overview.readiness.detail ?? "", /bundle import failed/);
  });

  await test("absent agent_policy_json renders policy-derived capabilities as unknown, not disabled", () => {
    const overview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        has_bundle: true,
        agent_policy_json: undefined,
      }),
    );

    assert.equal(capability(overview, "显示任务进度").state, "unknown");
    assert.equal(capability(overview, "允许脚本执行").state, "unknown");
    assert.equal(capability(overview, "最大执行步骤").state, "unknown");
  });

  await test("null or invalid agent_policy_json maps runtime limits to unknown, not disabled", () => {
    const nullPolicyOverview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        agent_policy_json: null,
      }),
    );
    const invalidPolicyOverview = skillVersionToOverview(
      skill(),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        agent_policy_json: "{",
      }),
    );

    assert.equal(capability(nullPolicyOverview, "显示任务进度").state, "unknown");
    assert.equal(capability(nullPolicyOverview, "允许访问互联网").state, "unknown");
    assert.equal(capability(invalidPolicyOverview, "显示任务进度").state, "unknown");
    assert.equal(capability(invalidPolicyOverview, "允许访问互联网").state, "unknown");
  });

  await test("clinical event task progress config is detectable but not effective", () => {
    const overview = skillVersionToOverview(
      skill({ domain_engine: "clinical" }),
      version({
        runtime_mode: "deep_agent",
        runtime_adapter: "clinical_event",
        execution_protocol: "tool_runtime_v1",
        has_bundle: true,
        agent_policy_json: JSON.stringify({
          allow_code_execution: true,
          network_enabled: true,
          max_steps: 24,
          timeout_seconds: 600,
          task_tools_enabled: true,
        }),
      }),
    );

    const taskProgress = capability(overview, "显示任务进度");
    assert.equal(taskProgress.state, "not_applicable");
    assert.equal(taskProgress.note, "已配置，但此类技能运行时不生效");
  });

  await test("insurance appeal review type alone does not pretend yibao finalizer is detectable", () => {
    const overview = skillVersionToOverview(
      skill({ applicable_review_type: "insurance_appeal" }),
      version({
        runtime_mode: "deep_agent",
        execution_protocol: "tool_runtime_v1",
        has_bundle: true,
        agent_policy_json: JSON.stringify({
          allow_code_execution: true,
          network_enabled: true,
          max_steps: 24,
          timeout_seconds: 600,
          task_tools_enabled: true,
        }),
      }),
    );

    assert.equal(capability(overview, "显示任务进度").state, "enabled");
  });

  await test("run config overview uses can_run as readiness truth for members", () => {
    const overview = runConfigToOverview(runConfig(), "member");

    assert.equal(overview.readiness.status, "ready");
    assert.equal(overview.readiness.label, "可以创建运行");
    assert.equal(capability(overview, "运行方式").visibility, "public");
    assert.equal(capability(overview, "启动入口").note, "对话入口");
    assert.equal(requirement(overview, "知识库").status, "unknown");
  });

  await test("record skill with a chat-mode contract is not shown as a chat entry", () => {
    const overview = runConfigToOverview(runConfig({
      preferred_entry_shell: null,
      input_schema: { source: "authoring_form", fields: [{ key: "encounter", label: "病历", type: "encounter", required: true }] },
    }), "member");

    assert.equal(capability(overview, "启动入口").note, "任务运行入口");
  });

  await test("run config overview uses backend block message when can_run is false", () => {
    const overview = runConfigToOverview(
      runConfig({ can_run: false, block_message: "知识库未绑定" }),
      "member",
    );

    assert.equal(overview.readiness.status, "needs_setup");
    assert.equal(overview.readiness.label, "暂不可运行");
    assert.equal(overview.readiness.detail, "知识库未绑定");
  });

  await test("run config overview falls back to backend block reason", () => {
    const overview = runConfigToOverview(
      runConfig({ can_run: false, block_message: null, block_reason: "no_published_version" }),
      "member",
    );

    assert.equal(overview.readiness.status, "needs_setup");
    assert.equal(overview.readiness.detail, "no_published_version");
  });

  await test("run config overview does not expose owner-only runtime policy capabilities", () => {
    const overview = runConfigToOverview(runConfig(), "member");
    const labels = overview.capabilities.map((item) => item.label);

    assert.equal(labels.includes("显示任务进度"), false);
    assert.equal(labels.includes("允许访问互联网"), false);
    assert.equal(labels.includes("允许脚本执行"), false);
    assert.equal(labels.includes("最大执行步骤"), false);
    assert.ok(overview.capabilities.every((item) => item.visibility === "public"));
  });

  await test("run config overview separates viewer permission from skill readiness", () => {
    const overview = runConfigToOverview(runConfig({ can_run: true }), "viewer");

    assert.equal(overview.readiness.status, "needs_setup");
    assert.equal(overview.readiness.label, "当前用户没有运行权限");
    assert.match(overview.readiness.detail ?? "", /member/);
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  process.exitCode = failed ? 1 : 0;
})();
