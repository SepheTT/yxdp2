"use client";

import SupplementaryFilesControl, { supplementaryRequest, type SupplementarySelection } from "../skill-run/SupplementaryFilesControl";
import { isTerminalSkillRunStatus } from "../skill-run/skillRunStatus";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
} from "@/components/ui/dialog";
import {
  cancelSavedVersionPreview,
  getSavedVersionPreview,
  requestSavedVersionPreviewStream,
  type SavedVersionPreviewPayload,
  userHeaders,
  type SavedVersionPreviewDetail,
} from "@/lib/api";
import {
  savedVersionPreviewErrorMessage,
  savedVersionPreviewHttpErrorMessage,
} from "./saved-version-preview-error";
import { Play, Square, Loader2 } from "lucide-react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import type { ModelConfig, StructuredDraftObject } from "./types";
import { AnswerSourcesWithPreview } from "@/components/knowledge-sources/AnswerSourcesWithPreview";
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";

// ─── Types ───────────────────────────────────────────────────────────

type TestRunnerProps = {
  promptTemplate: string;
  inputs: Record<string, string | import("@/components/skill-run/EncounterSelector").EncounterInput | import("@/components/skill-run/EncounterSelector").EncounterInput[] | null>;
  inputFiles?: string[];
  modelConfig: ModelConfig;
  skillId?: string;
  skillVersionId?: string;
  runtimeMode?: "default" | "deep_agent" | "workflow";
  executionProtocol?: "code_block_v1" | "tool_runtime_v1";
  agentPolicyText?: string;
  capabilityType?: string;
  sectionSchema?: StructuredDraftObject;
  factsContract?: StructuredDraftObject;
  reportTemplate?: StructuredDraftObject;
  authoringMeta?: StructuredDraftObject;
  runtimeStatus?: string | null;
  runtimeErrorText?: string | null;
  /** When true, render artifacts inline instead of side panel */
  inlineArtifacts?: boolean;
  /**
   * Opt in to running the *saved* version through the real runtime
   * (`POST /skill-editor/{skill_id}/versions/{version_id}/preview-stream`).
   *
   * Deliberately explicit and default-false: the historical editors test the
   * unsaved draft (prompt template, model config, agent policy, structured
   * drafts), and that route is owner-scoped to `general_flexible`, so deriving
   * this from `skillId && skillVersionId` would silently swap the semantics for
   * every existing editor and break `medical_strict` outright.
   */
  savedVersionPreview?: boolean;
  /**
   * Extra saved-version run options (currently only
   * `external_write_test_mode`). Ignored for the draft test-prompt route, which
   * has no run to attach options to.
   */
  runtimeOptions?: Record<string, unknown>;
  /**
   * Veto a run before it starts. Returning `false` cancels it and leaves the
   * panel untouched, so the caller can open its own confirmation first.
   */
  beforeRun?: () => boolean;
  /**
   * Headless mode: the caller renders the whole workbench (single run entry,
   * step list, step detail, final output) from the persisted preview run, so
   * TestRunner contributes only the streaming request and the owner-scoped
   * polling. Its own controls would otherwise be a second "重新运行" on the
   * same page.
   */
  hideControls?: boolean;
  /**
   * Changing this number starts a run; `0` never runs, so a freshly opened
   * panel stays idle. Headless callers use it as their only run entry; a caller
   * that keeps the controls uses it to resume a run its own confirmation just
   * vetoed through `beforeRun`.
   */
  autoRunToken?: number;
  /**
   * Skip the 600 ms whole-detail poll while the run is in flight.
   *
   * The Workflow V2 workbench reads progress incrementally through
   * `after_seq` events instead, so re-downloading the entire trace on every
   * tick would be exactly the redundant read the frozen plan forbids. The
   * terminal read still happens here, so the final output and its verified
   * sources come from one owner. Default `false` keeps every existing caller
   * byte-for-byte unchanged.
   */
  suppressDetailPolling?: boolean;
  onSavedVersionRunChange?: (snapshot: {
    runId: string | null;
    running: boolean;
    detail: SavedVersionPreviewDetail | null;
    error?: string | null;
  }) => void;
};

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

// ─── Auto-detect artifact type from output ──────────────────────────

type DetectedArtifact = {
  code: string;
  language: string;
  type: "code" | "html" | "markdown";
  title: string;
  /** Original text with the code block stripped (surrounding prose) */
  strippedText?: string;
};

