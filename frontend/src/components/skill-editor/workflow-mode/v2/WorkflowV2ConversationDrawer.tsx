"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronsLeft, Loader2, Send, ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiRequestError,
  applyGeneralAuthoringSession,
  createGeneralAuthoringSession,
  discardGeneralAuthoringSession,
  getGeneralAuthoringSession,
  runGeneralAuthoringTurn,
  type GeneralAuthoringSession,
} from "@/lib/api";
import {
  authoringBlockingEntries,
  generalAuthoringSessionReasonMessage,
} from "@/components/skill-studio/authoring/general-authoring-ui-state";

import { LIFECYCLE_COPY, workflowV2ReasonMessage } from "./workflow-v2-copy";
import { DIFF_CHANGE_LABELS, projectConversationDiff, summarizeBusinessDiff } from "./workflow-v2-diff";
import {
  normalizeWorkflowV2Definition,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
} from "./workflow-v2-definition";

function candidateDefinition(session: GeneralAuthoringSession | null): WorkflowV2Definition | null {
  const current = session?.current as Record<string, unknown> | null | undefined;
  const spec = current?.workflow_spec as Record<string, unknown> | undefined;
  return normalizeWorkflowV2Definition(spec?.workflow_definition);
}

function requestId(prefix: string): string {
  return `${prefix}_${Math.random().toString(36).slice(2)}${Date.now().toString(36)}`;
}

export type WorkflowV2ConversationDrawerProps = {
  open: boolean;
  onClose: () => void;
  skillId: string;
  versionId: string;
  catalog: WorkflowV2Catalog;
  /** The current effective draft — the baseline this round is generated from. */
  baseline: WorkflowV2Definition;
  /** Called when Apply produced a new unpublished version. */
  onApplied: (result: { skill_id: string; skill_version_id: string }) => void;
  /**
   * Prefilled prompt from 「生成修复建议」 on the test workbench. It is placed in
   * the composer for the user to read and send — the drawer never sends it by
   * itself, and it never writes onto the draft. The candidate it produces goes
   * through the same review/Apply flow as any other round.
   */
  initialMessage?: string | null;
  onInitialMessageConsumed?: () => void;
  /** Told whenever a candidate is pending, so autosave/test/publish stay off. */
  onCandidateChange: (pending: boolean) => void;
  /** Node ids to highlight on the canvas while a candidate is under review. */
  onDiffPreview: (changes: Record<string, "added" | "modified" | "removed">) => void;
  onLocateNode: (nodeId: string) => void;
};

/**
 * 用对话修改 — the shared drawer for both views.
 *
 * The drawer owns no chat state of its own: it drives the existing
 * `general-authoring` session, which is the single owner of the candidate, its
 * revision and the compare-and-swap. A candidate never overwrites the effective
 * draft; it is applied or discarded, and a discarded round creates nothing.
 */
