import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { test } from "node:test";

/**
 * 右栏对话的报告流式：运行结束那一刻，报告正文要逐段出现在对话里，
 * 而不是整块蹦出来，也不能被"完成"状态挤掉。
 *
 * 这条用例盯的是两个曾经出错的点：
 * 1. 终态一到就把订阅 abort（active 变 undefined），正文永远收不到；
 * 2. 收到的正文被 conclusion / "完整结果见报告" 覆盖掉。
 */

const { render, screen, fireEvent, waitFor, cleanup, act } = require("@testing-library/react");

mock("@/components/pharmacist-workstation/workstation.module.css", { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) });
mock("next/navigation", { usePathname: () => "/patient-workspace", useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: () => {}, replace: () => {} }) });
mock("next/link", { __esModule: true, default: ({ children, href, ...props }: any) => <a href={href} {...props}>{children}</a> });
mock("@/lib/auth-context", { useAuth: () => ({ user: { user_id: "pharmacist", role: "member" } }) });

// 服务端按段下发：先终态 progress（带 reportChars），再 report_delta，最后 done。
// 订阅回调交给用例逐步驱动，避免用例失败时留下未完成的 promise。
type StreamOptions = {
  onUpdate: (update: Record<string, unknown>) => void;
  onReportDelta?: (delta: { text: string; seq: number; done: boolean }) => void;
  onDraft?: (draft: { text: string; round: number }) => void;
};
let stream: StreamOptions | null = null;
// 保存报告是显式动作：用例校验点击才落库。
const saved: string[] = [];
// 重新打开的会话不会再有流：历史里每轮的报告正文要跟着列表一起回来。
let historyTurns: Array<Record<string, unknown>> = [];
// 生产里订阅会一直挂到服务端收尾；用例里放一个可控的结束句柄，结束时手动 resolve。
let endStream: (() => void) | null = null;
const streamEnded = new Promise<void>((resolve) => { endStream = resolve; });

// 院内接口已拆到 @/lib/hospital-api；两个模块用同一组替身。
const apiStubs = {
  ApiRequestError: class ApiRequestError extends Error { constructor(public status: number) { super("测试接口错误"); } },
  getSkillRunConfigV2: async () => ({
    skill_id: "agent", selected_version_id: "agent-v1", selected_version_published: true, can_run: true,
    input_schema: { fields: [{ key: "patients", type: "encounter", label: "患者", required: true }] },
  }),
  listSkillConversationTurns: async () => ({ items: historyTurns, conversation_key: "c-1" }),
  createSkillConversationTurn: async () => ({ run_id: "run-1", status: "queued", question: "", conversation_key: "c-1" }),
  getUnifiedSkillRunProgress: async () => ({
    run_id: "run-1", runner_scope: "general", status: "running", technical_access: false,
    next_after_seq: 1, event_count: 1,
    events: [{ seq: 1, event_type: "started", status: "running", category: "run_state", group: "run_state", title: "开始执行" }],
  }),
  getUnifiedSkillRunDetail: async () => ({ run_id: "run-1", status: "success" }),
  streamSkillRunProgress: async (_runId: string, options: StreamOptions) => {
    stream = options;
    options.onUpdate({ status: "running", events: [], next_after_seq: 1, event_count: 1, terminal: false });
    await streamEnded;
  },
  saveSkillRunReport: async (runId: string) => {
    saved.push(runId);
    return { saved: true, report_id: runId, report_kind: "item" };
  },
  uploadCaseFiles: async () => [],
  listSkills: async () => [],
};
mock("@/lib/api", apiStubs);
mock("@/lib/hospital-api", apiStubs);

mock("@/lib/patient-record-refresh", { prepareRecordInputs: async () => [], refreshNotice: () => "" });

const skill = { skill_id: "agent", skill_name: "用药检查", skill_kind: "prompt", status: "published", runnable_version_id: "agent-v1", can_run: true };
const patient = {
  encounter_id: "p1", uploaded_by: "pharmacist", hospital: "测试医院", source: "his",
  display_summary: "患者甲", encounter_time: "2026-11-01", created_at: "2026-11-01", revision: 1,
  identifier_summary: [], latest_active_version_id: "v-p1", default_readable_version_id: "v-p1",
  clinical_context: { admission_status: "inpatient" as const },
};

const { AgentConversation } = require("./AgentConversation");

