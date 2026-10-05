"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, BookOpen, Boxes, Check, CheckCircle2, FileText, GitBranch, Loader2, Paperclip, Server, Sparkles, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import EnhancedFilePicker, {
  ROLE_LABELS,
  type SelectedFileWithRole,
} from "@/components/skill-editor/EnhancedFilePicker";
import {
  ApiRequestError,
  cancelGeneralAuthoringTurn,
  createGeneralAuthoringSession,
  getFeatureFlagsResult,
  getGeneralAuthoringReadiness,
  getGeneralAuthoringSession,
  runGeneralAuthoringTurn,
  type GeneralAuthoringReadiness,
  type GeneralAuthoringResource,
  type GeneralAuthoringSession,
} from "@/lib/api";
import { GeneralWorkflowCanvas } from "@/components/skill-editor/workflow-mode/GeneralWorkflowCanvas";
import { cn } from "@/lib/utils";
import {
  normalizeGeneralWorkflowDefinition,
  orderedGeneralWorkflowNodes,
  type GeneralWorkflowDefinition,
} from "@/components/skill-editor/workflow-mode/general-workflow-definition";
import { AuthoringSessionPanel } from "./AuthoringSessionPanel";
import { AuthoringCandidateView } from "./AuthoringCandidateView";
import { AuthoringCollectionPicker } from "./AuthoringCollectionPicker";
import { authoringCollectionPayload } from "./authoring-collection-selection";
import {
  WORKFLOW_ENTRY_DISABLED_TEXT,
  generalAuthoringReasonMessage,
  parseStoredAuthoringSessionId,
} from "./general-authoring-ui-state";

type CapabilityAuthoringShellProps = { onChooseClinical?: () => void };

function newRequestId(): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID().replace(/-/g, "")
    : Math.random().toString(36).slice(2).padEnd(16, "0");
  return `gac_${random.slice(0, 24)}`;
}

const SESSION_KEY = "general_authoring_session_v2";

/** Only a session id is stored, and only to recover the same browser tab. */
function writeSessionId(sessionId: string | null) {
  try {
    if (!sessionId) {
      sessionStorage.removeItem(SESSION_KEY);
      return;
    }
    sessionStorage.setItem(SESSION_KEY, JSON.stringify({ sessionId }));
  } catch {
    // Session recovery is helpful but never required for authoring correctness.
  }
}

function readSessionId(): string | null {
  try {
    return parseStoredAuthoringSessionId(sessionStorage.getItem(SESSION_KEY));
  } catch {
    return null;
  }
}