export function WorkflowV2ConversationDrawer({
  open,
  onClose,
  skillId,
  versionId,
  catalog,
  baseline,
  initialMessage = null,
  onInitialMessageConsumed,
  onApplied,
  onCandidateChange,
  onDiffPreview,
  onLocateNode,
}: WorkflowV2ConversationDrawerProps) {
  const [session, setSession] = useState<GeneralAuthoringSession | null>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState(false);
  const drawerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<Element | null>(null);

  const candidate = useMemo(() => candidateDefinition(session), [session]);
  const hasCandidate = Boolean(candidate) && (session?.revision ?? 0) > 0;

  const diffEntries = useMemo(
    () => projectConversationDiff(session?.last_diff?.entries, { before: baseline, after: candidate, catalog }),
    [baseline, candidate, catalog, session?.last_diff?.entries],
  );

  const blocking = useMemo(
    () => authoringBlockingEntries(session?.validation?.blocking).map((item) => ({
      code: item.code,
      // A V2 session publishes host-owned codes; map them to workflow copy
      // first and fall back to the shared authoring vocabulary.
      message: workflowV2ReasonMessage(item.code, item.message),
    })),
    [session?.validation?.blocking],
  );

  useEffect(() => { onCandidateChange(hasCandidate); }, [hasCandidate, onCandidateChange]);

  // 生成修复建议 only fills the composer; sending stays the user's action.
  useEffect(() => {
    if (!open || !initialMessage) return;
    setMessage(initialMessage);
    onInitialMessageConsumed?.();
  }, [initialMessage, onInitialMessageConsumed, open]);

  useEffect(() => {
    if (!hasCandidate || !candidate) {
      onDiffPreview({});
      return;
    }
    const changes: Record<string, "added" | "modified" | "removed"> = {};
    for (const entry of session?.last_diff?.entries ?? []) {
      if (entry.kind !== "workflow_node") continue;
      changes[entry.path] = entry.change === "added" ? "added" : entry.change === "removed" ? "removed" : "modified";
    }
    onDiffPreview(changes);
  }, [candidate, hasCandidate, onDiffPreview, session?.last_diff?.entries]);

  // Focus enters the drawer on open and returns to the trigger on close.
  useEffect(() => {
    if (!open) return;
    triggerRef.current = document.activeElement;
    const frame = window.requestAnimationFrame(() => {
      drawerRef.current?.querySelector<HTMLElement>("textarea, button")?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open]);

  const close = useCallback(() => {
    onClose();
    const trigger = triggerRef.current as HTMLElement | null;
    if (trigger && typeof trigger.focus === "function") trigger.focus();
  }, [onClose]);

  const ensureSession = useCallback(async (): Promise<GeneralAuthoringSession> => {
    if (session) return session;
    const created = await createGeneralAuthoringSession({
      request_id: requestId("wf2"),
      object_type: "workflow",
      operation: "revise",
      base: { skill_id: skillId, version_id: versionId },
    });
    setSession(created);
    return created;
  }, [session, skillId, versionId]);

  async function send() {
    const text = message.trim();
    if (!text) return;
    setBusy(true);
    setError(null);
    try {
      const active = await ensureSession();
      const next = await runGeneralAuthoringTurn(active.session_id, {
        turn_id: requestId("turn"),
        expected_revision: active.revision,
        message: text,
      });
      setSession(next);
      setMessage("");
    } catch (caught) {
      setError(describeError(caught));
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!session) return;
    setBusy(true);
    setError(null);
    try {
      const next = await applyGeneralAuthoringSession(session.session_id, {
        expected_revision: session.revision,
        apply_request_id: requestId("apply"),
      });
      setSession(next);
      if (next.apply_result) {
        onApplied({
          skill_id: next.apply_result.skill_id,
          skill_version_id: next.apply_result.skill_version_id,
        });
        setSession(null);
        onDiffPreview({});
        close();
      }
    } catch (caught) {
      setError(describeError(caught));
    } finally {
      setBusy(false);
    }
  }

  async function discard() {
    if (!session) { close(); return; }
    setBusy(true);
    setError(null);
    try {
      await discardGeneralAuthoringSession(session.session_id, session.revision);
    } catch {
      // Discarding a round is not allowed to fail the editor: the effective
      // draft was never touched either way.
    } finally {
      setSession(null);
      onDiffPreview({});
      setBusy(false);
      close();
    }
  }

  // Recover a running turn if the drawer is reopened.
  useEffect(() => {
    if (!open || !session || session.state !== "modifying") return;
    let alive = true;
    const timer = window.setInterval(() => {
      void getGeneralAuthoringSession(session.session_id)
        .then((next) => { if (alive) setSession(next); })
        .catch(() => undefined);
    }, 1500);
    return () => { alive = false; window.clearInterval(timer); };
  }, [open, session]);

  if (!open) return null;

  const conversation = session?.conversation ?? [];
  const canApply = hasCandidate && blocking.length === 0 && !busy && session?.state === "ready";

  return (
    <div
      ref={drawerRef}
      role="dialog"
      aria-label="用对话修改"
      className={`flex h-full min-h-0 flex-col rounded-lg border border-border bg-card ${collapsed ? "w-14" : "w-full"}`}
    >
      <header className="flex items-center gap-2 border-b border-border px-3 py-2.5">
        {!collapsed ? <h3 className="flex-1 text-sm font-medium">用对话修改</h3> : null}
        <Button size="icon" variant="ghost" aria-label={collapsed ? "展开对话" : "收起对话"} onClick={() => setCollapsed((value) => !value)}>
          <ChevronsLeft className={`size-4 ${collapsed ? "rotate-180" : ""}`} aria-hidden="true" />
        </Button>
        {!collapsed ? <Button size="sm" variant="ghost" onClick={close}>关闭</Button> : null}
      </header>

      {collapsed ? null : (
        <>
          <div className="flex-1 space-y-3 overflow-y-auto px-3 py-3">
            {conversation.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                描述你想怎么调整这个流程，例如“请把高风险分支增加风险点评能力”。生成的修改会先给你确认，不会直接改动当前草稿。
              </p>
            ) : null}
            {conversation.map((entry, index) => (
              <div key={index} className={entry.role === "user" ? "text-right" : "text-left"}>
                <p className="text-xs text-muted-foreground">{entry.role === "user" ? "我" : "构建助手"}</p>
                <p className={`mt-1 inline-block max-w-full whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${
                  entry.role === "user" ? "bg-primary/10 text-foreground" : "bg-secondary text-foreground"
                }`}>
                  {entry.content}
                </p>
              </div>
            ))}

            {session?.state === "modifying" ? (
              <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在生成修改建议…当前草稿保持不变
              </p>
            ) : null}

            {hasCandidate ? (
              <section className="space-y-2 rounded-lg border border-border-faint p-3" aria-label="本轮修改建议">
                <h4 className="text-sm font-medium">本轮修改建议</h4>
                <p className="text-caption text-muted-foreground">{summarizeBusinessDiff(diffEntries)}</p>
                <ul className="space-y-2">
                  {diffEntries.map((entry, index) => (
                    <li key={`${entry.title}-${index}`}>
                      <button
                        type="button"
                        className="flex w-full items-start gap-2 rounded-md border border-border-faint px-2 py-2 text-left hover:border-primary/40"
                        disabled={!entry.nodeId}
                        onClick={() => entry.nodeId && onLocateNode(entry.nodeId)}
                      >
                        <Badge variant="outline">{DIFF_CHANGE_LABELS[entry.change]}</Badge>
                        <span className="min-w-0">
                          <span className="block text-sm text-foreground">{entry.title}</span>
                          <span className="mt-0.5 block text-caption-light text-muted-foreground">{entry.detail}</span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
                <p className="flex items-center gap-1.5 text-caption text-success-fg">
                  <ShieldCheck className="size-4" aria-hidden="true" />原草稿仍然保留
                </p>
              </section>
            ) : null}

            {blocking.length ? (
              <section className="space-y-1 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2" aria-label="本轮无法应用">
                <p className="text-sm font-medium text-destructive">这一轮建议还不能应用</p>
                <ul className="space-y-0.5 text-xs text-destructive">
                  {blocking.map((item, index) => <li key={`${item.code}-${index}`}>{item.message}</li>)}
                </ul>
                <p className="text-xs text-muted-foreground">上一份草稿仍然有效。可以继续描述，让助手再修一次。</p>
              </section>
            ) : null}

            {session?.runtime_model_ready === false ? (
              <p className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                运行模型未配置，应用后无法真实运行。请联系信息中心处理。
              </p>
            ) : null}

            {error ? <p className="text-sm text-destructive">{error}</p> : null}
          </div>

          <footer className="space-y-2 border-t border-border px-3 py-3">
            {hasCandidate ? (
              <div className="space-y-1.5 rounded-md border border-primary/30 bg-primary/5 px-3 py-2">
                <p className="text-sm font-medium text-foreground">{LIFECYCLE_COPY.candidateNotApplied}</p>
                <p className="text-xs text-muted-foreground">{LIFECYCLE_COPY.draftUnchanged}</p>
              </div>
            ) : null}
            <Button className="w-full" disabled={!canApply} onClick={() => void apply()}>应用本轮修改</Button>
            <Button className="w-full" variant="outline" disabled={busy} onClick={() => void discard()}>
              放弃本轮建议
            </Button>
            <div className="flex gap-2">
              <Textarea
                aria-label="继续调整本轮建议"
                rows={2}
                placeholder={hasCandidate ? "继续调整本轮建议…" : "描述你想怎么修改这个流程…"}
                value={message}
                disabled={busy}
                onChange={(event) => setMessage(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) void send();
                }}
              />
              <Button size="icon" aria-label="发送" disabled={busy || !message.trim()} onClick={() => void send()}>
                {busy ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : <Send className="size-4" aria-hidden="true" />}
              </Button>
            </div>
          </footer>
        </>
      )}
    </div>
  );
}

function describeError(caught: unknown): string {
  if (caught instanceof ApiRequestError) {
    const detail = caught.detail as { error?: string } | string | undefined;
    const code = typeof detail === "string" ? detail : detail?.error;
    return workflowV2ReasonMessage(code, generalAuthoringSessionReasonMessage(code));
  }
  return "这一轮没有完成，请稍后再试。";
}

export default WorkflowV2ConversationDrawer;