test("finished run streams its report body into the conversation, chunk by chunk", async () => {
  try {
    render(<AgentConversation patient={patient as any} skill={skill as any} canWrite patientReady
      onFinished={() => {}} onOpenRunPage={() => {}} />);

    await waitFor(() => assert.ok(screen.getByRole("button", { name: "发送消息" })));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "发送消息" })); });
    // 订阅要等发送、建轮次、取配置等几步异步后才建立，机器忙时会超过默认 1 秒。
    await waitFor(() => assert.ok(stream, "订阅建立后用例才有分片可发"), { timeout: 5000 });

    // 运行中：模型正在写的正文逐字出现，标明"生成中"，不再只有"正在回答…"。
    await act(async () => { stream!.onDraft?.({ text: "出院带药：碳酸", round: 1 }); });
    await waitFor(() => assert.ok(screen.getByText(/出院带药：碳酸/)));
    assert.ok(screen.getByText(/生成中，完成后以核对后的结果为准/));
    assert.equal(screen.queryByText(/正在回答…/), null);
    await act(async () => { stream!.onDraft?.({ text: "出院带药：碳酸钙D3片", round: 1 }); });
    await waitFor(() => assert.ok(screen.getByText(/出院带药：碳酸钙D3片/)));

    // 终态已到、正文未到：先显示"正在整理报告"，不能直接跳到"完整结果见报告"。
    await act(async () => {
      stream!.onUpdate({ status: "success", events: [], next_after_seq: 2, event_count: 2, terminal: true, report_chars: 18 });
    });
    await waitFor(() => assert.ok(screen.getByText(/正在整理报告/)));
    assert.equal(screen.queryByText(/第一段报告正文。/), null);
    // 终态一到草稿就撤下：读者看到的答案只来自核对后的报告。
    assert.equal(screen.queryByText(/出院带药：碳酸钙D3片/), null);
    assert.equal(screen.queryByText(/生成中，完成后以核对后的结果为准/), null);
    // 终态之后迟到的草稿不能再冒出来。
    await act(async () => { stream!.onDraft?.({ text: "迟到的草稿", round: 2 }); });
    assert.equal(screen.queryByText(/迟到的草稿/), null);

    // 第一个分片到位：正文出现在对话里，并带着"报告整理中"的进行中提示。
    await act(async () => { stream!.onReportDelta?.({ text: "第一段报告正文。", seq: 0, done: false }); });
    await waitFor(() => assert.ok(screen.getByText(/第一段报告正文。/)));
    assert.ok(screen.getByText(/报告整理中，完成后以完整报告为准/));

    // done 之后进入完成态：正文保留，底部只给「保存报告」——不自动存进报告表。
    await act(async () => { stream!.onReportDelta?.({ text: "", seq: 1, done: true }); });
    await waitFor(() => assert.equal(screen.queryByText(/报告整理中，完成后以完整报告为准/), null));
    assert.ok(screen.getByText(/第一段报告正文。/));
    assert.equal(saved.length, 0, "正文不能自己落库");
    assert.ok(screen.getByRole("button", { name: "保存报告" }));

    // 点一下才存进报告表，存过之后换成入口链接，不再让人重复点。
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "保存报告" })); });
    await waitFor(() => assert.deepEqual(saved, ["run-1"]));
    await waitFor(() => assert.ok(screen.getByRole("link", { name: /已保存到报告/ })));
    assert.equal(screen.queryByRole("button", { name: "保存报告" }), null);
  } finally {
    await act(async () => { endStream?.(); });
    cleanup();
  }
});

test("reopened conversation shows each finished turn's report body, not a link stub", async () => {
  // 关掉页面再打开：没有订阅、没有流，历史里的报告正文必须照样在对话里。
  historyTurns = [{
    run_id: "run-old-1",
    status: "success",
    question: "看下 PPI 使用情况",
    conclusion: "待人工判断",
    report: "病历分析报告\n本次核查按用户指定的PPI使用情况开展。",
    saved: true,
  }];
  try {
    render(<AgentConversation patient={patient as any} skill={skill as any} canWrite patientReady
      onFinished={() => {}} onOpenRunPage={() => {}} />);

    await waitFor(() => assert.ok(screen.getByText(/本次核查按用户指定的PPI使用情况开展。/)));
    assert.equal(screen.queryByText(/完整结果见报告/), null);
    assert.equal(screen.queryByText(/^待人工判断$/), null);
    // 已经存过的轮次不再给按钮，只给报告入口。
    assert.ok(screen.getByRole("link", { name: /已保存到报告/ }));
    assert.equal(screen.queryByRole("button", { name: "保存报告" }), null);
  } finally {
    historyTurns = [];
    cleanup();
  }
});

test("a turn that stopped early says why, instead of a blank answer", async () => {
  // 失败的那一轮不能只留一句“没有正文”——读者要看得懂为什么停。
  historyTurns = [{
    run_id: "run-failed-1",
    status: "failed",
    question: "分析",
    conclusion: "",
    report: "",
    error: "tool runtime failed: llm_stream_content_idle_timeout",
  }];
  try {
    render(<AgentConversation patient={patient as any} skill={skill as any} canWrite patientReady
      onFinished={() => {}} onOpenRunPage={() => {}} />);

    await waitFor(() => assert.ok(screen.getByText(/模型连续几次都没返回内容/)));
    assert.equal(screen.queryByText(/这一轮没有生成报告正文/), null);
  } finally {
    historyTurns = [];
    cleanup();
  }
});
