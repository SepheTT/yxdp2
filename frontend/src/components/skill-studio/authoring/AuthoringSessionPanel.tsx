"use client";

/**
 * Step 3 "构建与确认" — one panel for all four entries (new Skill, new Workflow,
 * revise Skill, revise Workflow).  Left column is the conversation, right column
 * shows the server-owned current revision, this round's diff, validation state
 * and the single undo.
 *
 * The panel never keeps its own draft copy: every mutation goes through the
 * session API so chat and the canvas share one revision.
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { AuthoringBundleAssets } from "./AuthoringBundleAssets";
import { Button } from "@/components/ui/button";
import {
  applyGeneralAuthoringSession,
  cancelGeneralAuthoringTurn,
  discardGeneralAuthoringSession,
  runGeneralAuthoringTurn,
  submitGeneralAuthoringCandidate,
  undoGeneralAuthoringSession,
  type GeneralAuthoringSession,
} from "@/lib/api";

import {
  authoringCollectionBlockers,
  describeAuthoringCollection,
} from "./authoring-collection-selection";
import {
  authoringBlockingEntries,
  describeAuthoringDiffEntry,
  describeResourceRole,
  authoringPrimaryActionLabels,
  authoringTurnNotice,
  canApplyAuthoringSession,
  canUndoAuthoringSession,
  generalAuthoringSessionReasonMessage,
  summarizeAuthoringDiff,
} from "./general-authoring-ui-state";

export type AuthoringSessionPanelProps = {
  session: GeneralAuthoringSession;
  briefDirty?: boolean;
  onSessionChange: (session: GeneralAuthoringSession) => void;
  onApplied?: (session: GeneralAuthoringSession) => void;
  onDiscarded?: () => void;
  /**
   * The candidate view.
   *
   * It is handed `onDirtyChange` because the panel owns Apply: a draft the user
   * has edited on screen but not committed must not be applied, and only the
   * candidate view knows that it has such an edit.
   */
  renderCandidate?: (
    session: GeneralAuthoringSession,
    api: {
      onDirtyChange: (dirty: boolean) => void;
      onApplyBlockerChange: (reason: string | null) => void;
    },
  ) => React.ReactNode;
};

function newId(prefix: string): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID().replace(/-/g, "")
    : Math.random().toString(36).slice(2).padEnd(16, "0");
  return `${prefix}_${random.slice(0, 20)}`;
}

