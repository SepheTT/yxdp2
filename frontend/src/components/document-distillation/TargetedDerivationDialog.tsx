"use client";

import { useEffect, useMemo, useState } from "react";
import { FileSearch, Loader2, Play } from "lucide-react";

import {
  createTargetedDocumentDerivation,
  previewTargetedDocumentScope,
  startDocumentDistillationRun,
  type TargetedScopePreview,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

export function TargetedDerivationDialog({
  documentId,
  hasCurrentDerived,
  disabled = false,
  triggerLabel: triggerLabelOverride,
  triggerVariant,
  triggerSize,
  onStarted,
  onCreatedButNotStarted,
  openSignal,
  onOpenSignalConsumed,
}: {
  documentId: string;
  hasCurrentDerived: boolean;
  disabled?: boolean;
  /** The review page's left column names this entry `+ 新建整理目标`. */
  triggerLabel?: string;
  triggerVariant?: "default" | "outline" | "ghost" | "secondary";
  triggerSize?: "default" | "sm";
  /** Enqueued. Must refresh the workspace in place, never navigate away. */
  onStarted: (runId: string) => Promise<void>;
  /**
   * Draft created, enqueue failed. The parent refreshes and then shows that
   * run's own 开始整理/重试; this drawer must not create a second draft.
   */
  onCreatedButNotStarted?: (runId: string) => Promise<void>;
  /**
   * A one-shot request to open this drawer, from 资料库's 按目标整理 deep link
   * (`intent=new-target`). It is a *signal*, not controlled state: the drawer
   * keeps owning its own open/close, so the user can close it without the URL
   * re-opening it. The parent clears the intent through `onOpenSignalConsumed`.
   */
  openSignal?: boolean;
  onOpenSignalConsumed?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [objective, setObjective] = useState("");
  const [preview, setPreview] = useState<TargetedScopePreview | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [rangeConfirmed, setRangeConfirmed] = useState(false);
  const [authorized, setAuthorized] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  // Set the moment a draft exists on the server. From here on this drawer can
  // only start that run; re-previewing or editing the objective would otherwise
  // walk back into a second create for the same intent.
  const [createdRunId, setCreatedRunId] = useState("");
  // Suggested scope first: the full table of contents is a correction tool, not
  // the thing a user should have to read before starting.
  const [showFullDirectory, setShowFullDirectory] = useState(false);
  const selectable = useMemo(
    () => (preview?.full_directory || []).filter((item) => !item.blocked),
    [preview],
  );
  const visibleScopeNodes = useMemo(() => {
    const directory = preview?.full_directory || [];
    if (showFullDirectory) return directory;
    const suggested = new Set(preview?.suggested_structure_node_ids || []);
    return directory.filter((item) => suggested.has(item.structure_node_id));
  }, [preview, showFullDirectory]);
  const selectedUnitCount = useMemo(
    () => (preview?.full_directory || [])
      .filter((item) => selected.includes(item.structure_node_id))
      .reduce((total, item) => total + Number(item.estimated_unit_count || 0), 0),
    [preview, selected],
  );

  function resetForObjective(value: string) {
    if (createdRunId) return;
    setObjective(value);
    setPreview(null);
    setSelected([]);
    setRangeConfirmed(false);
    setAuthorized(false);
    setError("");
  }

  async function locate() {
    if (createdRunId) return;
    if (!objective.trim()) {
      setError("请先填写本次要整理的信息。");
      return;
    }
    setBusy("preview");
    setError("");
    try {
      const result = await previewTargetedDocumentScope(documentId, objective.trim());
      setPreview(result);
      setSelected(result.suggested_structure_node_ids);
      setShowFullDirectory(false);
      setRangeConfirmed(false);
      setAuthorized(false);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy("");
    }
  }

  async function start() {
    if (!preview || !selected.length || !rangeConfirmed || !authorized) return;
    setBusy("start");
    setError("");
    let runId = createdRunId;
    try {
      if (!runId) {
        const created = await createTargetedDocumentDerivation(documentId, {
          objective_text: preview.objective_text,
          objective_hash: preview.objective_hash,
          // Canonical library sources have no legacy source run. Omitting the
          // field lets the backend apply its empty-string default; sending
          // JSON null violates the persisted request contract and returns 422.
          source_run_id: preview.source_run_id || undefined,
          source_document_id: preview.source_document_id,
          parse_run_id: preview.parse_run_id,
          document_ir_hash: preview.document_ir_hash,
          selected_structure_node_ids: selected,
          model_transmission_authorized: true,
        });
        runId = created.run_id;
        setCreatedRunId(runId);
      }
    } catch (cause) {
      // Nothing was created: the drawer stays open so the user can adjust.
      setError(cause instanceof Error ? cause.message : String(cause));
      setBusy("");
      return;
    }
    try {
      await startDocumentDistillationRun(runId);
    } catch (cause) {
      // The draft exists. Recovery belongs to the parent page, which shows this
      // run's 开始整理/重试 — creating another draft here would orphan this one.
      setBusy("");
      setOpen(false);
      if (onCreatedButNotStarted) await onCreatedButNotStarted(runId);
      else setError(cause instanceof Error ? cause.message : String(cause));
      return;
    }
    setBusy("");
    setOpen(false);
    await onStarted(runId);
  }

  // Consumed exactly once, and only while the drawer may actually be used: a
  // disabled entry must not be forced open by a URL.
  useEffect(() => {
    if (!openSignal || disabled) return;
    setOpen(true);
    onOpenSignalConsumed?.();
  }, [openSignal, disabled, onOpenSignalConsumed]);

  const triggerLabel = triggerLabelOverride || (hasCurrentDerived ? "重新按目标整理" : "按目标整理");

  return (
    <Sheet open={open} onOpenChange={(next) => { if (!busy) setOpen(next); }}>
      <SheetTrigger asChild>
        <Button disabled={disabled} variant={triggerVariant} size={triggerSize} data-testid="targeted-derivation-trigger">
          {triggerLabelOverride ? null : <FileSearch className="size-4" />}
          {triggerLabel}
        </Button>
      </SheetTrigger>
      <SheetContent
        side="right"
        aria-describedby={undefined}
        className="!w-full !max-w-2xl overflow-y-auto"
        data-testid="targeted-derivation-drawer"
      >
        <SheetHeader>
          <SheetTitle>{triggerLabel}</SheetTitle>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {hasCurrentDerived ? (
            // A new target neither replaces nor invalidates the current 整理结果;
            // only 合并发布 changes it. Saying otherwise is what made users think
            // a second objective would destroy the first one's published work.
            <div className="border-l-2 border-border bg-surface-subtle px-3 py-2 text-sm">
              这个目标会单独保存审核结果；当前整理结果只有在合并发布时才会更新，原文问答不受影响。
            </div>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="targeted-objective">这次要整理什么？</Label>
            <Textarea
              id="targeted-objective"
              value={objective}
              onChange={(event) => resetForObjective(event.target.value)}
              placeholder="例如：只整理诊断标准、评估量表、治疗与监测要求"
              rows={3}
              disabled={Boolean(createdRunId)}
            />
          </div>
          <div className="flex justify-end">
            <Button
              variant="outline"
              disabled={busy === "preview" || !objective.trim() || Boolean(createdRunId)}
              onClick={() => void locate()}
            >
              {busy === "preview" ? <Loader2 className="size-4 animate-spin" /> : <FileSearch className="size-4" />}
              定位相关范围
            </Button>
          </div>

          {preview ? (
            <section className="space-y-3 border-t pt-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold">确认本次范围</h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    这是系统建议范围，可能遗漏未召回内容。你可以打开完整目录补充。
                  </p>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-testid="targeted-directory-toggle"
                  onClick={() => setShowFullDirectory((current) => !current)}
                >
                  {showFullDirectory ? "只看建议范围" : "查看完整目录"}
                </Button>
              </div>
              <div className="max-h-72 overflow-auto rounded-md border" data-testid="targeted-scope-list">
                {visibleScopeNodes.map((item) => {
                  const checked = selected.includes(item.structure_node_id);
                  return (
                    <label
                      key={item.structure_node_id}
                      className="grid cursor-pointer grid-cols-[28px_minmax(0,1fr)_90px] gap-2 border-b px-3 py-2.5 text-sm last:border-b-0"
                    >
                      <Checkbox
                        checked={checked}
                        disabled={item.blocked}
                        onCheckedChange={(value) => {
                          setRangeConfirmed(false);
                          setAuthorized(false);
                          setSelected((current) =>
                            value === true
                              ? [...new Set([...current, item.structure_node_id])]
                              : current.filter((id) => id !== item.structure_node_id),
                          );
                        }}
                      />
                      <span className="min-w-0">
                        <span className="block font-medium">{item.label}</span>
                        {item.preview ? (
                          <span className="mt-1 block line-clamp-2 text-xs text-muted-foreground">
                            {item.preview}
                          </span>
                        ) : null}
                        {item.blocked ? (
                          <span className="mt-1 block text-xs text-danger-fg">
                            {item.blocking_reason === "table_structure_untrusted"
                              ? "表格结构尚未确认，需重新解析或完成结构确认"
                              : "该目录项不属于可摘取内容"}
                          </span>
                        ) : null}
                      </span>
                      <span className="text-right text-xs text-muted-foreground">
                        第 {item.page_numbers.join(", ") || "-"} 页
                        {!item.blocked ? <span className="mt-1 block">{item.estimated_unit_count} 个单元</span> : null}
                      </span>
                    </label>
                  );
                })}
                {!visibleScopeNodes.length ? (
                  <div className="px-4 py-10 text-center text-sm text-muted-foreground">
                    {showFullDirectory
                      ? "这份原文没有可摘取的目录项。"
                      : "没有定位到建议范围。请修改目标，或打开完整目录选择。"}
                  </div>
                ) : null}
              </div>
              {!rangeConfirmed ? (
                <div className="flex items-center justify-between gap-3">
                  <span className="text-sm text-muted-foreground">
                    已选 {selected.length} 项
                  </span>
                  <Button
                    disabled={!selected.length}
                    onClick={() => setRangeConfirmed(true)}
                  >
                    确认范围并继续
                  </Button>
                </div>
              ) : (
                <div className="space-y-3 rounded-md border p-3">
                  <div className="text-sm">
                    将处理 {selected.length} 个范围、{selectedUnitCount} 个执行单元；
                    模型请求上限为 {selectedUnitCount * 2} 次（每单元最多 2 次）。
                    可以离开页面，任务会继续运行。
                  </div>
                  <label className="flex items-start gap-2 text-sm">
                    <Checkbox
                      checked={authorized}
                      onCheckedChange={(value) => setAuthorized(value === true)}
                    />
                    <span>确认允许平台配置的摘取模型接收本次选中范围。</span>
                  </label>
                  <div className="flex justify-end">
                    <Button
                      disabled={!authorized || busy === "start"}
                      onClick={() => void start()}
                    >
                      {busy === "start" ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
                      开始整理
                    </Button>
                  </div>
                </div>
              )}
            </section>
          ) : null}
          {error ? <p className="text-sm text-danger-fg">{error}</p> : null}
          {selectable.length === 0 && preview?.full_directory.length ? (
            <p className="text-xs text-muted-foreground">
              当前命中范围都受表格结构阻断，尚未创建整理草稿。
            </p>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  );
}
