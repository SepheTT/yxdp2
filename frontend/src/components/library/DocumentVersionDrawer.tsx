"use client";

import { useContext, useEffect, useRef, useState } from "react";
import { useLibrarySearch } from "@/hooks/use-library-search";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ReferenceSourceContext } from "@/components/library/ReferenceSourceContext";
import {
  DRUG_IDENTITY_FIELDS,
  currentIdentityCard,
  identitySourceChanged,
  sourceVersionLabel,
} from "@/components/library/useDocumentIdentity";
import { documentTypeLabel } from "@/lib/document-types";
import {
  getDocumentIdentity,
  listLibraryFiles,
  type LibraryFile,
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
  const referenceSource = useContext(ReferenceSourceContext);
  const [reason, setReason] = useState("");
  const [target, setTarget] = useState<{ fileId: string; view: DocumentIdentityView } | null>(null);
  const targetView = target?.view;
  const search = useLibrarySearch();
  const [candidatePage, setCandidatePage] = useState(1);
  const [candidates, setCandidates] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [searching, setSearching] = useState(false);
  const [archived, setArchived] = useState(false);
  const targetRequest = useRef(0);
  const matchScope = view?.access_scope?.kb_tier === "system" || view?.access_scope?.visibility_scope === "system"
    ? "system" : "user";

  useEffect(() => {
    if (!open || search.pending || !search.query) return;
    let live = true;
    setSearching(true);
    setCandidates([]);
    void listLibraryFiles({
      q: search.query, scope: matchScope, page: candidatePage, page_size: 12,
      lifecycle_status: archived ? "archived" : "active",
      ...(matchScope === "system" ? { category: "system_knowledge_base" as const } : {}),
    }).then(result => {
      if (!live) return;
      setCandidates(result.items.filter(file => file.file_id !== fileId && file.doc_id));
      setTotal(result.total);
    }).catch(() => { if (live) setError("无法查找文件，请重新搜索。"); })
      .finally(() => { if (live) setSearching(false); });
    return () => { live = false; };
  }, [open, fileId, search.query, search.pending, matchScope, candidatePage, archived]);

  useEffect(() => {
    if (open) return;
    targetRequest.current += 1;
    setTarget(null);
    setReason("");
    setError("");
    setCandidates([]);
    setTotal(0);
    setSearching(false);
    setCandidatePage(1);
    setArchived(false);
    search.setSearchText("");
  }, [open, search.setSearchText]);
  const [busy, setBusy] = useState(false);
  const [revisionNeedsRefresh, setRevisionNeedsRefresh] = useState(false);
  const [error, setError] = useState("");

  async function checkTarget(fileId: string) {
    const request = ++targetRequest.current;
    setError("");
    setTarget(null);
    try {
      const detail = await getDocumentIdentity(fileId, referenceSource);
      if (request === targetRequest.current) setTarget({ fileId, view: detail });
    } catch (e) {
      if (request === targetRequest.current) setError(e instanceof Error ? e.message : "另一份文件加载失败");
    }
  }

  async function refreshSourceRevision() {
    try {
      const current = await getDocumentIdentity(fileId, referenceSource);
      onApply(fileId, current);
      setRevisionNeedsRefresh(false);
      onChanged?.();
      setError("资料有更新，请重新核对后再操作。");
    } catch {
      setError("暂时无法读取最新资料，请重试。");
    }
  }

  async function versionAct(action: SourceVersionMutation["action"], enabled = true) {
    if (!view || busy || revisionNeedsRefresh) return;
    setBusy(true);
    setError("");
    try {
      const result = await mutateDocumentSourceVersion(fileId, view.revision, {
        action,
        enabled,
        operation_id: crypto.randomUUID(),
        reason,
        ...(action !== "exclude" && target ? { target_file_id: target.fileId, target_revision: target.view.revision } : {}),
      }, referenceSource);
      onApply(fileId, result);
      setTarget(null);
      onChanged?.();
    } catch (e) {
      if ((e as { status?: number }).status === 409) {
        targetRequest.current += 1;
        setTarget(null);
        setRevisionNeedsRefresh(true);
        await refreshSourceRevision();
      } else {
        setError(e instanceof Error ? e.message : "版本操作失败，请重新核对");
      }
    } finally {
      setBusy(false);
    }
  }

  const sourceChanged = identitySourceChanged(currentIdentityCard(view), view);
  const isReplacementTarget = targetView?.doc_id === view?.replacement_target_doc_id;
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
          {revisionNeedsRefresh && !busy ? <Button variant="outline" size="sm" onClick={async () => {
            setBusy(true);
            try { await refreshSourceRevision(); }
            finally { setBusy(false); }
          }}>重新读取资料</Button> : null}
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
                    <a className="ml-1 text-primary underline" href={`/library?file_id=${encodeURIComponent(view.replacement_file_id)}${referenceSource ? "&reference_source=1" : ""}`}>查看新版</a>
                  ) : null}
                </p>
              ) : null}

              <section className="space-y-2">
                <div className="file-detail-section-title">和另一份文件比对</div>
                <p className="text-xs text-muted-foreground">按名称查找，然后核对发行者、适用范围和版次。</p>
                <Input {...search.inputProps} aria-label="搜索另一份文件" placeholder="输入文件名称"
                  disabled={busy} onChange={(event) => {
                    search.inputProps.onChange(event);
                    targetRequest.current += 1;
                    setTarget(null);
                    setError("");
                    setCandidatePage(1);
                  }} />
                <label className="flex items-center gap-2 text-xs">
                  <input type="checkbox" checked={archived} disabled={busy} onChange={event => {
                    targetRequest.current += 1;
                    setTarget(null);
                    setCandidatePage(1);
                    setArchived(event.target.checked);
                  }} />
                  查找已归档文件
                </label>
                {!search.pending && search.query ? (
                  <div aria-label="候选文件" className="space-y-2">
                    {searching ? <p role="status">正在查找文件…</p> : candidates.length === 0 ? <p>本页没有可选的文件</p> : null}
                    {candidates.map(file => <Button key={file.file_id} type="button" variant="outline"
                      className="w-full justify-start h-auto whitespace-normal text-left" disabled={busy}
                      aria-pressed={target?.fileId === file.file_id}
                      onClick={() => void checkTarget(file.file_id)}>
                      {file.original_name} · {documentTypeLabel(file.doc_type || "other")} · {file.created_at?.slice(0, 10) || "日期未知"}
                    </Button>)}
                    {candidatePage > 1 || candidatePage * 12 < total ? (
                      <div className="flex gap-2">
                        <Button size="sm" variant="outline" disabled={searching || candidatePage === 1} onClick={() => setCandidatePage(page => page - 1)}>上一页</Button>
                        <Button size="sm" variant="outline" disabled={searching || candidatePage * 12 >= total} onClick={() => setCandidatePage(page => page + 1)}>下一页</Button>
                      </div>
                    ) : null}
                  </div>
                ) : null}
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
                  <Button size="sm" disabled={busy || revisionNeedsRefresh || !reason.trim() || !targetView || view.source_version_state !== "current"} onClick={() => void versionAct("stage")}>
                    设为新版，替代它…
                  </Button>
                  <Button size="sm" disabled={busy || revisionNeedsRefresh || !reason.trim() || !targetView || !isReplacementTarget || view.source_version_state !== "staged" || view.state !== "confirmed" || sourceChanged} onClick={() => void versionAct("publish")}>
                    发布新版并替代旧版
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy || revisionNeedsRefresh || !reason.trim() || !targetView || !isReplacementTarget || !view.replacement_target_doc_id || view.source_version_state !== "current"} onClick={() => void versionAct("undo")}>
                    撤销替代
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy || revisionNeedsRefresh || !reason.trim() || !targetView || view.source_version_state !== "current"} onClick={() => void versionAct("family")}>
                    设为重复副本
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy || revisionNeedsRefresh || !reason.trim() || view.source_version_state !== "current"} onClick={() => void versionAct("exclude", !view.default_retrieval_excluded)}>
                    {view.default_retrieval_excluded ? "恢复默认检索" : "不参与默认检索"}
                  </Button>
                </div>
                <p className="text-xs leading-5 text-muted-foreground">
                  设为新版先登记，发布后才替换旧版。设为重复副本会保留这份原件，但默认问答跳过它。“不参与默认检索”同样保留原件和历史引用，可以恢复。
                </p>
              </section>

              <p className="text-[11px] text-muted-foreground">
                可见范围：{accessLabel(view.access_scope)}
              </p>
            </>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  );
}
