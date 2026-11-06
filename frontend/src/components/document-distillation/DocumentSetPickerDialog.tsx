"use client";

import { useEffect, useMemo, useState } from "react";
import { Files, Loader2, Search } from "lucide-react";
import type { DistilledDocument } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export function DocumentSetPickerDialog({
  open,
  documents,
  onOpenChange,
  onCreate,
  controlledEvidence = false,
}: {
  open: boolean;
  documents: DistilledDocument[];
  onOpenChange: (open: boolean) => void;
  onCreate: (documentIds: string[]) => Promise<void>;
  controlledEvidence?: boolean;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) {
      setSelected([]);
      setQuery("");
      setError("");
    }
  }, [open]);

  const filtered = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return documents;
    return documents.filter((document) => document.title.toLowerCase().includes(normalized));
  }, [documents, query]);

  function toggle(documentId: string, checked: boolean) {
    setError("");
    setSelected((current) => {
      if (!checked) return current.filter((value) => value !== documentId);
      if (current.includes(documentId)) return current;
      const limit = controlledEvidence ? 3 : 5;
      if (current.length >= limit) {
        setError(`一次最多选择 ${limit} 份文档`);
        return current;
      }
      return [...current, documentId];
    });
  }

  async function create() {
    if (busy || selected.length === 0) return;
    setBusy(true);
    setError("");
    try {
      await onCreate(selected);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "会话创建失败");
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={value => { if (!busy) onOpenChange(value); }}>
      <DialogContent className="max-w-lg p-0" showCloseButton={!busy}>
        <DialogHeader className="border-b border-faint px-5 py-4 text-left">
          <DialogTitle className="flex items-center gap-2 text-base">
            <Files className="size-4 text-primary" />
            选择已审核文档
          </DialogTitle>
          <DialogDescription>
            {controlledEvidence
              ? "选择 2–3 份当前版本文档，进入受控摘录或受限解释。"
              : "选择 1–5 份当前版本文档，新建一次独立问答会话。"}
          </DialogDescription>
        </DialogHeader>
        <div className="px-5 py-4">
          <label className="flex h-9 items-center gap-2 rounded-sm border border-border bg-surface px-3 text-sm">
            <Search className="size-4 text-muted-foreground" />
            <input
              disabled={busy}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="min-w-0 flex-1 bg-transparent outline-none"
              placeholder="搜索文档"
            />
          </label>
          <div className="mt-3 max-h-72 overflow-y-auto border-y border-faint">
            {filtered.map((document) => {
              const checked = selected.includes(document.document_id);
              return (
                <label key={document.document_id} className="flex cursor-pointer items-start gap-3 border-b border-faint px-2 py-3 last:border-b-0 hover:bg-surface-subtle">
                  <Checkbox
                    disabled={busy}
                    checked={checked}
                    onCheckedChange={(value) => toggle(document.document_id, value === true)}
                    aria-label={`选择 ${document.title}`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium text-foreground">{document.title}</span>
                    <span className="mt-0.5 block text-xs text-muted-foreground">当前版本 v{document.current_version_number || "-"}</span>
                  </span>
                </label>
              );
            })}
            {filtered.length === 0 ? <p className="px-2 py-8 text-center text-sm text-muted-foreground">没有可选的已审核文档</p> : null}
          </div>
          {error ? <p className="mt-2 text-sm text-danger-fg">{error}</p> : null}
        </div>
        <div className="flex items-center justify-between border-t border-faint px-5 py-3">
          <span className="text-xs text-muted-foreground">已选择 {selected.length}/{controlledEvidence ? 3 : 5}</span>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)} disabled={busy}>取消</Button>
            <Button type="button" size="sm" onClick={() => void create()} disabled={busy || selected.length < (controlledEvidence ? 2 : 1)}>
              {busy ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
              开始问答
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