function detectArtifact(text: string): DetectedArtifact | null {
  // 1. Fenced code block — extract and render by language
  const codeMatch = /```(\w*)\n([\s\S]*?)```/.exec(text);
  if (codeMatch) {
    const lang = codeMatch[1].toLowerCase() || "text";
    const code = codeMatch[2];
    const type = lang === "html" ? "html" : lang === "markdown" || lang === "md" ? "markdown" : "code";
    const stripped = text.replace(/```\w*\n[\s\S]*?```/, "").trim();
    return { code, language: lang, type, title: lang === "html" ? "HTML 预览" : `${lang} 代码`, strippedText: stripped || undefined };
  }

  // 2. Rich markdown (tables, headings, lists) — render the whole output as markdown artifact
  const hasTable = /\|.+\|/.test(text) && /\|[-:]+\|/.test(text);
  const hasHeadings = /^#{1,3}\s+/m.test(text);
  const hasList = /^[\s]*[-*]\s+/m.test(text);
  const isMultiline = text.split("\n").length > 3;
  if (isMultiline && (hasTable || hasHeadings || hasList)) {
    return { code: text, language: "markdown", type: "markdown", title: "格式化预览" };
  }

  return null;
}

// ─── Component ───────────────────────────────────────────────────────

export default function TestRunner({
  promptTemplate,
  inputs,
  inputFiles = [],
  modelConfig,
  skillId,
  skillVersionId,
  runtimeMode = "default",
  executionProtocol = "code_block_v1",
  agentPolicyText,
  capabilityType,
  sectionSchema,
  factsContract,
  reportTemplate,
  authoringMeta,
  runtimeStatus,
  runtimeErrorText,
  inlineArtifacts = false,
  savedVersionPreview: savedVersionPreviewEnabled = false,
  runtimeOptions,
  beforeRun,
  hideControls = false,
  autoRunToken = 0,
  suppressDetailPolling = false,
  onSavedVersionRunChange,
}: TestRunnerProps) {
  const [supplementaryBusy, setSupplementaryBusy] = useState(false);
  const [supplementaryFiles, setSupplementaryFiles] = useState<SupplementarySelection[]>([]);
  const hasEncounter = Object.values(inputs).some((v) => v && typeof v === "object" && "encounter_id" in v && "version_id" in v);
  const encounterKey = JSON.stringify(Object.values(inputs).filter((v) => v && typeof v === "object" && "encounter_id" in v));
  useEffect(() => { setSupplementaryFiles((files) => files.map((f) => ({...f,association_confirmed:false}))); }, [encounterKey]);
  const [output, setOutput] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pendingTextRef = useRef("");
  const rafRef = useRef<number | null>(null);
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();
  const [inlineArtifact, setInlineArtifact] = useState<import("@/components/chat/ArtifactPanel").ArtifactPanelData | null>(null);
  const [showRendered, setShowRendered] = useState(true);
  const [ruleScopeText, setRuleScopeText] = useState("");
  const [ruleIdScopeText, setRuleIdScopeText] = useState("");
  const [previewRunId, setPreviewRunId] = useState<string | null>(null);
  const [knowledgeGrounding, setKnowledgeGrounding] = useState<KnowledgeGrounding | null>(null);
  const [knowledgeGroundingState, setKnowledgeGroundingState] = useState<"idle" | "loading" | "loaded" | "unavailable">("idle");

  // Batched text append: accumulate deltas and flush on RAF
  const appendText = useCallback((text: string) => {
    pendingTextRef.current += text;
    if (rafRef.current === null) {
      rafRef.current = requestAnimationFrame(() => {
        const batch = pendingTextRef.current;
        pendingTextRef.current = "";
        rafRef.current = null;
        setOutput((prev) => prev + batch);
      });
    }
  }, []);

  const flushPending = useCallback(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (pendingTextRef.current) {
      const batch = pendingTextRef.current;
      pendingTextRef.current = "";
      setOutput((prev) => prev + batch);
    }
  }, []);

  const run = useCallback(async () => {
    // A caller that owns a precondition for this run gets to stop it before any
    // request leaves the browser. Used for the external-write confirmation: a
    // saved-version run of a Skill bound to a write operation must not start
    // until the user has said whether this is a sample or a real write.
    if (beforeRun && beforeRun() === false) return;
    if (supplementaryBusy) { setError("补充资料正在上传，请稍候再运行"); return; }
    // Reset state
    setOutput("");
    setError(null);
    setRunning(true);
    setInlineArtifact(null);
    setPreviewRunId(null);
    setKnowledgeGrounding(null);

    const savedVersionPreview = savedVersionPreviewEnabled && Boolean(skillId && skillVersionId);
    if (savedVersionPreview) {
      setKnowledgeGroundingState("loading");
      onSavedVersionRunChange?.({ runId: null, running: true, detail: null });
    } else {
      setKnowledgeGroundingState("idle");
    }

    const controller = new AbortController();
    abortRef.current = controller;
    let activeRunId: string | null = null;
    let latestDetail: SavedVersionPreviewDetail | null = null;
    let requestError: string | null = null;
    let pollActive = false;
    let pollPromise: Promise<void> | null = null;
    let receivedTerminalDetail = false;

    function showSavedPreviewDetail(detail: SavedVersionPreviewDetail) {
      setKnowledgeGrounding(detail.knowledge_grounding ?? null);
      setKnowledgeGroundingState("loaded");
      if (detail.status === "failed") {
        setError(savedVersionPreviewErrorMessage(detail.error_text));
      }
    }

    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...userHeaders(),
      };

      if (!savedVersionPreview && runtimeMode === "deep_agent" && !skillId) {
        setError("Deep Agent 测试需要先保存 Skill，再绑定资料文件。");
        setRunning(false);
        return;
      }

      let agentPolicy: Record<string, unknown> | undefined;
      if (!savedVersionPreview && runtimeMode === "deep_agent" && agentPolicyText?.trim()) {
        try {
          agentPolicy = JSON.parse(agentPolicyText);
        } catch {
          setError("Agent Policy JSON 格式无效，请先修正后再测试。");
          setRunning(false);
          return;
        }
      }

      const requestBody: Record<string, unknown> = savedVersionPreview
        ? { inputs, input_files: hasEncounter ? [] : inputFiles, ...(hasEncounter ? { supplementary_files: supplementaryRequest(supplementaryFiles) } : {}), runtime_options: { ...(runtimeOptions ?? {}) } }
        : {
            prompt_template: promptTemplate,
            inputs,
            model_config: modelConfig,
            skill_id: skillId,
            skill_version_id: skillVersionId,
            runtime_mode: runtimeMode,
            execution_protocol: executionProtocol,
            agent_policy: agentPolicy,
          };
      if (!savedVersionPreview && capabilityType !== undefined) {
        requestBody.capability_type = capabilityType;
      }
      if (!savedVersionPreview && sectionSchema !== undefined) {
        requestBody.section_schema = sectionSchema;
      }
      if (!savedVersionPreview && factsContract !== undefined) {
        requestBody.facts_contract = factsContract;
      }
      if (!savedVersionPreview && reportTemplate !== undefined) {
        requestBody.report_template = reportTemplate;
      }
      if (!savedVersionPreview && authoringMeta !== undefined) {
        requestBody.authoring_meta = authoringMeta;
      }
      const ruleCollectionIds = ruleScopeText
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      const ruleIds = ruleIdScopeText
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      if (!savedVersionPreview && (ruleCollectionIds.length > 0 || ruleIds.length > 0)) {
        requestBody.rule_scope = {
          ...(ruleCollectionIds.length > 0 ? { collection_ids: ruleCollectionIds } : {}),
          ...(ruleIds.length > 0 ? { rule_ids: ruleIds } : {}),
        };
      }

      const previewUrl = savedVersionPreview
        ? `${API_BASE}/skill-editor/${encodeURIComponent(skillId!)}/versions/${encodeURIComponent(skillVersionId!)}/preview-stream`
        : `${API_BASE}/skill-editor/test-prompt`;
      const response = savedVersionPreview
        ? await requestSavedVersionPreviewStream(skillId!, skillVersionId!, requestBody as SavedVersionPreviewPayload, controller.signal)
        : await fetch(previewUrl, {
        method: "POST",
        headers,
        body: JSON.stringify(requestBody),
        signal: controller.signal,
      });

      if (!response.ok) {
        const text = await response.text();
        requestError = savedVersionPreviewHttpErrorMessage(response.status, text);
        setError(requestError);
        setRunning(false);
        return;
      }
      const responseRunId = response.headers.get("X-Run-Id");
      if (savedVersionPreview && !responseRunId) requestError = "未收到试跑记录编号，请重新试跑；本次输出不能用于发布。";
      if (responseRunId) {
        activeRunId = responseRunId;
        setPreviewRunId(responseRunId);
        if (savedVersionPreview) {
          onSavedVersionRunChange?.({ runId: responseRunId, running: true, detail: null });
        }
      }

      // Parse AI SDK Data Stream format
      const reader = response.body?.getReader();
      if (!reader) {
        setError("无法读取响应流");
        setRunning(false);
        return;
      }

      if (savedVersionPreview && responseRunId && !suppressDetailPolling) {
        pollActive = true;
        pollPromise = (async () => {
          while (pollActive) {
            try {
              const detail = await getSavedVersionPreview(responseRunId, controller.signal);
              if (!pollActive) return;
              latestDetail = detail;
              if (isTerminalSkillRunStatus(detail.status)) {
                // The saved run has ended even if the streaming connection is still open.
                receivedTerminalDetail = true;
                pollActive = false;
                flushPending();
                if (typeof detail.output === "string") setOutput(detail.output);
                showSavedPreviewDetail(detail);
                setRunning(false);
                onSavedVersionRunChange?.({ runId: responseRunId, running: false, detail });
                void reader.cancel().catch(() => {});
                return;
              }
              onSavedVersionRunChange?.({ runId: responseRunId, running: true, detail });
            } catch {
              // The saved detail may become visible after the response headers.
            }
            if (pollActive) await new Promise((resolve) => setTimeout(resolve, 600));
          }
        })();
      }
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) continue;
          // AI SDK Data Stream: `0:` = text delta, `d:` = finish message
          if (trimmed.startsWith("0:")) {
            try {
              const text = JSON.parse(trimmed.slice(2));
              if (typeof text === "string") {
                appendText(text);
              }
            } catch {
              appendText(trimmed.slice(2));
            }
          } else if (trimmed.startsWith("d:")) {
            try {
              const finish = JSON.parse(trimmed.slice(2));
              if (finish.finishReason === "error") {
                setError("模型生成出错，请检查 Prompt 或模型配置后重试");
              }
            } catch {
              // ignore malformed finish line
            }
          }
        }
      }

      if (receivedTerminalDetail) return;

      // Process remaining buffer
      if (buffer.trim()) {
        const trimmed = buffer.trim();
        if (trimmed.startsWith("0:")) {
          try {
            const text = JSON.parse(trimmed.slice(2));
            if (typeof text === "string") {
              appendText(text);
            }
          } catch {
            appendText(trimmed.slice(2));
          }
        } else if (trimmed.startsWith("d:")) {
          try {
            const finish = JSON.parse(trimmed.slice(2));
            if (finish.finishReason === "error") {
              setError("模型生成出错，请检查 Prompt 或模型配置后重试");
            }
          } catch {
            // ignore
          }
        }
      }

      // Flush any remaining batched text
      flushPending();
      if (savedVersionPreview && responseRunId) {
        pollActive = false;
        await pollPromise;
        try {
          const detail = await getSavedVersionPreview(responseRunId);
          latestDetail = detail;
          showSavedPreviewDetail(detail);
          onSavedVersionRunChange?.({ runId: responseRunId, running: false, detail });
        } catch {
          // A missing detail is not evidence that knowledge was unused.
          setKnowledgeGroundingState("unavailable");
        }
      }
    } catch (err) {
      flushPending();
      if ((err as Error).name === "AbortError") {
        setOutput((prev) => prev + "\n\n[已停止]");
      } else {
        requestError = (err as Error).message || "运行失败";
        setError(requestError);
      }
    } finally {
      pollActive = false;
      await pollPromise;
      setRunning(false);
      abortRef.current = null;
      if (savedVersionPreview && (!latestDetail || !isTerminalSkillRunStatus(latestDetail.status))) {
        if (activeRunId) {
          try {
            latestDetail = await getSavedVersionPreview(activeRunId);
            showSavedPreviewDetail(latestDetail);
          } catch {
            setKnowledgeGroundingState("unavailable");
          }
        }
        onSavedVersionRunChange?.({ runId: activeRunId, running: false, detail: latestDetail, error: requestError });
      }
    }
  }, [
    promptTemplate,
    inputs,
    inputFiles,
    hasEncounter,
    supplementaryFiles,
    supplementaryBusy,
    modelConfig,
    skillId,
    skillVersionId,
    runtimeMode,
    executionProtocol,
    agentPolicyText,
    capabilityType,
    sectionSchema,
    factsContract,
    reportTemplate,
    authoringMeta,
    ruleScopeText,
    appendText,
    flushPending,
    onSavedVersionRunChange,
    savedVersionPreviewEnabled,
    suppressDetailPolling,
    runtimeOptions,
    beforeRun,
  ]);

  // A token change is a run request from the caller: the only run entry for a
  // headless workbench, and the "now you may proceed" for a caller whose
  // confirmation just vetoed one. Callers that never pass a token are
  // unaffected, because 0 never runs.
  useEffect(() => () => { abortRef.current?.abort(); }, []);

  const lastAutoRunRef = useRef(0);
  useEffect(() => {
    if (autoRunToken <= 0 || autoRunToken === lastAutoRunRef.current) return;
    // Start on the next task: development StrictMode mounts, unmounts and
    // remounts effects, and that unmount aborts a request already in flight.
    const timer = setTimeout(() => {
      lastAutoRunRef.current = autoRunToken;
      void run();
    }, 0);
    return () => clearTimeout(timer);
  }, [autoRunToken, run]);

  const stop = useCallback(() => {
    if (previewRunId && savedVersionPreviewEnabled && skillId && skillVersionId) {
      void cancelSavedVersionPreview(previewRunId).catch((caught) => {
        setError(caught instanceof Error ? caught.message : "取消 Preview 失败");
      });
    }
    abortRef.current?.abort();
  }, [previewRunId, savedVersionPreviewEnabled, skillId, skillVersionId]);

  // Auto-detect artifact from output when streaming finishes
  const prevRunningRef = useRef(running);
  useEffect(() => {
    if (prevRunningRef.current && !running && inlineArtifacts && output && !error) {
      const detected = detectArtifact(output);
      if (detected) {
        setInlineArtifact({
          id: `test-${Date.now()}`,
          type: detected.type,
          code: detected.code,
          language: detected.language,
          title: detected.title,
        });
        setShowRendered(true);
      }
    }
    prevRunningRef.current = running;
  }, [running, output, error, inlineArtifacts]);

  // Headless: the caller renders the workbench from the persisted run.
  if (hideControls) return null;

  return (
    <div className="space-y-3">
      {savedVersionPreviewEnabled && hasEncounter && <SupplementaryFilesControl value={supplementaryFiles} onChange={setSupplementaryFiles} onBusyChange={setSupplementaryBusy} disabled={running} />}
      <div className="flex items-center gap-2">
        {running ? (
          <Button
            variant="destructive"
            size="sm"
            onClick={stop}
          >
            <Square className="h-3.5 w-3.5 mr-1.5" />
            停止
          </Button>
        ) : (
          <Button
            size="sm"
            onClick={run}
            disabled={
              !(savedVersionPreviewEnabled && skillId && skillVersionId)
              && (!promptTemplate.trim() || (runtimeMode === "deep_agent" && !skillId))
            }
          >
            <Play className="h-3.5 w-3.5 mr-1.5" />
            测试运行
          </Button>
        )}
        {running && (
          <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
        )}
      </div>

      {runtimeMode === "deep_agent" && (
        <div className="space-y-3">
          <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg space-y-1">
            <div>Deep Agent 测试会自动把当前 Skill 已绑定的文件挂载到 `/input`。</div>
            <div>Prompt 不应再要求用户提供宿主机文件路径；如需路径，请读取 `/input` 中的文件。</div>
            {!skillId && (
              <div className="text-danger-fg">当前是未保存的新 Skill，Deep Agent 测试不可用。</div>
            )}
            {runtimeStatus === "failed" && runtimeErrorText && (
              <div className="text-danger-fg">当前版本运行时未就绪：{runtimeErrorText}</div>
            )}
          </div>
          <div className="space-y-1.5 rounded-md border border-dashed border-border px-3 py-3">
            <div className="text-xs font-medium text-muted-foreground">
              Rule Scope（可选）
            </div>
            <div className="grid gap-2 md:grid-cols-2">
              <div className="space-y-1">
                <div className="text-[11px] font-medium text-muted-foreground">
                  Rule Collections
                </div>
                <Input
                  value={ruleScopeText}
                  onChange={(event) => setRuleScopeText(event.target.value)}
                  placeholder="collection-id-a, collection-id-b"
                />
              </div>
              <div className="space-y-1">
                <div className="text-[11px] font-medium text-muted-foreground">
                  Rule IDs
                </div>
                <Input
                  value={ruleIdScopeText}
                  onChange={(event) => setRuleIdScopeText(event.target.value)}
                  placeholder="rule-0038, rule-0102"
                />
              </div>
            </div>
            <p className="text-xs leading-5 text-muted-foreground">
              可分别用逗号输入 rule collection ids 和 rule ids。填写后，测试运行会按显式 scope 收窄正式 citation registry，而不是只按 capability fallback。
            </p>
          </div>
        </div>
      )}

      {/* Output area — two view modes toggled by 预览/源码 */}
      <div className="rounded-lg border border-border overflow-hidden">
        {/* Tab bar: only show when output is ready */}
        {!running && output && !error && inlineArtifacts && (
          <div className="flex items-center gap-1 px-3 py-1.5 bg-muted border-b border-border" role="tablist">
            <button
              role="tab"
              aria-selected={showRendered}
              className={`text-xs px-3 py-1 rounded-md font-medium transition-colors ${
                showRendered
                  ? "bg-card text-foreground shadow-sm border border-border"
                  : "text-muted-foreground hover:text-foreground"
              }`}
              onClick={() => setShowRendered(true)}
            >
              预览
            </button>
            <button
              role="tab"
              aria-selected={!showRendered}
              className={`text-xs px-3 py-1 rounded-md font-medium transition-colors ${
                !showRendered
                  ? "bg-card text-foreground shadow-sm border border-border"
                  : "text-muted-foreground hover:text-foreground"
              }`}
              onClick={() => setShowRendered(false)}
            >
              源码
            </button>
          </div>
        )}

        {/* Content */}
        <div className="min-h-[120px] max-h-[500px] overflow-auto bg-card">
          {error ? (
            <div className="p-4 text-sm text-danger-fg" role="alert">{error}</div>
          ) : output ? (
            running ? (
              <pre className="p-4 text-sm whitespace-pre-wrap break-words font-mono leading-relaxed text-foreground">
                {output}
              </pre>
            ) : inlineArtifacts && showRendered ? (
              /* Rendered preview: markdown / HTML / code */
              inlineArtifact?.type === "html" ? (
                <iframe
                  srcDoc={`<!DOCTYPE html><html><head><meta charset="utf-8"><style>body{font-family:system-ui,-apple-system,sans-serif;margin:16px;color:#333;line-height:1.6}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ddd;padding:8px;text-align:left}th{background:#f5f5f5}</style></head><body>${inlineArtifact.code}</body></html>`}
                  className="w-full min-h-[300px] border-0 bg-card"
                  sandbox="allow-scripts"
                  title="预览"
                />
              ) : (
                <div className="p-4">
                  <MarkdownRenderer
                    content={output}
                    enableArtifactPanel
                    onOpenArtifact={openArtifact}
                  />
                </div>
              )
            ) : (
              /* Source view: raw text */
              <pre className="p-4 text-sm whitespace-pre-wrap break-words font-mono leading-relaxed text-foreground">
                {output}
              </pre>
            )
          ) : (
            <div className="p-4 text-sm text-muted-foreground flex items-center justify-center h-[120px]">
              {running ? "正在生成..." : "点击「测试运行」查看 AI 输出"}
            </div>
          )}
        </div>
      </div>

      {savedVersionPreviewEnabled && skillId && skillVersionId && !running && output && !error ? (
        knowledgeGroundingState === "loaded" && knowledgeGrounding?.sources?.length && previewRunId ? (
          <AnswerSourcesWithPreview
            grounding={knowledgeGrounding}
            owner={generalRunKnowledgeSourceOwner(previewRunId)}
          />
        ) : knowledgeGroundingState === "loaded" ? (
          <div className="rounded-lg border bg-secondary/30 px-4 py-3 text-xs text-muted-foreground">
            本次输出未采用知识库资料，因此不展示引用来源。
          </div>
        ) : knowledgeGroundingState === "unavailable" ? (
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-800">
            暂时无法读取本次运行的来源状态，请从运行记录重试查看。
          </div>
        ) : null
      ) : null}

      {/* Artifact side panel (non-inline mode, lg screens) */}
      {!inlineArtifacts && artifactOpen && isLargeScreen && artifactData && (
        <div className="rounded-lg border border-border overflow-hidden">
          <ArtifactPanel data={artifactData} onClose={closeArtifact} />
        </div>
      )}

      {/* Artifact dialog (non-inline mode, small screens) */}
      {!inlineArtifacts && artifactOpen && !isLargeScreen && artifactData && (
        <Dialog open onOpenChange={(open) => { if (!open) closeArtifact(); }}>
          <DialogContent className="max-w-[95vw] h-[90vh] p-0">
            <ArtifactPanel data={artifactData} onClose={closeArtifact} />
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