export function AuthoringSessionPanel({
  session,
  briefDirty = false,
  onSessionChange,
  onApplied,
  onDiscarded,
  renderCandidate,
}: AuthoringSessionPanelProps) {
  const [briefReviewed, setBriefReviewed] = useState(false);
  const [message, setMessage] = useState("");
  const messageChars = Array.from(message).length;
  const [showAllDiff, setShowAllDiff] = useState(false);
  const diffEntries = session.last_diff?.entries_all ?? session.last_diff?.entries ?? [];
  const [busy, setBusy] = useState<"turn" | "undo" | "apply" | "discard" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  /**
   * Whether the candidate view is showing an edit it has not committed.
   *
   * Apply sends `session.revision`, so applying while this is true would create
   * the object from the *previous* candidate and silently drop what the user is
   * looking at — while the page moved on to 「已应用 · 未发布」.
   */
  const [candidateDirty, setCandidateDirty] = useState(false);
  /**
   * A reason Apply must not run that the *server session* cannot know.
   *
   * Kept apart from `candidateDirty` on purpose: the operation catalog being
   * unread is not an unsaved edit, and telling the user to save a draft they
   * never touched sends them looking in the wrong place. The server's own Apply
   * gate is unchanged and still has the last word.
   */
  const [candidateApplyBlocker, setCandidateApplyBlocker] = useState<string | null>(null);

  // Defence in depth: a new session, a new revision or a switch between object
  // types must never carry the previous candidate's dirty flag. The candidate
  // view reports `false` on the same transitions; this makes the panel safe even
  // if a future view forgets to.
  //
  // The catalog blocker is deliberately *not* reset here. It is derived state,
  // recomputed and re-reported by the candidate view on every relevant change
  // (and cleared by its unmount), so zeroing it from the parent would only
  // clobber the report the child just made — child effects run first.
  useEffect(() => {
    setCandidateDirty(false);
    setBriefReviewed(false);
  }, [session.session_id, session.revision, session.object_type, session.brief?.content_hash]);

  const labels = useMemo(() => authoringPrimaryActionLabels(session.operation), [session.operation]);
  const view = useMemo(
    () => ({
      state: session.state,
      revision: session.revision,
      operation: session.operation,
      canUndo: session.can_undo,
      current: session.current,
      validation: session.validation,
      activeTurn: session.active_turn,
      runtimeModelReady: session.runtime_model_ready,
      applyResult: session.apply_result,
    }),
    [session],
  );
  const notice = useMemo(() => authoringTurnNotice(view), [view]);
  const applyEnabled =
    canApplyAuthoringSession(view, busy !== null) && !candidateDirty && !candidateApplyBlocker && !briefDirty &&
    (!session.brief || (briefReviewed && !!session.brief.confirmation && session.coverage?.structural_check === "passed" && session.coverage.brief_hash === session.brief.content_hash));
  const undoEnabled = canUndoAuthoringSession(view, busy !== null);

  const guard = useCallback(
    async (kind: typeof busy, action: () => Promise<GeneralAuthoringSession>) => {
      setBusy(kind);
      setError(null);
      try {
        const next = await action();
        onSessionChange(next);
        return next;
      } catch (exc) {
        const detail = exc instanceof Error ? exc.message : String(exc);
        setError(generalAuthoringSessionReasonMessage(detail));
        return null;
      } finally {
        setBusy(null);
      }
    },
    [onSessionChange],
  );

  const sendTurn = useCallback(async () => {
    const text = message.trim();
    if (!text) return;
    const turnId = newId("turn");
    setActiveTurnId(turnId);
    const next = await guard("turn", () =>
      runGeneralAuthoringTurn(session.session_id, {
        turn_id: turnId,
        expected_revision: session.revision,
        message: text,
      }),
    );
    setActiveTurnId(null);
    if (next) setMessage("");
  }, [guard, message, session.revision, session.session_id]);

  const cancelTurn = useCallback(async () => {
    if (!activeTurnId) return;
    await guard("turn", () => cancelGeneralAuthoringTurn(session.session_id, activeTurnId));
  }, [activeTurnId, guard, session.session_id]);

  const applySession = useCallback(async () => {
    const next = await guard("apply", () =>
      applyGeneralAuthoringSession(session.session_id, {
        expected_revision: session.revision,
        apply_request_id: newId("apply"),
        ...(session.brief && session.coverage ? { brief_review_hash: session.coverage.candidate_hash } : {}),
      }),
    );
    if (next?.apply_result) onApplied?.(next);
  }, [guard, onApplied, session.revision, session.session_id, session.brief, session.coverage]);

  const discard = useCallback(async () => {
    const next = await guard("discard", () =>
      discardGeneralAuthoringSession(session.session_id, session.revision),
    );
    if (next) onDiscarded?.();
  }, [guard, onDiscarded, session.revision, session.session_id]);

  const blocking = authoringBlockingEntries(session.validation?.blocking);
  const warnings = session.validation?.warnings ?? [];
  const collections = session.collections ?? [];
  // The validator says *what* is wrong ("还在建立索引"); this says *which* folder,
  // which is the part the author needs in order to go fix it.
  const collectionBlockers = authoringCollectionBlockers(collections);

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
      {session.bound_resources ? <div role="status" data-testid="authoring-bound-resources" className="lg:col-span-2 text-sm">
        已绑定 {session.bound_resources.length} 份：{session.bound_resources.map(r => r.display_name).join('、') || '暂无参考资料'}
      </div> : null}
      <section className="flex min-h-[28rem] flex-col rounded-lg border border-border bg-card">
        <header className="border-b border-border px-4 py-3">
          <h3 className="text-sm font-medium">与构建助手对话</h3>
          <p className="mt-1 text-xs text-muted-foreground">
            {session.operation === "revise"
              ? "以指定版本为基线继续修改；每轮校验通过后才更新草稿。"
              : "描述你想调整的内容；每轮校验通过后才更新草稿。"}
          </p>
        </header>
        <div className="flex-1 space-y-3 overflow-y-auto px-4 py-3" data-testid="authoring-conversation">
          {session.conversation.length === 0 ? (
            <p className="text-xs text-muted-foreground">还没有对话记录。</p>
          ) : (
            session.conversation.map((entry, index) => (
              <div key={`${entry.role}-${index}`} className="text-sm">
                <span className="mr-2 text-xs uppercase text-muted-foreground">{entry.role}</span>
                <span className="whitespace-pre-wrap">{entry.content}</span>
                {entry.tool_trace?.length ? <details className="mt-1 text-xs text-muted-foreground">
                  <summary>工具步骤共 {entry.tool_trace_total ?? entry.tool_trace.length} 条{entry.tool_trace_truncated ? "（预览已截断，展开查看全部）" : ""}</summary>
                  <ol>{(entry.tool_trace_all ?? entry.tool_trace).map((item, i) => <li key={i}>{item.tool}：{item.ok ? "完成" : "失败"}</li>)}</ol>
                </details> : null}
              </div>
            ))
          )}
          {notice.tone !== "idle" ? (
            <p
              className={
                notice.tone === "failed" || notice.tone === "cancelled"
                  ? "text-xs text-destructive"
                  : "text-xs text-muted-foreground"
              }
              data-testid="authoring-turn-notice"
            >
              {notice.message}
            </p>
          ) : null}
          {error ? <p className="text-xs text-destructive">{error}</p> : null}
        </div>
        <div className="space-y-2 border-t border-border px-4 py-3">
          {session.brief ? <p className="text-xs text-muted-foreground">要改专业要求，请在上方需求卡里直接修改并重新确认。这里保留生成记录供你核对。</p> : <>
          <textarea
            className="h-20 w-full resize-none rounded-md border border-input bg-background px-3 py-2 text-sm"
            value={message}
            placeholder="例如：把找到的资料接到判断这一步；或者把最后的结果改成分项列出"
            onChange={(event) => setMessage(event.target.value)}
            disabled={busy !== null || session.state !== "ready"}
          />
          <p className="text-xs text-muted-foreground">{messageChars} / 32000 字{messageChars > 32000 ? "；请分段发送，输入内容未截断。" : "；长需求可分段发送。"}</p>
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={() => void sendTurn()} disabled={!message.trim() || messageChars > 32000 || busy !== null || session.state !== "ready"}>
              发送修改
            </Button>
            {busy === "turn" ? (
              <Button size="sm" variant="outline" onClick={() => void cancelTurn()}>
                停止生成
              </Button>
            ) : null}
          </div>
          </>}
        </div>
      </section>

      <section className="flex min-h-[28rem] flex-col rounded-lg border border-border bg-card">
        <header className="space-y-1 border-b border-border px-4 py-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">
              {session.object_type === "workflow" ? "当前流程草稿" : "当前能力草稿"}
            </h3>
            {/* 修订号 is an internal counter; the user only needs to know whether
                this round has been applied and that nothing is published yet. */}
            <span className="text-xs text-muted-foreground" data-testid="authoring-revision">
              {session.state === "applied_unpublished" ? "已应用 · 未发布" : "未应用 · 未发布"}
            </span>
          </div>
          {session.base ? (
            <p className="text-xs text-muted-foreground" data-testid="authoring-baseline">
              {/* The internal version id is used to locate the object, never
                  shown; the name and its publish state are what a user needs. */}
              基于：{session.base.skill_name || "当前草稿"}
              {session.base.was_active_published ? "（当前发布版本）" : "（未发布版本）"}
            </p>
          ) : null}
        </header>

        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-3">
          <AuthoringBundleAssets session={session} disabled={busy !== null || candidateDirty || briefDirty} onChange={onSessionChange} />
          {renderCandidate
            ? renderCandidate(session, {
              onDirtyChange: setCandidateDirty,
              onApplyBlockerChange: setCandidateApplyBlocker,
            })
            : null}

          <div>
            <h4 className="text-xs font-medium text-muted-foreground">本轮变更</h4>
            <p className="mt-1 text-xs" data-testid="authoring-diff-summary">
              {summarizeAuthoringDiff(session.last_diff?.entries)}
            </p>
            <p className="text-xs text-muted-foreground">共 {session.last_diff?.total ?? diffEntries.length} 条{!showAllDiff && diffEntries.length > 12 ? "，仅预览前 12 条（已截断）" : ""}</p>
            {diffEntries.length > 12 ? <Button size="sm" variant="ghost" onClick={() => setShowAllDiff(!showAllDiff)}>{showAllDiff ? "收起" : "查看全部变更"}</Button> : null}
            {session.last_diff?.entries?.length ? (
              <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
                {(showAllDiff ? diffEntries : diffEntries.slice(0, 12)).map((entry, index) => (
                  <li key={`${entry.kind}-${entry.path}-${index}`}>
                    {/* Business wording only: the raw diff kind and the internal
                        path are used to locate the change, not to describe it. */}
                    {describeAuthoringDiffEntry(entry)}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>

          <div>
            <h4 className="text-xs font-medium text-muted-foreground">文件与知识</h4>
            {session.resource_mode === "inherited_readonly" ? (
              <p className="mt-1 text-xs text-muted-foreground" data-testid="authoring-resource-mode">
                沿用这个能力已经绑定的文件和知识（只读）。绑定属于整个能力，需要换一套资料时请新建一个能力或流程，
                以免影响正在使用的版本。
              </p>
            ) : (
              <p className="mt-1 text-xs text-muted-foreground">新建时可以在描述这一步里调整要用哪些资料。</p>
            )}
            <ul className="mt-2 space-y-1 text-xs">
              {session.resources.length === 0 ? (
                <li className="text-muted-foreground">未绑定资源</li>
              ) : (
                session.resources.map((item, index) => (
                  <li key={`${item.file_id ?? item.doc_id ?? index}`}>
                    {/* An id is a last resort only when the resource has no
                        readable name at all. */}
                    {item.display_name || "未命名资料"} · {describeResourceRole(item.role)}
                    {item.searchable === false ? " · 还在建立索引" : ""}
                  </li>
                ))
              )}
            </ul>
            {/* 资料库 is a whole-folder scope, so it is listed apart from the
                individually attached files rather than mixed in with them. Name,
                usability and document count are all the host's own facts, and
                the wording says *when* the folder is captured: applying freezes
                the documents that are readable then, not the folder itself. */}
            {collections.length > 0 ? (
              <>
                <p className="mt-3 text-xs text-muted-foreground">
                  应用这一版时，会把下面资料库里当时可用的文档整批纳入检索
                </p>
                <ul className="mt-1 space-y-1 text-xs" data-testid="authoring-collections">
                  {collections.map((item, index) => (
                    <li
                      key={`${item.collection_id || index}`}
                      className={item.ready === false ? "text-destructive" : undefined}
                      data-collection-ready={item.ready === false ? "false" : "true"}
                    >
                      {describeAuthoringCollection(item)}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </div>

          <div>
            <h4 className="text-xs font-medium text-muted-foreground">验证</h4>
            {blocking.length === 0 ? (
              <p className="mt-1 text-xs text-muted-foreground" data-testid="authoring-validation">
                流程检查通过。应用前还没有真正运行过。
              </p>
            ) : (
              <ul className="mt-1 space-y-1 text-xs text-destructive" data-testid="authoring-validation">
                {blocking.map((item, index) => (
                  <li key={`${item.code}-${index}`}>{item.message}</li>
                ))}
              </ul>
            )}
            {warnings.length > 0 ? (
              <ul className="mt-1 space-y-1 text-xs text-amber-700" data-testid="authoring-validation-warnings">
                {warnings.map((item, index) => <li key={`${item.code}-${index}`}>{item.message}</li>)}
              </ul>
            ) : null}
            {blocking.length > 0 && collectionBlockers.length > 0 ? (
              <ul
                className="mt-1 space-y-1 text-xs text-muted-foreground"
                data-testid="authoring-collection-blockers"
              >
                {collectionBlockers.map((item, index) => (
                  <li key={`${item.collection_id}-${index}`}>{item.message}</li>
                ))}
              </ul>
            ) : null}
          </div>
        </div>

        <footer className="space-y-2 border-t border-border px-4 py-3">
          {session.runtime_model_ready === false ? (
            <p className="text-xs text-destructive" data-testid="authoring-runtime-blocked">
              运行模型未配置，暂时无法应用。请先在模型配置中启用运行模型。
            </p>
          ) : null}
          {session.brief ? <label className="flex items-start gap-2 text-xs text-muted-foreground"><input type="checkbox" className="mt-0.5 accent-primary" checked={briefReviewed} disabled={busy !== null || briefDirty || !session.brief.confirmation} onChange={e => setBriefReviewed(e.target.checked)} /><span>我已对照需求逐项核对执行说明、脚本和流程。保留原文不代表专业判断正确，应用后仍需试跑和发布检查。</span></label> : null}
          {briefDirty || (session.brief && !session.brief.confirmation) ? <p className="text-xs text-warning-fg">需求有修改或尚未确认，请先在需求卡保存并重新确认。</p> : null}
          {candidateDirty ? (
            <p className="text-xs text-amber-700" data-testid="authoring-apply-dirty">
              画布上还有没保存的修改。先点「保存到草稿」，校验通过后才能应用。
            </p>
          ) : null}
          {candidateApplyBlocker ? (
            <p className="text-xs text-amber-700" data-testid="authoring-apply-blocked">
              {candidateApplyBlocker}
            </p>
          ) : null}
          {labels.note ? (
            <p className="text-xs text-muted-foreground" data-testid="authoring-apply-note">
              {labels.note}
            </p>
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                void guard("undo", () => undoGeneralAuthoringSession(session.session_id, session.revision))
              }
              disabled={!undoEnabled}
            >
              撤销上次修改
            </Button>
            <Button size="sm" variant="outline" onClick={() => void discard()} disabled={busy !== null}>
              {labels.discard}
            </Button>
            <Button size="sm" onClick={() => void applySession()} disabled={!applyEnabled}>
              {labels.apply}
            </Button>
          </div>
        </footer>
      </section>
    </div>
  );
}

export { submitGeneralAuthoringCandidate };