export function CapabilityAuthoringShell({ onChooseClinical }: CapabilityAuthoringShellProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialKind = searchParams.get("kind");
  /**
   * Whether the platform currently offers flow creation at all.
   *
   * `null` is "not answered yet" and is treated exactly like off: the entry
   * starts hidden and only appears once the host has actually said the flag is
   * on. A failed or slow flags read must not open a door the runtime will then
   * refuse — that is what let a `?kind=workflow` link, and a restored draft,
   * present an editable flow while the flag was off.
   */
  const [workflowEnabled, setWorkflowEnabled] = useState<boolean | null>(null);
  const workflowAvailable = workflowEnabled === true;
  const [objectType, setObjectType] = useState<"skill" | "workflow" | null>(
    initialKind === "skill" ? "skill" : null,
  );
  const [step, setStep] = useState<1 | 2 | 3>(initialKind === "skill" ? 2 : 1);
  const [description, setDescription] = useState("");
  const [files, setFiles] = useState<SelectedFileWithRole[]>([]);
  const [collectionIds, setCollectionIds] = useState<string[]>([]);
  const [filePickerOpen, setFilePickerOpen] = useState(false);
  const [session, setSession] = useState<GeneralAuthoringSession | null>(null);
  const [readiness, setReadiness] = useState<GeneralAuthoringReadiness | null>(null);
  const [busy, setBusy] = useState<"generate" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const resources: GeneralAuthoringResource[] = useMemo(
    () => files.map((item) => ({ file_id: item.file.file_id, role: item.role })),
    [files],
  );

  /**
   * Whether picking a whole 资料库 is offered at all.
   *
   * The host reports whether a Workflow created right now would be the format
   * whose knowledge step accepts a folder scope; asking on object type alone
   * would offer a choice the session then refuses.
   */
  const collectionsSupported =
    objectType === "workflow" && readiness?.workflow_knowledge_scope_supported === true;

  useEffect(() => {
    void getGeneralAuthoringReadiness()
      .then(setReadiness)
      .catch(() => setReadiness({ authoring_ready: false, reason_code: "readiness_unavailable" }));
  }, []);

  useEffect(() => {
    let alive = true;
    void getFeatureFlagsResult()
      .then((result) => {
        if (!alive) return;
        // An unknown answer is not a yes: only a fresh, available `true` opens
        // the entry.
        setWorkflowEnabled(
          result.available && !result.statusUnknown && result.flags.general_workflow_v2 === true,
        );
      })
      .catch(() => {
        if (alive) setWorkflowEnabled(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  // A `?kind=workflow` deep link only takes effect once the host has said the
  // flag is on; with it off the visitor lands on the ordinary type picker,
  // which no longer offers a flow.
  useEffect(() => {
    if (initialKind !== "workflow" || !workflowAvailable) return;
    setObjectType((current) => current ?? "workflow");
    setStep((current) => (current === 1 ? 2 : current));
  }, [initialKind, workflowAvailable]);

  const adoptSession = useCallback((next: GeneralAuthoringSession) => {
    setSession(next);
    setObjectType(next.object_type);
    setStep(3);
    // A finished session must not be resurrected on the next page load.
    writeSessionId(
      next.state === "applied_unpublished" || next.state === "discarded" ? null : next.session_id,
    );
  }, []);

  useEffect(() => {
    // Wait for the real answer before restoring anything: adopting first and
    // checking later would flash an editable flow draft.
    if (workflowEnabled === null) return;
    const storedId = readSessionId();
    if (!storedId) return;
    void getGeneralAuthoringSession(storedId)
      .then((value) => {
        if (value.state === "applied_unpublished" || value.state === "discarded") {
          writeSessionId(null);
          return;
        }
        // A draft of the format the platform has turned off is not recoverable
        // while it is off. The tab's recovery key is dropped so the same draft
        // cannot come back on the next load, and the visitor is told why
        // instead of being handed 编辑 / 应用草稿 controls.
        if (value.workflow_format === "general_workflow_v2" && !workflowAvailable) {
          writeSessionId(null);
          setError(WORKFLOW_ENTRY_DISABLED_TEXT);
          return;
        }
        adoptSession(value);
      })
      .catch((caught) => {
        writeSessionId(null);
        if (caught instanceof ApiRequestError && caught.status === 404) {
          setError("会话已过期，请重新开始。");
        }
      });
  }, [adoptSession, workflowAvailable, workflowEnabled]);

  async function generate() {
    if (!objectType || !description.trim() || Array.from(description).length > 32000 || readiness?.authoring_ready !== true) return;
    // Last gate before a session is created: nothing may start a flow draft
    // while the platform has flows turned off.
    if (objectType === "workflow" && !workflowAvailable) {
      setError(WORKFLOW_ENTRY_DISABLED_TEXT);
      return;
    }
    const requestId = newRequestId();
    const controller = new AbortController();
    abortRef.current = controller;
    const turnId = `${requestId}_t1`;
    setActiveTurnId(turnId);
    setBusy("generate");
    setError(null);
    let created: GeneralAuthoringSession | null = null;
    try {
      // POST /sessions never calls the model: it starts at revision 0 with no
      // candidate, and only the first successful turn produces revision 1.
      created = await createGeneralAuthoringSession({
        request_id: requestId,
        object_type: objectType,
        operation: "create",
        description: description.trim(),
        resources,
        // Ids only, and only where the host said a folder scope is meaningful.
        ...(collectionsSupported && collectionIds.length > 0
          ? { collections: authoringCollectionPayload(collectionIds) }
          : {}),
      });
      adoptSession(created);
      const next = await runGeneralAuthoringTurn(
        created.session_id,
        { turn_id: turnId, expected_revision: 0, message: description.trim() },
        controller.signal,
      );
      adoptSession(next);
    } catch (caught) {
      if ((caught as Error).name !== "AbortError") {
        setError(
          generalAuthoringReasonMessage(
            caught instanceof Error ? caught.message : "generation_failed",
          ),
        );
      }
      // A failed or aborted first turn keeps the revision-0 session alive so the
      // user can keep talking instead of losing the entry.
      if (created) {
        try {
          adoptSession(await getGeneralAuthoringSession(created.session_id));
        } catch {
          // Keep the local session view if the refresh also fails.
        }
      }
    } finally {
      abortRef.current = null;
      setActiveTurnId(null);
      setBusy(null);
    }
  }

  async function cancelGeneration() {
    abortRef.current?.abort();
    if (session && activeTurnId) {
      try {
        adoptSession(await cancelGeneralAuthoringTurn(session.session_id, activeTurnId));
      } catch {
        // The turn may have completed between abort and cancellation.
      }
    }
    setBusy(null);
    setError("已取消生成。迟到的模型结果不会成为可用草稿。");
  }

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-5">
      <div>
        <p className="text-sm text-muted-foreground">创作中心</p>
        <h1 className="text-2xl font-semibold tracking-tight">{step === 1 ? "创建能力" : step === 2 ? `描述 ${objectType === "workflow" ? "Workflow" : "Skill"} 需求` : `构建与确认 ${objectType === "workflow" ? "Workflow" : "Skill"}`}</h1>
      </div>
      <div className="mx-auto flex w-full max-w-4xl items-center">
        {[{ id: 1, label: "选择类型" }, { id: 2, label: "描述需求" }, { id: 3, label: "查看草稿" }].map((item, index) => (
          <div key={item.id} className="flex flex-1 items-center last:flex-none">
            <span className={cn("flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold", step >= item.id ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground")}>
              {step > item.id ? <Check className="h-4 w-4" /> : item.id}
            </span>
            <span className={cn("ml-3 whitespace-nowrap text-sm font-medium", step >= item.id ? "text-primary" : "text-muted-foreground")}>{item.label}</span>
            {index < 2 ? <span className={cn("mx-5 h-px min-w-10 flex-1", step > item.id ? "bg-primary" : "bg-border")} /> : null}
          </div>
        ))}
      </div>

      {step === 1 ? (
        <div className="rounded-2xl border bg-card p-7 shadow-sm">
          <p className="mb-6 text-sm text-muted-foreground">选择你要创建的能力类型。系统会一步步生成草稿，草稿不会自动发布。</p>
          <div className="grid gap-4">
            <button type="button" className={cn("flex items-center gap-6 rounded-xl border-2 p-6 text-left transition hover:border-primary/60", objectType === "skill" && "border-primary bg-primary/[0.025]")} onClick={() => setObjectType("skill")}>
              <span className="flex h-20 w-20 shrink-0 items-center justify-center rounded-xl bg-blue-50"><Sparkles className="h-9 w-9 text-blue-700" /></span>
              <span className="min-w-0 flex-1"><span className="block text-xl font-semibold">创建 Skill</span><span className="mt-2 block text-sm text-muted-foreground">独立运行、可复用、可版本化</span><span className="mt-2 block text-sm text-muted-foreground">例如：员工手册问答、敏感信息检查</span></span>
              <span className={cn("h-7 w-7 rounded-full border-2", objectType === "skill" ? "border-[8px] border-primary" : "border-slate-300")} />
            </button>
            {/* Hidden outright while流程 is off — a disabled-looking card would
                still be an entry the runtime refuses. */}
            {workflowAvailable ? (
            <button type="button" data-testid="authoring-create-workflow-card" className={cn("flex items-center gap-6 rounded-xl border-2 p-6 text-left transition hover:border-primary/60", objectType === "workflow" && "border-primary bg-primary/[0.025]")} onClick={() => setObjectType("workflow")}>
              <span className="flex h-20 w-20 shrink-0 items-center justify-center rounded-xl bg-teal-50"><GitBranch className="h-9 w-9 text-teal-700" /></span>
              <span className="min-w-0 flex-1"><span className="block text-xl font-semibold">创建 Workflow</span><span className="mt-2 block text-sm text-muted-foreground">围绕完整工作目标组织步骤，独立接收输入并产出结果</span><span className="mt-2 block text-sm text-muted-foreground">步骤既可使用基础能力，也可调用已发布 Skill</span></span>
              <span className={cn("h-7 w-7 rounded-full border-2", objectType === "workflow" ? "border-[8px] border-primary" : "border-slate-300")} />
            </button>
            ) : (
              <p data-testid="authoring-workflow-unavailable" className="rounded-xl border border-dashed px-6 py-4 text-sm text-muted-foreground">
                {WORKFLOW_ENTRY_DISABLED_TEXT}
              </p>
            )}
          </div>
          <div className="mt-8 flex items-center justify-between">
            {onChooseClinical ? <Button variant="link" className="px-0" onClick={onChooseClinical}>需要创建临床结构化 Method？</Button> : <span />}
            <Button disabled={!objectType} onClick={() => setStep(2)}>下一步</Button>
          </div>
        </div>
      ) : null}

      {step === 2 ? (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
          <section className="space-y-5 rounded-2xl border bg-card p-6">
            <div className="flex items-center gap-3">
              <Button variant="ghost" size="icon" onClick={() => setStep(1)}><ArrowLeft className="h-4 w-4" /></Button>
              <div>
                <h2 className="text-lg font-semibold">描述 {objectType === "workflow" ? "Workflow" : "Skill"}</h2>
                <p className="text-sm text-muted-foreground">说清目标、输入和希望得到的结果即可，系统会生成完整草稿。</p>
              </div>
            </div>
            <Textarea
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              rows={10}
              placeholder={objectType === "workflow" ? "例如：先从制度库检索相关条款，再由模型总结；如果风险等级高，就调用风险点评 Skill，否则直接输出建议。" : "例如：根据上传的会议记录整理决策、负责人和截止日期，并输出 JSON。"}
            />
            <p className="text-xs text-muted-foreground">{Array.from(description).length} / 32000 字{Array.from(description).length > 32000 ? "；请分段发送，输入内容未截断。" : "；长需求可在创建对话中继续补充。"}</p>
            <div className="flex flex-wrap gap-2">
              {files.map((item) => (
                <Badge key={item.file.file_id} variant="secondary" className="gap-2 py-1">
                  <FileText className="h-3.5 w-3.5" />{item.file.original_name}
                  <span className="text-primary">{ROLE_LABELS[item.role]}</span>
                  <button type="button" onClick={() => setFiles((current) => current.filter((entry) => entry.file.file_id !== item.file.file_id))}>×</button>
                </Badge>
              ))}
              <Button variant="outline" onClick={() => setFilePickerOpen(true)}><Paperclip className="mr-2 h-4 w-4" />绑定资料</Button>
            </div>
            {collectionsSupported ? (
              <AuthoringCollectionPicker
                selected={collectionIds}
                onChange={setCollectionIds}
                disabled={busy === "generate"}
              />
            ) : null}
            {error ?<div className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{error}</div> : null}
            {readiness && !readiness.authoring_ready ? (
              <div className="rounded-lg border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                {generalAuthoringReasonMessage(readiness.reason_code)}。不会自动降级到普通模型。
              </div>
            ) : null}
            <div className="flex justify-end gap-2">
              <Button disabled={!description.trim() || Array.from(description).length > 32000 || readiness?.authoring_ready !== true || busy === "generate"} onClick={() => void generate()}>
                {busy === "generate" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Sparkles className="mr-2 h-4 w-4" />}
                生成 {objectType === "workflow" ? "Workflow" : "Skill"} 草稿
              </Button>
            </div>
          </section>
          <aside className="rounded-2xl border bg-secondary/30 p-5 text-sm">
            {/* Business copy: what this step does for the user, not where the
                draft is stored or which tables it would touch. 「能力」 covers
                both objects, because this shell builds either one. */}
            <h3 className="font-medium">这一步还不会创建能力</h3>
            <ul className="mt-3 space-y-2 text-muted-foreground">
              <li>草稿会暂时保留 24 小时</li>
              <li>放弃后不会创建能力或版本</li>
              <li>应用后只创建一个未发布的版本</li>
              <li>测试是真实运行，发布仍需你确认</li>
            </ul>
          </aside>
        </div>
      ) : null}

      {step === 3 && session ? (
        <div className="space-y-3">
          {busy === "generate" ? (
            <div
              className="flex items-center justify-between gap-3 rounded-lg border border-info-border bg-info-bg px-4 py-3 text-sm"
              data-testid="authoring-initial-turn-controls"
            >
              <span className="flex items-center gap-2 text-info-fg">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在生成第一版草稿，当前仍可安全取消。
              </span>
              <Button variant="outline" size="sm" onClick={() => void cancelGeneration()}>
                取消生成
              </Button>
            </div>
          ) : null}
          <AuthoringSessionPanel
            session={session}
            onSessionChange={setSession}
            onApplied={(applied) => {
              writeSessionId(null);
              const url = applied.apply_result?.editor_url;
              if (url) router.push(url);
            }}
            onDiscarded={() => {
              writeSessionId(null);
              setSession(null);
              setStep(1);
            }}
            renderCandidate={(active, api) => (
              <AuthoringCandidateView
                session={active}
                onSessionChange={setSession}
                onDirtyChange={api.onDirtyChange}
                onApplyBlockerChange={api.onApplyBlockerChange}
              />
            )}
          />
        </div>
      ) : null}

      <EnhancedFilePicker
        open={filePickerOpen}
        onClose={() => setFilePickerOpen(false)}
        onConfirm={(selections) => {
          setFiles((current) => {
            const ids = new Set(current.map((item) => item.file.file_id));
            return [...current, ...selections.filter((item) => !ids.has(item.file.file_id))];
          });
          setFilePickerOpen(false);
        }}
        excludeFileIds={new Set(files.map((item) => item.file.file_id))}
        maxFiles={8}
      />
    </div>
  );
}
