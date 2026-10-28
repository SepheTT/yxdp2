"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import {
  DRUG_IDENTITY_FIELDS,
  currentIdentityCard,
  identitySourceChanged,
  sourceVersionLabel,
} from "@/components/library/useDocumentIdentity";
import { documentTypeLabel } from "@/lib/document-types";
import {
  getDocumentIdentity,
  mutateDocumentSourceVersion,
  type DocumentIdentityCard,
  type DocumentIdentityView,
  type SourceVersionMutation,
} from "@/lib/api";

function accessLabel(scope?: Record<string, string | null>) {
  const tier = scope?.kb_tier || (scope?.visibility_scope === "system" ? "system" : scope?.visibility_scope === "user" ? "personal" : "unknown");
  if (tier === "system") return "系统知识库";
  if (tier === "department") return "科室知识库";
  if (tier === "personal") return "个人资料";
  return "待核实";
}

function productLabel(card: DocumentIdentityCard | null) {
  return DRUG_IDENTITY_FIELDS
    .filter(([key]) => card?.product[key] && (!Array.isArray(card.product[key]) || (card.product[key] as string[]).length))
    .map(([key, title]) => `${title}：${Array.isArray(card?.product[key]) ? (card!.product[key] as string[]).join("、") : card?.product[key]}`)
    .join("；") || "未填写";
}

/**
 * 原文版本与重复副本: declare this file a newer edition of another, publish or
 * undo that replacement, mark it a duplicate copy, or keep it out of default
 * retrieval. Same requests and the same guards as before; only the wording and
 * the place changed.
 */
