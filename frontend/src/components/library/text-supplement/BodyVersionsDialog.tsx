"use client";
import { ReferenceSourceContext } from "../ReferenceSourceContext";
import { shortLocalTime } from "@/lib/local-time";
import { useContext, useEffect, useState } from "react";
import { toast } from "sonner";
import {
  getBodyVersions,
  previewBodyRollback,
  rollbackBodyVersion,
  revertTextSupplement,
  type BodyPair,
  type BodyVersion,
  type BodyRollbackPreview,
  type LibraryFile,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
} from "@/components/ui/alert-dialog";
import { ConfirmationLine, supplementSummary } from "./TextSupplementShared";
const names: Record<string, string> = {
  initial_parse: "首次识别",
  reparse: "重新识别",
  text_supplement: "正文补录",
  table_repair: "表格修复",
  figure_repair: "流程图修订",
  projection_rebuild: "重建索引（正文未变）",
};
const pair = (v: BodyVersion): BodyPair => ({
  parse_run_id: v.parse_run_id,
  projection_id: v.projection_id,
});
export function BodyVersionsDialog({
  file,
  open,
  onOpenChange,
  onChanged,
}: {
  file: LibraryFile;
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onChanged: () => void;
}) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [activationEvents, setActivationEvents] = useState<
    { reason: string; actor: string; time: string }[]
  >([]);
  const [versions, setVersions] = useState<BodyVersion[]>([]),
    [error, setError] = useState(""),
    [preview, setPreview] = useState<BodyRollbackPreview | null>(null),
    [reason, setReason] = useState(""),
    [busy, setBusy] = useState(false);
  const load = () =>
    getBodyVersions(file.doc_id!, referenceSource)
      .then((r) => {
        setVersions(r.versions);
        setActivationEvents(r.activation_events || []);
      })
      .catch((e) => setError(e.message));
  useEffect(() => {
    if (open && file.doc_id) void load();
  }, [open, file.doc_id, referenceSource]);
  const current = versions.find((v) => v.current);
  const action = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      await load();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作未完成。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] sm:max-w-[840px] overflow-auto">
        <DialogHeader>
          <DialogTitle>正文版本记录 · {file.original_name}</DialogTitle>
          <DialogDescription>
            原 PDF 没变过。这里是系统读这份 PDF
            得到的文字的各个版本。（和“管理版本”不同：那里是换原文件。）
          </DialogDescription>
        </DialogHeader>
        {error ? (
          <p role="alert" className="text-sm text-danger-fg">
            {error}
          </p>
        ) : null}
        {versions.map((v) => (
          <div key={v.body_version_id} className="rounded-lg border p-3">
            <div className="flex items-center justify-between gap-3">
              <p className="text-sm">
                {shortLocalTime(v.activated_at || v.created_at)}{" "}
                {v.change_kind === "text_supplement"
                  ? `补录 ${v.delta_operations.length} 处（${[...new Set(v.confirmation_summary.map((c) => c.confirmed_by?.display_name || c.confirmed_by?.username || c.account_snapshot?.display_name || "代核"))].join("、")}确认）`
                  : `${names[v.change_kind] || "正文版本"}${v.actor && !v.actor.includes("历史记录未提供") ? `（${v.actor}）` : ""}`}
                {v.current ? " · 当前" : ""}
              </p>
              {v.can_rollback && current ? (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() =>
                    void action(async () => {
                      setReason("");
                      setPreview(await previewBodyRollback(file.doc_id!, pair(v), pair(current), referenceSource));
                    })
                  }
                >
                  退回到这个版本
                </Button>
              ) : null}
            </div>
            {v.blocked_reason ? (
              <p className="mt-2 text-xs text-muted-foreground">{v.blocked_reason}</p>
            ) : null}
            <details open={v.current}>
              <summary className="cursor-pointer text-xs text-muted-foreground">查看改动</summary>
              <div className="mt-3 space-y-2 text-sm">
                <p>
                  累计包含补录 {v.effective_supplements.length} 处 · 表格 / 流程图修复{" "}
                  {v.repair_manifest.filter((x) => x.change_kind !== "text_supplement").length} 处
                </p>
                <p className="text-xs text-muted-foreground">本次新增 / 更正 / 撤销</p>
                {v.delta_operations.map((op) => (
                  <p key={op.operation_id}>
                    第 {op.page_no} 页 ·{" "}
                    {op.operation_kind === "revert" ? "撤销" : op.ranges.length ? "更正" : "新增"} ·{" "}
                    {supplementSummary(op)}
                  </p>
                ))}
                {v.delta_repairs?.map((c) => (
                  <p key={c.change_id}>
                    第 {c.page_no} 页 · {names[c.change_kind]} · {c.text} · {c.change_id}
                  </p>
                ))}
                <p className="text-xs text-muted-foreground">此版本累计补录</p>
                {v.effective_supplements.map((op) => (
                  <div key={op.operation_id} className="rounded border p-2">
                    <p>
                      第 {op.page_no} 页 · {supplementSummary(op)}
                    </p>
                    <ConfirmationLine value={op.confirmation_receipt} />
                    {v.current &&
                    v.can_rollback === false &&
                    file.text_supplement_summary?.can_write ? (
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={busy}
                        onClick={() =>
                          void action(async () => {
                            await revertTextSupplement(
                              file.doc_id!,
                              op.draft_id,
                              op.operation_id,
                              pair(v),
                            );
                            toast.success("撤销草稿已生成，请打开补录编辑器逐条确认、应用。");
                          })
                        }
                      >
                        撤销这处
                      </Button>
                    ) : null}
                  </div>
                ))}
                {v.repair_manifest
                  .filter((c) => c.change_kind !== "text_supplement")
                  .map((c) => (
                    <div className="rounded border p-2" key={c.change_id}>
                      <p>
                        第 {c.page_no} 页 · {names[c.change_kind]} · {c.text}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        来源操作：{c.change_id}
                        {c.confirmation_type === "human" ? " · 人工确认" : ""}
                        {c.confirmed_by ? ` · ${c.confirmed_by}` : ""}
                        {c.confirmed_at ? ` · ${shortLocalTime(c.confirmed_at)}` : ""}
                      </p>
                    </div>
                  ))}
              </div>
            </details>
          </div>
        ))}
        {activationEvents.length ? (
          <details>
            <summary className="cursor-pointer text-sm font-semibold">退回记录</summary>
            {activationEvents.map((e, i) => (
              <p className="my-2 text-sm" key={i}>
                {shortLocalTime(e.time)} · {e.actor} · 退回原因：{e.reason}
              </p>
            ))}
          </details>
        ) : null}
        <AlertDialog
          open={!!preview}
          onOpenChange={(v) => {
            if (!v) setPreview(null);
          }}
        >
          <AlertDialogContent className="sm:max-w-[700px]">
            <AlertDialogHeader>
              <AlertDialogTitle>退回到这个正文版本？</AlertDialogTitle>
              <AlertDialogDescription>
                原 PDF
                不变；这些记录会保留，以后可以重新提交。以前的回答和报告不受影响，仍指向当时的内容。
              </AlertDialogDescription>
            </AlertDialogHeader>
            <div className="max-h-60 overflow-auto text-sm">
              <p>
                表格修复：
                {[...(preview?.removed_changes || []), ...(preview?.restored_changes || [])].some(
                  (c) => c.change_kind === "table_repair",
                )
                  ? "有"
                  : "无"}
              </p>
              <p>这些改动将不再生效：</p>
              {preview?.removed_changes.map((c) => (
                <p key={c.change_id}>
                  第 {c.page_no} 页 · {names[c.change_kind]} · {c.text}
                </p>
              ))}
              {preview?.restored_changes.length ? <p className="mt-2">将恢复：</p> : null}
              {preview?.restored_changes.map((c) => (
                <p key={c.change_id}>
                  第 {c.page_no} 页 · {names[c.change_kind]} · {c.text}
                </p>
              ))}
              {preview?.body_unchanged ? <p>正文未变，仅切换索引版本。</p> : null}
            </div>
            <label className="text-sm">
              退回原因（必填）
              <textarea
                className="mt-1 w-full rounded border p-2"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </label>
            <AlertDialogFooter>
              <AlertDialogCancel>取消</AlertDialogCancel>
              <Button
                variant="destructive"
                className="bg-danger-fg text-white hover:bg-danger-fg/90"
                disabled={!reason.trim() || busy}
                onClick={() =>
                  void action(async () => {
                    await rollbackBodyVersion(file.doc_id!, preview!, reason);
                    setPreview(null);
                    toast.success("已退回指定正文版本。");
                  })
                }
              >
                退回
              </Button>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </DialogContent>
    </Dialog>
  );
}
