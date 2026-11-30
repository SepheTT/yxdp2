"use client";

import Link from "next/link";
import { ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiRequestError, getSkillRunConfigV2, getUnifiedSkillRunDetail, getUnifiedSkillRunProgress, uploadCaseFiles, type SkillItem, type SkillRunConfigV2, type SkillRunProgressEvent } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import {
  createSkillConversationTurn,
  listSkillConversationTurns,
  saveSkillRunReport,
  streamSkillRunProgress,
} from "@/lib/hospital-api";
import { prepareRecordInputs, refreshNotice } from "@/lib/patient-record-refresh";
import { isTerminalSkillRunStatus, getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import { decisionUserFields, RunValueInput } from "@/components/skill-run/GeneralInputFields";
import { ChatInputArea } from "@/components/chat/ChatInputArea";
import SupplementaryFilesControl, {
  supplementaryRequest, type SupplementarySelection,
} from "@/components/skill-run/SupplementaryFilesControl";
import {
  isWorkflowV2RunConfig, workflowV2DefaultValues, workflowV2InvalidNumberFields,
  workflowV2MissingFields, workflowV2RunFields, workflowV2UploadPlan,
  type WorkflowV2FileSelection, type WorkflowV2Resources,
} from "@/components/skill-run/workflow-v2-run-form";
import type { MaterialFile } from "@/components/skill-run/skill-run-launch";
import { mergeProgressEvents } from "@/lib/run-progress-events";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { ReportMarkdown } from "@/components/medcases/ReportCitationCards";
import { ExecutionTimeline, type ExecutionStep, type ExecutionStatus } from "@/components/chat/ExecutionTimeline";
import { cn } from "@/lib/utils";
import { patientRecordDisplay } from "@/lib/patient-records";
import styles from "./workstation.module.css";

const MAX_VISIBLE_STEPS = 10;
const PRIMARY_TEXT_KEYS = ["focus_scope", "focus", "question", "input"];

/**
 * 本地工位只放本机文件；同步上游后该选择类型也可能带 MaterialFile（上游材料清单）。
 * 这里只上传其中还没上传过的本机文件，已上传（只有 fileId）的跳过。
 */
function selectedLocalFiles(entries: Array<File | MaterialFile>): File[] {
  return entries
    .map((entry) => ("status" in entry ? entry.localFile : entry))
    .filter((file): file is File => Boolean(file));
}

type ConfigState = { key: string; config: SkillRunConfigV2 | null; loading: boolean; error: string };
type Turn = {
  runId: string;
  question: string;
  status: string;
  events: SkillRunProgressEvent[];
  /** Finished report body, replayed by the server in chunks after the run ends. */
  report: string;
  reportDone: boolean;
  /** The terminal event announced a report replay, so wait instead of showing a verdict. */
  reportExpected: boolean;
  /** Text the model is writing right now: display only, replaced by the checked report. */
  draft?: string;
  conclusion: string;
  finished: boolean;
  /** The run's report is already in the report table (saved by an explicit click). */
  saved?: boolean;
  saving?: boolean;
  /** Why this turn stopped short, when it did. */
  error?: string;
};

/** 失败原因用读者能懂的话说；认不出的原样留一句。 */
function failureText(error: string): string {
  if (error.includes("llm_stream_content_idle_timeout") || error.includes("llm_stream_deadline")) {
    return "本次未完成：模型连续几次都没返回内容，已自动停下，可以直接重试。";
  }
  if (error.includes("tool_call_incomplete_finish_reason")) {
    return "本次未完成：模型输出被截断，已自动停下，可以直接重试。";
  }
  if (error.includes("llm_call_deadline") || error.includes("timeout")) {
    return "本次未完成：调用超时，已自动停下，可以直接重试。";
  }
  return `本次未完成：${error.slice(0, 120)}`;
}

const errorText = (reason: unknown, fallback: string) =>
  reason instanceof Error && reason.message ? reason.message : fallback;

/** 一步的状态。工具调用失败只是模型自己接着要处理的一步（换参数重试），
 * 整轮未必没做成；给它黄三角提示，不拿红叉吓人。 */
function stepStatus(event: SkillRunProgressEvent): ExecutionStatus {
  const status = event.status;
  if (status === "done" || status === "success" || status === "succeeded") return "success";
  if (status === "failed" || status === "error") {
    // 主线时间线没有 warning 状态；工具调用失败按“降级”显示（黄色），不按失败红叉。
    return event.event_type === "tool_call_failed" ? "degraded" : "failed";
  }
  if (status === "cancelled" || status === "cancel_requested") return "cancelled";
  if (status === "blocked") return "degraded";
  return "running";
}

/** The chat page's activity card: collapsed once the turn is done. */
function TurnActivity({ turn }: { turn: Turn }) {
  const [open, setOpen] = useState(!turn.finished);
  useEffect(() => { if (turn.finished) setOpen(false); }, [turn.finished]);
  if (!turn.events.length) return null;
  const steps: ExecutionStep[] = turn.events.map((event) => ({
    id: event.seq,
    title: event.title,
    summary: event.summary || undefined,
    status: stepStatus(event),
    durationMs: event.duration_ms ?? undefined,
  }));
  return <div className="mb-2">
    <button type="button" aria-expanded={open}
      className="flex items-center gap-1 text-xs text-[#7d8da6]"
      onClick={() => setOpen((value) => !value)}>
      {open ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />}
      {turn.finished ? `执行过程 · ${steps.length} 步` : "正在执行…"}
    </button>
    {open ? <div className="mt-2"><ExecutionTimeline steps={steps} /></div> : null}
  </div>;
}

/**
 * One conversation thread with a sub-agent, served by the dedicated
 * `/skill-conversations` entry.
 *
 * Each turn is one existing background run: the entry binds the record and
 * queues it, and this panel subscribes to the run's durable progress log. The
 * finished report still lands in the middle list.
 */
export function AgentConversation({ skill, patient, canWrite, patientReady, onFinished, onOpenRunPage }: {
  skill: SkillItem;
  patient: PatientRecordEncounter;
  canWrite: boolean;
  patientReady: boolean;
  onFinished: () => void;
  onOpenRunPage: () => void;
}) {
  const encounterId = patient.encounter_id;
  const versionId = patient.default_readable_version_id || "";
  const key = `${encounterId}:${versionId}:${skill.skill_id}`;
  const [configState, setConfigState] = useState<ConfigState>({ key: "", config: null, loading: true, error: "" });
  const [inputs, setInputs] = useState<Record<string, string | boolean>>({});
  const [files, setFiles] = useState<WorkflowV2FileSelection>({});
  const [supplementary, setSupplementary] = useState<SupplementarySelection[]>([]);
  const [composer, setComposer] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loadedKey, setLoadedKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const logRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const finishedRuns = useRef(new Set<string>());
  const finishedCallback = useRef(onFinished);
  const alive = useRef(true);
  useEffect(() => { finishedCallback.current = onFinished; }, [onFinished]);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  // Host-owned run config: it decides the fields, not this panel.
  useEffect(() => {
    let live = true;
    setConfigState((previous) => previous.key === key
      ? { ...previous, loading: true, error: "" }
      : { key, config: null, loading: true, error: "" });
    void getSkillRunConfigV2(skill.skill_id, skill.runnable_version_id).then((config) => {
      if (live) setConfigState({ key, config, loading: false, error: "" });
    }).catch((reason) => {
      if (live) setConfigState({ key, config: null, loading: false, error: errorText(reason, "运行配置加载失败") });
    });
    return () => { live = false; };
  }, [key, skill.skill_id, skill.runnable_version_id]);

  const config = configState.key === key ? configState.config : null;
  const configLoading = configState.key !== key || configState.loading;
  const flow = Boolean(config && isWorkflowV2RunConfig(config));
  const workflowFields = config && flow ? workflowV2RunFields(config) : [];
  const decisionFields = config ? decisionUserFields(config.input_schema?.fields) : [];
  const rawFields = config ? (flow
    ? (workflowFields as unknown as Array<Record<string, unknown>>)
    : (config.input_schema?.fields || [])) : [];
  const textFields = rawFields.filter((field) => ["text", "textarea"].includes(String(field.type || "")));
  const primaryKey = PRIMARY_TEXT_KEYS.find((name) => rawFields.some((field) => String(field.key) === name))
    || String(textFields[0]?.key || "");
  const primaryField = rawFields.find((field) => String(field.key) === primaryKey);
  const detailFields = rawFields.filter((field) => String(field.key) !== primaryKey);
  const inlineUnsupported = Boolean(config && (
    config.skill_scope === "case"
    || config.table_review_profile
    || config.table_batch_entry
    || config.table_object_skill
  ));

  // Form defaults and durable history for this patient/skill/record version.
  useEffect(() => {
    if (!config || configState.key !== key) return;
    const defaults = flow
      ? workflowV2DefaultValues(workflowV2RunFields(config))
      : Object.fromEntries((config.input_schema?.fields || []).map((field) => [String(field.key),
        field.type === "switch" ? Boolean(field.defaultValue) : String(field.defaultValue ?? "")]));
    setInputs(defaults);
    setFiles({});
    setSupplementary([]);
    setComposer("");
    setNotice("");
    setTurns([]);
    setLoadedKey("");
    let live = true;
    void listSkillConversationTurns(skill.skill_id, encounterId, versionId).then(({ items }) => {
      if (!live) return;
      const historyTurns: Turn[] = items.map((item) => ({
        runId: item.run_id,
        question: item.question,
        status: item.status,
        events: [],
        report: item.report || "",
        reportDone: true,
        reportExpected: false,
        conclusion: item.conclusion || "",
        finished: isTerminalSkillRunStatus(item.status),
        saved: Boolean(item.saved),
        error: item.error || "",
      }));
      // A turn submitted while history was loading stays: it is newer than the read.
      setTurns((previous) => {
        const known = new Set(historyTurns.map((turn) => turn.runId));
        return [...historyTurns, ...previous.filter((turn) => !known.has(turn.runId))];
      });
      setLoadedKey(key);
    }).catch((reason) => {
      if (!live) return;
      setLoadedKey(key);
      setNotice(errorText(reason, "读取会话历史失败，请稍后重试。"));
    });
    return () => { live = false; };
  }, [configState.key, config?.selected_version_id, key, flow, encounterId, versionId, skill.skill_id]);

  const active = loadedKey === key ? turns.find((turn) => turn.runId && !turn.finished) : undefined;
  // The subscription outlives the run's end: the finished report is replayed to
  // this reader afterwards, so it must survive the turn switching to 已完成.
  const watchingRunId = active?.runId
    || (loadedKey === key ? turns.find((turn) => turn.runId && !turn.reportDone)?.runId : undefined)
    || "";

  useEffect(() => {
    const node = logRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [turns, loadedKey]);

  // Read-only subscription: the run keeps executing in its worker.
  useEffect(() => {
    if (!watchingRunId || loadedKey !== key) return;
    const runId = watchingRunId;
    let cancelled = false;
    let settling = false;
    let sawTerminal = false;
    const controller = new AbortController();
    let retry: number | null = null;

    const updateTurn = (patch: Partial<Turn>) => {
      setTurns((previous) => previous.map((turn) => turn.runId === runId ? { ...turn, ...patch } : turn));
    };
    const mergeEvents = (incoming: SkillRunProgressEvent[]) => {
      setTurns((previous) => previous.map((turn) => turn.runId === runId
        ? { ...turn, events: mergeProgressEvents(turn.events, incoming) }
        : turn));
    };

    const settle = async () => {
      if (settling) return;
      settling = true;
      try {
        const detail = await getUnifiedSkillRunDetail(runId);
        if (!cancelled) updateTurn({
          status: detail.status,
          ...(isTerminalSkillRunStatus(detail.status) ? { finished: true } : {}),
        });
      } catch { /* the durable progress read still owns the status */ }
      try {
        const history = await listSkillConversationTurns(skill.skill_id, encounterId, versionId);
        const row = history.items.find((item) => item.run_id === runId);
        if (!cancelled && row) updateTurn({ conclusion: row.conclusion || "", error: row.error || "" });
      } catch { /* the middle report list will retry */ }
      if (!cancelled && !finishedRuns.current.has(runId)) {
        finishedRuns.current.add(runId);
        finishedCallback.current();
      }
      settling = false;
    };

    // A dropped replay keeps the text that arrived and stops the caret; the
    // turn stays 已完成 instead of spinning on a report that will not resume.
    const stopCaret = () => setTurns((previous) => previous.map((turn) => turn.runId === runId && !turn.reportDone
      ? { ...turn, reportDone: true, ...(turn.report ? {} : { reportExpected: false }) }
      : turn));
    const applyReportDelta = (delta: { text: string; seq: number; done: boolean }) => setTurns((previous) => previous
      .map((turn) => turn.runId === runId
        ? { ...turn, reportDone: delta.done,
          // A replay always starts at chunk 0: a reconnect restarts the text
          // instead of appending a second copy of it.
          report: delta.done ? turn.report : delta.seq === 0 ? delta.text : turn.report + delta.text }
        : turn));
    // A finished run's report body only exists in the replay: a reader that
    // attached after the end, or fell back to polling, still gets it from the
    // same stream instead of being left with a link to the report page.
    const replayReport = async () => {
      try {
        await streamSkillRunProgress(runId, {
          signal: controller.signal,
          onUpdate: (update) => { if (update.report_chars) updateTurn({ reportExpected: true }); },
          onReportDelta: (delta) => { if (!cancelled) applyReportDelta(delta); },
        });
      } catch { /* keep whatever arrived; settle() still reads the verdict */ }
      if (!cancelled) stopCaret();
    };

    const poll = async () => {
      try {
        const snapshot = await getUnifiedSkillRunProgress(runId);
        if (cancelled) return;
        updateTurn({ status: snapshot.status, ...(isTerminalSkillRunStatus(snapshot.status) ? { finished: true } : {}) });
        mergeEvents(snapshot.events);
        if (isTerminalSkillRunStatus(snapshot.status)) { await replayReport(); await settle(); return; }
      } catch { /* keep retrying while the run is not terminal */ }
      if (!cancelled) retry = window.setTimeout(() => void poll(), 3000);
    };

    void (async () => {
      try {
        const snapshot = await getUnifiedSkillRunProgress(runId);
        if (cancelled) return;
        updateTurn({ status: snapshot.status, ...(isTerminalSkillRunStatus(snapshot.status) ? { finished: true } : {}) });
        mergeEvents(snapshot.events);
        if (isTerminalSkillRunStatus(snapshot.status)) { await replayReport(); await settle(); return; }
        await streamSkillRunProgress(runId, {
          afterSeq: snapshot.next_after_seq,
          signal: controller.signal,
          onUpdate: (update) => {
            if (cancelled) return;
            sawTerminal = sawTerminal || update.terminal;
            updateTurn({ status: update.status, ...(update.terminal ? { finished: true, draft: "" } : {}),
              ...(update.report_chars ? { reportExpected: true } : {}) });
            mergeEvents(update.events);
            if (update.terminal) void settle();
          },
          onDraft: (draft) => {
            if (cancelled || sawTerminal) return;
            setTurns((previous) => previous.map((turn) => turn.runId === runId && !turn.finished
              ? { ...turn, draft: draft.text } : turn));
          },
          onReportDelta: (delta) => {
            if (cancelled) return;
            applyReportDelta(delta);
          },
        });
        if (cancelled) return;
        // A replay that ended early is a dropped connection, not a shorter
        // report: keep what arrived and stop the caret instead of spinning.
        stopCaret();
        if (sawTerminal) await settle();
        else void poll();
      } catch {
        // A proxy/timeout can end the stream; the durable poll resumes it.
        if (!cancelled) { stopCaret(); void poll(); }
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
      if (retry !== null) window.clearTimeout(retry);
    };
  }, [watchingRunId, encounterId, key, loadedKey, skill.skill_id, versionId]);

  function setInput(name: string, value: string | boolean) {
    setInputs((previous) => ({ ...previous, [name]: value }));
  }

  // 正文已经跑出来了，存不存进报告表由人定：点一下才落库，重复点是幂等的。
  async function saveReport(turn: Turn) {
    if (turn.saving || turn.saved) return;
    const patch = (value: Partial<Turn>) => setTurns((previous) => previous
      .map((item) => item.runId === turn.runId ? { ...item, ...value } : item));
    patch({ saving: true });
    try {
      await saveSkillRunReport(turn.runId);
      if (alive.current) patch({ saving: false, saved: true });
    } catch (reason) {
      if (!alive.current) return;
      patch({ saving: false });
      setNotice(errorText(reason, "保存报告失败，请重试。"));
    }
  }

  async function submit() {
    if (!config || !canWrite || !patientReady || busy || active) return;
    const question = composer.trim();
    if (!question && primaryField) { setNotice("请先填写要问的内容。"); return; }
    setBusy(true);
    setNotice("");
    try {
      const resource = { encounter_id: encounterId, version_id: versionId };
      const resources: WorkflowV2Resources = {};
      for (const field of rawFields) {
        const type = String(field.type || "");
        if (type === "encounter" || type === "list<encounter>") {
          resources[String(field.key)] = type === "encounter" ? resource : [resource];
        }
      }
      const submittedInputs: Record<string, unknown> = { ...inputs };
      for (const field of rawFields) {
        const type = String(field.type || "");
        if (type === "encounter" || type === "list<encounter>") delete submittedInputs[String(field.key)];
      }
      const inputFiles: string[] = [];
      if (flow) {
        const strings = Object.fromEntries(Object.entries(inputs).map(([name, value]) => [name, String(value)]));
        const missing = workflowV2MissingFields(workflowV2RunFields(config), strings, files, resources);
        if (missing.length) throw new Error(`请先填写：${missing.map((field) => field.label).join("、")}`);
        if (workflowV2InvalidNumberFields(workflowV2RunFields(config), strings).length) throw new Error("请核对数字输入。");
        const plan = workflowV2UploadPlan(workflowV2RunFields(config), files);
        const uploaded = plan.files.length ? await uploadCaseFiles(plan.files) : [];
        inputFiles.push(...uploaded);
        let cursor = 0;
        for (const entry of plan.counts) {
          const ids = uploaded.slice(cursor, cursor + entry.count);
          cursor += entry.count;
          if (!ids.length) continue;
          submittedInputs[entry.key] = entry.type === "file" ? ids[0] : ids;
        }
      } else {
        for (const field of rawFields) {
          const name = String(field.key);
          const type = String(field.type || "");
          if (type === "file" || type === "list<file>") {
            const chosen = selectedLocalFiles(files[name] || []);
            if (field.required && !chosen.length) throw new Error(`请上传：${String(field.label || name)}`);
            if (chosen.length) {
              const ids = await uploadCaseFiles(chosen);
              inputFiles.push(...ids);
              submittedInputs[name] = type === "file" ? ids[0] : ids;
            }
            continue;
          }
          if (type === "encounter") continue;
          const value = inputs[name];
          if (field.required && type !== "switch" && !String(value ?? "").trim()) {
            throw new Error(`请先填写：${String(field.label || name)}`);
          }
        }
        const attached = selectedLocalFiles(files._attachments || []);
        if (config.launch_contract?.requires_upload && !attached.length) throw new Error("请上传本次运行需要的文件。");
        if (attached.length) inputFiles.push(...await uploadCaseFiles(attached));
      }
      const recordField = rawFields.some((field) => field.type === "encounter");
      const checked = await prepareRecordInputs({ record: resource });
      const blocked = checked.map(refreshNotice).filter(Boolean);
      if (checked.some((result) => result.status === "updated")) {
        setNotice(blocked.join(" ") || "院内数据有更新，请稍后重试。");
        return;
      }
      if (blocked.length) setNotice(blocked.join(" "));
      const result = await createSkillConversationTurn({
        skill_id: skill.skill_id,
        skill_version_id: config.selected_version_id || skill.runnable_version_id || undefined,
        encounter_id: encounterId,
        version_id: versionId,
        content: question,
        inputs: submittedInputs,
        input_files: inputFiles,
        supplementary_files: recordField ? supplementaryRequest(supplementary) as Array<Record<string, unknown>> : undefined,
      });
      setTurns((previous) => [...previous, {
        runId: result.run_id,
        question: question || "本次运行",
        status: result.status || "queued",
        events: [],
        report: "",
        reportDone: false,
        reportExpected: false,
        conclusion: "",
        finished: false,
        saved: false,
        error: "",
      }]);
      setComposer("");
      setFiles({});
      setSupplementary([]);
    } catch (reason) {
      if (reason instanceof ApiRequestError && reason.status === 503 && reason.error_code === "skill_runs_create_disabled") {
        setNotice("运行服务正在维护，暂不接受新运行，请稍后再试。");
      } else {
        setNotice(errorText(reason, "提问未提交，请重试。"));
      }
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  if (!canWrite) return <p className={styles.note}>当前账号只读，开始问答需要成员权限。</p>;
  if (!patientReady) return <p className={styles.note}>这位患者的病历尚未就绪，暂时不能提问。</p>;
  if (configLoading) return <p role="status" className={styles.note}>正在读取该智能体的运行配置…</p>;
  if (configState.error) return <p role="alert" className={styles.error}>{configState.error}</p>;
  if (!config) return <p className={styles.note}>未能读取该智能体的运行配置。</p>;
  if (config.can_run === false) {
    return <div className={styles.agentRailDetail}>
      <p className={styles.note}>{config.block_message || config.block_reason || "这个智能体当前不可运行。"}</p>
      <button type="button" className={styles.textBtn} onClick={onOpenRunPage}>在运行页查看</button>
    </div>;
  }
  if (inlineUnsupported) {
    return <div className={styles.agentRailDetail}>
      <p className={styles.note}>这个智能体需要选择表格/多份材料并核对列对应，请在运行页填写。</p>
      <button type="button" className={styles.primaryBtn} onClick={onOpenRunPage}>打开运行页</button>
    </div>;
  }

  return <div className={styles.agentRailDetail} aria-label={`与 ${skill.skill_name} 的问答`}>
    <div ref={logRef} className="max-h-[55vh] space-y-4 overflow-y-auto pr-1" aria-live="polite">
      {loadedKey === key && turns.length ? turns.map((turn) => <div key={turn.runId} className="space-y-2.5">
        <div className="flex justify-end">
          <div className="max-w-[92%] rounded-[17px] bg-[#eef5ff] px-[17px] py-[10px] text-left text-[14px] leading-[1.65] text-[#23385c]">
            {turn.question || "本次运行"}
          </div>
        </div>
        <div className="flex justify-start">
          <div className="min-w-0 flex-1">
            <div className="mb-1 flex items-center gap-2 text-xs text-[#7d8da6]">
              <strong className="text-[#23385c]">{skill.skill_name}</strong>
              {turn.status ? <span className={cn(turn.finished ? styles.tagNeutral : styles.tagOk)}>
                {getSkillRunStatusMeta(turn.status).label}
              </span> : null}
            </div>
            <div className="min-w-0 text-sm leading-7 text-foreground">
              <TurnActivity turn={turn} />
              {turn.finished
                ? (turn.report
                  ? <div>
                    {!turn.reportDone
                      ? <p className="mb-1 text-[11px] text-[#9aa8bf]">报告整理中，完成后以完整报告为准</p>
                      : null}
                    <ReportMarkdown content={turn.report} className="prose prose-sm max-w-none break-words" />
                    {!turn.reportDone
                      ? <span className="ml-0.5 inline-block h-4 w-[2px] animate-pulse bg-[#5b6b85] align-text-bottom" aria-hidden="true" />
                      : null}
                  </div>
                  : turn.conclusion
                    ? <MarkdownRenderer content={turn.conclusion} className="prose prose-sm max-w-none break-words" />
                    : turn.reportExpected && !turn.reportDone
                      ? <p className="flex items-center gap-2 text-[#7d8da6]"><Loader2 className="size-3.5 animate-spin" aria-hidden="true" />正在整理报告…</p>
                      : turn.error
                        ? <p className="text-muted-foreground">{failureText(turn.error)}</p>
                        : <p className="text-muted-foreground">这一轮没有生成报告正文。</p>)
                : turn.draft
                  ? <div>
                    <p className="mb-1 text-[11px] text-[#9aa8bf]">生成中，完成后以核对后的结果为准</p>
                    <MarkdownRenderer content={turn.draft} className="prose prose-sm max-w-none break-words text-[#5b6b85]" />
                    <span className="ml-0.5 inline-block h-4 w-[2px] animate-pulse bg-[#5b6b85] align-text-bottom" aria-hidden="true" />
                  </div>
                  : <p className="flex items-center gap-2 text-[#7d8da6]">
                    <span className="flex gap-1" aria-hidden="true">
                      <span className="size-1.5 animate-bounce rounded-full bg-[#9db4d6] [animation-delay:-0.3s]" />
                      <span className="size-1.5 animate-bounce rounded-full bg-[#9db4d6] [animation-delay:-0.15s]" />
                      <span className="size-1.5 animate-bounce rounded-full bg-[#9db4d6]" />
                    </span>
                    正在回答…
                  </p>}
              {/* 只给报告入口：运行详情是中间过程，不给读者看，也不当报告入口。 */}
              {turn.finished && turn.report ? <div className="mt-2 flex flex-wrap items-center gap-3 text-xs">
                {turn.saved
                  ? <Link className="text-[#3c62a0] hover:underline"
                    href={`/med-cases/reports?report_id=${encodeURIComponent(turn.runId)}&report_kind=item`}>
                    已保存到报告
                  </Link>
                  : <button type="button" disabled={turn.saving}
                    className="rounded-md border border-[var(--ws-line-soft)] px-2.5 py-1 text-xs text-[#23385c] hover:bg-[#eef5ff] disabled:opacity-60"
                    onClick={() => void saveReport(turn)}>
                    {turn.saving ? "保存中…" : "保存报告"}
                  </button>}
              </div> : null}
            </div>
          </div>
        </div>
      </div>) : <div className="flex justify-start">
        <div className="min-w-0 flex-1">
          <div className="mb-1 text-xs text-[#7d8da6]"><strong className="text-[#23385c]">{skill.skill_name}</strong></div>
          <p className="text-sm leading-7 text-foreground">
            已绑定{patientRecordDisplay(patient).title}的病历。直接提问即可，例如“本次用药需要重点关注什么？”
          </p>
        </div>
      </div>}
      {notice ? <p role="alert" className={styles.error}>{notice}</p> : null}
    </div>

    <div className="sticky bottom-0 z-10 space-y-2 border-t border-[var(--ws-line-soft)] bg-white pt-2">
      {!active && (detailFields.length || decisionFields.length) ? <details className="rounded border border-[var(--ws-line-soft)] px-2 py-1.5">
        <summary className="cursor-pointer text-xs text-[var(--ws-txt2)]">本次运行输入</summary>
        <div className="mt-2 space-y-2">
          {detailFields.map((field) => {
            const name = String(field.key);
            const type = String(field.type || "");
            if (type === "encounter" || type === "list<encounter>") {
              return <p key={name} className="text-xs text-[var(--ws-txt2)]">
                {String(field.label || name)}：{patientRecordDisplay(patient).title}
                {type === "list<encounter>" ? "（本次只带入这一位患者）" : ""}
              </p>;
            }
            if (type === "file" || type === "list<file>") {
              return <label key={name} className="block space-y-1 text-xs font-medium">
                {String(field.label || name)}{field.required ? " *" : ""}
                <input type="file" multiple={type === "list<file>"} className="block w-full text-xs"
                  onChange={(event) => setFiles((previous) => ({ ...previous, [name]: Array.from(event.target.files || []) }))} />
              </label>;
            }
            return <div key={name} className="space-y-1">
              <label className="block text-xs font-medium" htmlFor={`rail-${name}`}>
                {String(field.label || name)}{field.required ? " *" : ""}
              </label>
              <RunValueInput id={`rail-${name}`} field={{ ...field, type: flow && type === "text" ? "textarea" : type }}
                value={inputs[name]} onChange={(value) => setInput(name, value)} />
              {field.description ? <p className="text-xs text-[var(--ws-txt3)]">{String(field.description)}</p> : null}
            </div>;
          })}
          {flow ? decisionFields.map((field) => {
            const name = String(field.key);
            return <div key={name} className="space-y-1">
              <label className="block text-xs font-medium" htmlFor={`rail-decision-${name}`}>
                {String(field.label || name)}{field.required ? " *" : ""}
              </label>
              <RunValueInput id={`rail-decision-${name}`} field={field} value={inputs[name]}
                onChange={(value) => setInput(name, value)} />
              {field.description ? <p className="text-xs text-[var(--ws-txt3)]">{String(field.description)}</p> : null}
            </div>;
          }) : null}
          {!flow && !rawFields.some((field) => field.type === "encounter")
            && (config.launch_contract?.accepts_file_types?.length || config.launch_contract?.requires_upload)
            ? <label className="block space-y-1 text-xs font-medium">输入文件
              <input type="file" className="block w-full text-xs"
                onChange={(event) => setFiles((previous) => ({ ...previous, _attachments: Array.from(event.target.files || []) }))} />
            </label> : null}
          {!flow && rawFields.some((field) => field.type === "encounter")
            ? <SupplementaryFilesControl value={supplementary} disabled={busy} onChange={setSupplementary} /> : null}
        </div>
      </details> : null}
      <div className="-mx-4 md:-mx-6">
        <ChatInputArea
          // 主线输入框没有 showEntryMenus；documentMode 恰好只隐藏“添加/能力”入口，提示语用同一句。
          documentMode
          documentInputPlaceholder={active ? "正在回答，请稍候…" : `向${skill.skill_name}提问`}
          input={composer}
          onInputChange={(event) => setComposer(event.target.value)}
          onSubmit={(event) => { event.preventDefault(); void submit(); }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void submit();
            }
          }}
          onStop={() => {}}
          status="ready"
          disabled={busy || Boolean(active)}
          skills={[]}
          onSkillSelect={() => {}}
          attachedFiles={[]}
          onFileSelect={() => {}}
          onRemoveFile={() => {}}
          fileInputRef={fileInputRef}
          referencedFiles={[]}
          onOpenReferencePicker={() => {}}
          onRemoveReference={() => {}}
          canSubmit
          hasUploadingFiles={false}
          inputPlaceholder={active ? "正在回答，请稍候…" : `向${skill.skill_name}提问`}
        />
      </div>
    </div>
  </div>;
}