export function DocumentVersionDrawer({
  open,
  onOpenChange,
  fileId,
  fileName,
  view,
  loadError,
  onApply,
  onChanged,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  fileId: string;
  fileName: string;
  view: DocumentIdentityView | null;
  loadError?: string;
  onApply: (fileId: string, view: DocumentIdentityView) => void;
  /** Page-level refresh that keeps this file selected. */
  onChanged?: () => void;
}) {
  const [reason, setReason] = useState("");
  const [targetFile, setTargetFile] = useState("");
  const [targetView, setTargetView] = useState<DocumentIdentityView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function checkTarget() {
    setBusy(true);
    setError("");
    setTargetView(null);
    try {
      setTargetView(await getDocumentIdentity(targetFile.trim()));
    } catch (e) {
      setError(e instanceof Error ? e.message : "另一份文件加载失败");
    } finally {
      setBusy(false);
    }
  }

  async function versionAct(action: SourceVersionMutation["action"], enabled = true) {
    if (!view || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await mutateDocumentSourceVersion(fileId, view.revision, {
        action,
        enabled,
        operation_id: crypto.randomUUID(),
        reason,
        ...(action !== "exclude" && targetView ? { target_file_id: targetFile.trim(), target_revision: targetView.revision } : {}),
      });
      onApply(fileId, result);
      setTargetView(null);
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "版本操作失败，请重新核对");
    } finally {
      setBusy(false);
    }
  }

  const sourceChanged = identitySourceChanged(currentIdentityCard(view), view);
  const targetCard = targetView ? targetView.card ?? targetView.draft : null;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full gap-0 p-0 sm:max-w-[640px]" data-testid="document-version-drawer">
        <SheetHeader className="border-b border-faint px-5 py-4 pr-12">
          <SheetTitle>管理版本</SheetTitle>
          <SheetDescription className="truncate">{fileName}</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4 text-sm">
          {error || loadError ? <p role="alert" className="text-danger-fg">{error || loadError}</p> : null}
          {!view && !loadError ? <p className="text-muted-foreground">正在加载版本信息…</p> : null}
          {view ? (
            <>
              <p data-testid="source-version-status">
                现在是：{sourceVersionLabel(view.source_version_state)}
                {view.default_retrieval_excluded ? " · 不参与默认检索" : ""}
              </p>
              {view.source_version_state === "superseded" ? (
                <p className="text-xs text-muted-foreground">
                  已被新版替代；以前的回答引用仍指向这份原文。
                  {view.replacement_file_id ? (
                    <a className="ml-1 text-primary underline" href={`/library?file_id=${encodeURIComponent(view.replacement_file_id)}`}>查看新版</a>
                  ) : null}
                </p>
              ) : null}

              <section className="space-y-2">
                <div className="file-detail-section-title">和另一份文件比对</div>
                <p className="text-xs text-muted-foreground">
                  填入旧版或主副本的文件编号，先核对双方的发行者、系列、产品、适用范围和版次。
                </p>
                <div className="flex gap-2">
                  <Input
                    aria-label="替代目标文件编号"
                    placeholder="另一份文件的编号"
                    value={targetFile}
                    disabled={busy}
                    onChange={(e) => { setTargetFile(e.target.value); setTargetView(null); }}
                  />
                  <Button size="sm" variant="outline" disabled={busy || !targetFile.trim()} onClick={() => void checkTarget()}>
                    核对这份文件
                  </Button>
                </div>
                {targetView ? (
                  <p data-testid="version-target" className="rounded-md border border-faint bg-surface-subtle px-3 py-2 text-xs leading-5">
                    {targetView.doc_title || "未命名文档"} · {sourceVersionLabel(targetView.source_version_state)} · {documentTypeLabel(targetView.formal.doc_type)}
                    {" · "}版本 {targetView.formal.version_label || "未填写"} · 发行者 {targetCard?.publisher || "待核对"}
                    {" · "}适用范围 {targetCard?.applicable_departments.join("、") || "未填写"} / {targetCard?.diseases.join("、") || "未填写"}
                    {" · "}可见范围 {accessLabel(targetView.access_scope)} · 产品 {productLabel(targetCard)}
                  </p>
                ) : null}
                {targetView && view.source_version_state === "staged" && targetView.doc_id === view.replacement_target_doc_id ? (
                  <p data-testid="version-impact" className="text-xs text-muted-foreground">
                    发布后：旧文档 {targetView.source_version_state === "current" && !targetView.default_retrieval_excluded ? 1 : 0} 篇退出默认检索，新文档 {view.default_retrieval_excluded ? 0 : 1} 篇进入。实际能查到什么仍取决于使用者权限、知识库设置和索引状态。
                  </p>
                ) : null}
              </section>

              <section className="space-y-2">
                <div className="file-detail-section-title">操作</div>
                <Textarea
                  aria-label="核对说明"
                  rows={2}
                  placeholder="核对说明（必填），例如：同一学会 2026 版替代 2021 版"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" disabled={busy || !reason.trim() || !targetView || view.source_version_state !== "current"} onClick={() => void versionAct("stage")}>
                    设为新版，替代它…
                  </Button>
                  <Button size="sm" disabled={busy || !reason.trim() || !targetView || view.source_version_state !== "staged" || view.state !== "confirmed" || sourceChanged} onClick={() => void versionAct("publish")}>
                    发布新版并替代旧版
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy || !reason.trim() || !targetView || !view.replacement_target_doc_id || view.source_version_state !== "current"} onClick={() => void versionAct("undo")}>
                    撤销替代
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy || !reason.trim() || !targetView || view.source_version_state !== "current"} onClick={() => void versionAct("family")}>
                    设为重复副本
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy || !reason.trim() || view.source_version_state !== "current"} onClick={() => void versionAct("exclude", !view.default_retrieval_excluded)}>
                    {view.default_retrieval_excluded ? "恢复默认检索" : "不参与默认检索"}
                  </Button>
                </div>
                <p className="text-xs leading-5 text-muted-foreground">
                  设为新版后，新版先不参与默认检索，旧版照常可用；发布时会再核对一次。原文都会保留，重复副本默认不检索。每次操作都记下核对说明，可在“校对身份”的核对记录里查看。
                </p>
              </section>

              <p className="text-[11px] text-muted-foreground" data-testid="version-tech-info">
                文档系列编号：{view.document_family_key} · 可见范围：{accessLabel(view.access_scope)}
              </p>
            </>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  );
}
