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

import { useCallback, useMemo, useState } from "react";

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
  authoringPrimaryActionLabels,
  authoringTurnNotice,
  canApplyAuthoringSession,
  canUndoAuthoringSession,
  generalAuthoringSessionReasonMessage,
  summarizeAuthoringDiff,
} from "./general-authoring-ui-state";

export type AuthoringSessionPanelProps = {
  session: GeneralAuthoringSession;
  onSessionChange: (session: GeneralAuthoringSession) => void;
  onApplied?: (session: GeneralAuthoringSession) => void;
  onDiscarded?: () => void;
  renderCandidate?: (session: GeneralAuthoringSession) => React.ReactNode;
};

function newId(prefix: string): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID().replace(/-/g, "")
    : Math.random().toString(36).slice(2).padEnd(16, "0");
  return `${prefix}_${random.slice(0, 20)}`;
}

export function AuthoringSessionPanel({
  session,
  onSessionChange,
  onApplied,
  onDiscarded,
  renderCandidate,
}: AuthoringSessionPanelProps) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState<"turn" | "undo" | "apply" | "discard" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);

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
  const applyEnabled = canApplyAuthoringSession(view, busy !== null);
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
      }),
    );
    if (next?.apply_result) onApplied?.(next);
  }, [guard, onApplied, session.revision, session.session_id]);

  const discard = useCallback(async () => {
    const next = await guard("discard", () =>
      discardGeneralAuthoringSession(session.session_id, session.revision),
    );
    if (next) onDiscarded?.();
  }, [guard, onDiscarded, session.revision, session.session_id]);

  const blocking = session.validation?.blocking ?? [];

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)]">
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
          <textarea
            className="h-20 w-full resize-none rounded-md border border-input bg-background px-3 py-2 text-sm"
            value={message}
            maxLength={8000}
            placeholder="例如：把检索结果接到判断节点；或者把输出改成 JSON"
            onChange={(event) => setMessage(event.target.value)}
            disabled={busy !== null || session.state !== "ready"}
          />
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={() => void sendTurn()} disabled={!message.trim() || busy !== null || session.state !== "ready"}>
              发送修改
            </Button>
            {busy === "turn" ? (
              <Button size="sm" variant="outline" onClick={() => void cancelTurn()}>
                停止生成
              </Button>
            ) : null}
          </div>
        </div>
      </section>

      <section className="flex min-h-[28rem] flex-col rounded-lg border border-border bg-card">
        <header className="space-y-1 border-b border-border px-4 py-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">
              {session.object_type === "workflow" ? "当前 Workflow 草稿" : "当前 Skill 草稿"}
            </h3>
            <span className="text-xs text-muted-foreground" data-testid="authoring-revision">
              修订 {session.revision} · {session.state === "applied_unpublished" ? "已应用 · 未发布" : "未应用 · 未发布"}
            </span>
          </div>
          {session.base ? (
            <p className="text-xs text-muted-foreground" data-testid="authoring-baseline">
              基线版本：{session.base.skill_name || session.base.skill_id} · {session.base.version_id}
              {session.base.was_active_published ? "（当前发布版本）" : "（未发布版本）"}
            </p>
          ) : null}
        </header>

        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-3">
          {renderCandidate ? renderCandidate(session) : null}

          <div>
            <h4 className="text-xs font-medium text-muted-foreground">本轮变更</h4>
            <p className="mt-1 text-xs" data-testid="authoring-diff-summary">
              {summarizeAuthoringDiff(session.last_diff?.entries)}
            </p>
            {session.last_diff?.entries?.length ? (
              <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
                {session.last_diff.entries.slice(0, 12).map((entry, index) => (
                  <li key={`${entry.kind}-${entry.path}-${index}`}>
                    {entry.kind} · {entry.path}
                    {entry.change ? ` · ${entry.change}` : ""}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>

          <div>
            <h4 className="text-xs font-medium text-muted-foreground">文件与知识</h4>
            {session.resource_mode === "inherited_readonly" ? (
              <p className="mt-1 text-xs text-muted-foreground" data-testid="authoring-resource-mode">
                继承当前 Skill 资源（只读）。资源是 Skill 级绑定，如需不同资源请新建 Skill / Workflow，
                以免改变正在发布的版本。
              </p>
            ) : (
              <p className="mt-1 text-xs text-muted-foreground">新建场景可在描述步骤调整绑定计划。</p>
            )}
            <ul className="mt-2 space-y-1 text-xs">
              {session.resources.length === 0 ? (
                <li className="text-muted-foreground">未绑定资源</li>
              ) : (
                session.resources.map((item, index) => (
                  <li key={`${item.file_id ?? item.doc_id ?? index}`}>
                    {item.display_name || item.doc_id || item.file_id} · {item.role}
                    {item.searchable === false ? " · 未完成索引" : ""}
                  </li>
                ))
              )}
            </ul>
          </div>

          <div>
            <h4 className="text-xs font-medium text-muted-foreground">验证</h4>
            {blocking.length === 0 ? (
              <p className="mt-1 text-xs text-muted-foreground" data-testid="authoring-validation">
                结构校验通过。应用前尚未真实运行。
              </p>
            ) : (
              <ul className="mt-1 space-y-1 text-xs text-destructive" data-testid="authoring-validation">
                {blocking.map((item, index) => (
                  <li key={`${item}-${index}`}>{generalAuthoringSessionReasonMessage(item)}</li>
                ))}
              </ul>
            )}
          </div>
        </div>

        <footer className="space-y-2 border-t border-border px-4 py-3">
          {session.runtime_model_ready === false ? (
            <p className="text-xs text-destructive" data-testid="authoring-runtime-blocked">
              运行模型未配置，暂时无法应用。请先在模型配置中启用运行模型。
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
