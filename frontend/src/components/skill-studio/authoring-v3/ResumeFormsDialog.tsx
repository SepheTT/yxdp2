"use client";

import { useEffect, useState } from "react";
import { ApiRequestError, listAuthoringForms, type AuthoringFormList } from "@/lib/api";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

const listError = (error: unknown) => error instanceof ApiRequestError && error.status === 403
  ? "你目前没有查看草稿列表的权限。" : "草稿列表暂时没有加载出来，请稍后重新加载。";

/** Drafts made before 新建技能 open read-only, so the list says so before the author picks one. */
export function ResumeFormsDialog({ open, onClose, onSelect }: {
  open: boolean; onClose: () => void; onSelect: (id: string) => void;
}) {
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [result, setResult] = useState<AuthoringFormList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => { if (!open) setPage(1); }, [open]);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true); setError(null); setResult(null);
    void listAuthoringForms({ page, page_size: 10 }).then(value => { if (!cancelled) setResult(value); })
      .catch(err => { if (!cancelled) setError(listError(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, page, refresh]);
  return <Dialog open={open} onOpenChange={value => { if (!value) onClose(); }}>
    <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-xl">
      <DialogHeader><DialogTitle>继续上次的创建</DialogTitle><DialogDescription>这里只列出你本人保存的未发布草稿，按最近保存时间排列。</DialogDescription></DialogHeader>
      {loading && <p role="status">正在加载…</p>}
      {error && <div role="alert" className="space-y-2 text-sm"><p>{error}</p><Button variant="outline" onClick={() => setRefresh(value => value + 1)}>重新加载列表</Button></div>}
      {result && <div className="space-y-2">
        {result.items.length === 0 && <p className="text-sm text-muted-foreground">还没有保存的草稿。</p>}
        {result.items.map((item) => <Button key={item.form_draft_id} variant="outline" className="h-auto w-full min-w-0 justify-start whitespace-normal p-3 text-left"
          onClick={() => onSelect(item.form_draft_id)}>
          <span className="min-w-0 break-words">{item.name?.trim() || "未命名能力"}{Object.prototype.hasOwnProperty.call(item, "workspace_entry") ? "" : " · 旧草稿（只读）"}<span className="mt-1 block text-xs font-normal text-muted-foreground">最近保存：{new Date(item.updated_at).toLocaleString("zh-CN")}</span></span>
        </Button>)}
        {result.total > 10 && <div className="flex items-center justify-between pt-2">
          <Button variant="outline" disabled={page === 1} onClick={() => setPage(value => value - 1)}>上一页</Button>
          <span className="text-xs">第 {page} 页</span>
          <Button variant="outline" disabled={page * 10 >= result.total} onClick={() => setPage(value => value + 1)}>下一页</Button>
        </div>}
      </div>}
    </DialogContent>
  </Dialog>;
}
