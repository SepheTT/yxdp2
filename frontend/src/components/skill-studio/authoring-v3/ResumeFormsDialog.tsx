"use client";

import { useEffect, useState } from "react";
import { listAuthoringForms, type AuthoringFormList } from "@/lib/api";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { processingOptions } from "./form-content";
import { formError } from "./use-authoring-form";

export function ResumeFormsDialog({ open, onClose, onSelect }: {
  open: boolean; onClose: () => void; onSelect: (id: string, workspace: boolean) => void;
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
      .catch(err => { if (!cancelled) setError(formError(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, page, refresh]);
  return <Dialog open={open} onOpenChange={value => { if (!value) onClose(); }}>
    <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-xl">
      <DialogHeader><DialogTitle>继续上次的创建</DialogTitle><DialogDescription>这里只列出你本人保存的未发布草稿，按最近保存时间排列。</DialogDescription></DialogHeader>
      {loading && <p role="status">正在加载…</p>}
      {error && <div role="alert" className="space-y-2 text-sm"><p>{error}</p><Button variant="outline" onClick={() => setRefresh(value => value + 1)}>重新加载列表</Button></div>}
      {result && <div className="space-y-2">
        {result.items.length === 0 && <p className="text-sm text-muted-foreground">还没有保存的未完成表单。</p>}
        {result.items.map((item) => <Button key={item.form_draft_id} variant="outline" className="h-auto w-full min-w-0 justify-start whitespace-normal p-3 text-left"
          onClick={() => onSelect(item.form_draft_id, Object.prototype.hasOwnProperty.call(item, "workspace_entry"))}>
          <span className="min-w-0 break-words">{item.name?.trim() || "未命名能力"} · {item.entry_pending ? "已保存原话" : item.mode === "workflow" ? "流程" : processingOptions.find(option => option.key === (item.processing || "material"))?.title}<span className="mt-1 block text-xs font-normal text-muted-foreground">最近保存：{new Date(item.updated_at).toLocaleString("zh-CN")} · {item.authoring_profile === 'b1_light/v1' ? item.authoring_status === 'complete' ? '草稿已完成，尚未试用' : '主要要求仍需核对' : item.authoring_flow === 'questions_v1' ? item.authoring_status === 'complete' ? '内容已确认，尚未生成运行版本' : item.authoring_status === 'stale' ? '完成已过期' : '仍待补充' : item.waiting_for_rule_package ? `等待规则包${item.rule_package_wait_stale ? "（可能过期）" : ""}` : item.state === "applied" ? "已有未发布稿" : "未完成"}</span>{item.authoring_profile === 'b1_light/v1' ? <span className="mt-1 block text-xs">已确认 {item.questionnaire_progress?.confirmed||0}/{item.questionnaire_progress?.total||10}</span> : item.questionnaire_progress && <span className="mt-1 block text-xs">待补 {item.questionnaire_progress.pending} 表 · 待重核 {item.questionnaire_progress.stale} 表 · 覆盖有效 {item.questionnaire_progress.resolved_count}/{item.questionnaire_progress.total_instances}</span>}</span>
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
