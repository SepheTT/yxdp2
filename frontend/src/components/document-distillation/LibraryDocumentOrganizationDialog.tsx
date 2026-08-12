"use client";

import { useEffect, useId, useRef, useState } from "react";
import { FileText, Loader2 } from "lucide-react";

import { createDocumentKnowledgeFromLibraryFile } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/**
 * 资料库已有文件的第一次「开始文档整理」.
 *
 * Deliberately not the upload intake dialog. The file is already chosen, already
 * parsed and already indexed, so every upload-time control (文档类型, 许可范围,
 * 解析方式, OCR 授权, 新版本) either does nothing on this path or describes a
 * choice the user does not actually have here. What is left is the only thing
 * this action cannot defer: the two values that enter the new document's
 * identity — its title and its source authority.
 *
 * Recovery of a document that already exists never reaches this component; it is
 * not a creation and must not ask for creation metadata.
 */
export function LibraryDocumentOrganizationDialog({
  open,
  fileId,
  originalName,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  fileId: string;
  originalName: string;
  onOpenChange: (open: boolean) => void;
  onCreated: (result: { document_id: string }) => void;
}) {
  const fieldId = useId();
  const titleId = `${fieldId}-title`;
  const authorityId = `${fieldId}-authority`;
  const [title, setTitle] = useState("");
  const [authority, setAuthority] = useState("");
  const [errors, setErrors] = useState<{ title?: string; authority?: string }>({});
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  // Submission is dropped synchronously: a second click can land before React
  // has re-rendered the disabled button, and two POSTs for one intent is exactly
  // what the files-row lock exists to make expensive.
  const submitting = useRef(false);

  useEffect(() => {
    if (!open) return;
    setTitle(originalName.replace(/\.[^.]+$/, ""));
    setAuthority("");
    setErrors({});
    setFailure("");
  }, [open, originalName]);

  async function submit() {
    if (submitting.current) return;
    const nextTitle = title.trim();
    const nextAuthority = authority.trim();
    const nextErrors: { title?: string; authority?: string } = {};
    if (!nextTitle) nextErrors.title = "请填写文档标题。";
    if (!nextAuthority) nextErrors.authority = "请填写来源机构。";
    if (nextErrors.title || nextErrors.authority) {
      setErrors(nextErrors);
      setFailure("");
      // Focus the first offending field, not the last one written. The shared
      // Input is a plain function component, so the id is the handle.
      const firstInvalid = document.getElementById(nextErrors.title ? titleId : authorityId);
      (firstInvalid as HTMLInputElement | null)?.focus();
      return;
    }
    submitting.current = true;
    setErrors({});
    setFailure("");
    setBusy(true);
    try {
      const created = await createDocumentKnowledgeFromLibraryFile(fileId, {
        source_title: nextTitle,
        source_authority: nextAuthority,
      });
      onOpenChange(false);
      onCreated({ document_id: created.document_id });
    } catch (cause) {
      // The form stays open with what the user typed: closing it would discard
      // the two values they just had to supply.
      setFailure(cause instanceof Error && cause.message ? cause.message : "开始文档整理失败，请稍后再试。");
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        // Closing mid-request would leave a committed document with no way back
        // to it from here.
        if (busy) return;
        onOpenChange(next);
      }}
    >
      <DialogContent
        // Both breakpoints have to be named. An unprefixed `max-w` alone
        // replaces the shared `max-w-[calc(100%-2rem)]`, so a narrow screen
        // loses its gutter; and without the `sm:` variant the shared
        // `sm:max-w-lg` (448px) still wins above it, which is narrower than this
        // form was designed for.
        //
        // The height cap is the same gutter applied vertically. The dialog is
        // centred, so a form taller than the viewport — the required-field error
        // state at 200% zoom is the real case — grows past both edges and gets
        // clipped with nothing to scroll. Capping the height and letting the
        // dialog scroll inside keeps the whole form reachable; at the compact
        // default size nothing is taller than the cap, so nothing changes.
        className="max-h-[calc(100vh-2rem)] max-w-[calc(100%-2rem)] overflow-y-auto sm:max-w-[520px]"
        data-testid="library-document-organization-dialog"
        onEscapeKeyDown={(event) => {
          if (busy) event.preventDefault();
        }}
        onInteractOutside={(event) => {
          if (busy) event.preventDefault();
        }}
        showCloseButton={!busy}
      >
        <DialogHeader>
          <DialogTitle>开始文档整理</DialogTitle>
          <DialogDescription>确认文档名称和来源后进入整理工作区。</DialogDescription>
        </DialogHeader>

        <div
          className="flex items-center gap-2 text-sm text-muted-foreground"
          data-testid="library-document-organization-file"
        >
          <FileText className="size-4 shrink-0" aria-hidden="true" />
          <span className="truncate" title={originalName}>{originalName}</span>
        </div>

        <div className="space-y-1.5">
          <Label htmlFor={titleId}>
            文档标题 <span aria-hidden="true">*</span>
          </Label>
          <Input
            id={titleId}
            value={title}
            required
            aria-required="true"
            aria-invalid={errors.title ? true : undefined}
            aria-describedby={errors.title ? `${titleId}-error` : undefined}
            onChange={(event) => setTitle(event.target.value)}
          />
          {errors.title ? (
            <p id={`${titleId}-error`} className="text-sm text-danger-fg" data-testid="library-document-organization-title-error">
              {errors.title}
            </p>
          ) : null}
        </div>

        <div className="space-y-1.5">
          <Label htmlFor={authorityId}>
            来源机构 <span aria-hidden="true">*</span>
          </Label>
          <Input
            id={authorityId}
            value={authority}
            required
            aria-required="true"
            aria-invalid={errors.authority ? true : undefined}
            aria-describedby={
              errors.authority ? `${authorityId}-error ${authorityId}-help` : `${authorityId}-help`
            }
            placeholder="例如：中华医学会"
            onChange={(event) => setAuthority(event.target.value)}
          />
          {errors.authority ? (
            <p
              id={`${authorityId}-error`}
              className="text-sm text-danger-fg"
              data-testid="library-document-organization-authority-error"
            >
              {errors.authority}
            </p>
          ) : null}
          {/* Honest about both what this value is for and what cannot be undone
              from here: there is no 资料库 entry that edits it afterwards. */}
          <p id={`${authorityId}-help`} className="text-xs leading-5 text-muted-foreground">
            用于标识文档来源和后续知识溯源，不是访问权限。当前创建后暂不能在资料库修改，请按文档标注填写。
          </p>
        </div>

        {failure ? (
          <p className="text-sm text-danger-fg" data-testid="library-document-organization-error">{failure}</p>
        ) : null}

        <DialogFooter>
          <Button variant="ghost" disabled={busy} onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            disabled={busy}
            data-testid="library-document-organization-submit"
            onClick={() => void submit()}
          >
            {busy ? <Loader2 className="size-4 animate-spin" /> : null}
            {busy ? "正在准备…" : "开始整理"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
