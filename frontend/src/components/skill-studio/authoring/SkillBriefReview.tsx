"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Loader2, Pencil } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import type { SkillBrief, SkillBriefCoverage } from "@/lib/api";

export function SkillBriefReview({ brief, coverage, busy, onDirtyChange, onSave, onConfirm, onChangePath }: {
  brief: SkillBrief; coverage?: SkillBriefCoverage | null; busy: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  onSave: (text: string) => Promise<void>; onConfirm: () => void; onChangePath: (text: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(brief.raw_text);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { setText(brief.raw_text); setEditing(false); heading.current?.focus(); }, [brief.content_hash, brief.raw_text]);
  const dirty = text !== brief.raw_text;
  useEffect(() => { onDirtyChange?.(dirty); return () => onDirtyChange?.(false); }, [dirty, onDirtyChange]);
  return (
    <section className="space-y-4 rounded-lg border border-border bg-card p-4 sm:p-5" data-testid="skill-brief-review">
      <header className="flex flex-wrap items-start justify-between gap-3"><div><h2 ref={heading} tabIndex={-1} className="rounded text-lg font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">核对你的要求</h2><p className="mt-1 text-sm text-muted-foreground">按原文换行列出。看一遍，改好后再确认；现在还不会创建或发布能力。</p></div><span className="rounded-md bg-secondary px-2 py-1 text-xs text-muted-foreground">{brief.confirmation ? "这版需求已确认" : "等你确认"}</span></header>
      <div className="flex flex-wrap gap-x-5 gap-y-2 rounded-md bg-surface-raised px-3 py-2 text-xs text-muted-foreground">
        <span>处理：{{ single: "一次住院", batch: "一批住院", table: "独立表格", question: "资料问答", document: "整理文档" }[brief.choices.object]}</span>
        <span>来源：{{ records: "病历中心", runtime: "运行时提供", bound: "绑定资料", undecided: "还没决定", operation: "信息中心取数" }[brief.choices.source]}</span>
        <span>结果：{{ text: "页面文字", json: "结构化结果", file: "可下载文件", report: "检查报告" }[brief.choices.result]}</span>
        <Button type="button" variant="link" size="sm" className="h-auto px-0 text-xs" onClick={() => onChangePath(text)} disabled={busy}>修改平台选择或绑定资料</Button>
      </div>
      {brief.platform_gaps.length > 0 ? <div role="alert" className="rounded-md border border-warning-border bg-warning-bg p-3 text-sm text-warning-fg"><p className="font-medium">这些地方目前接不上</p><ul className="mt-2 list-disc space-y-1 pl-4">{brief.platform_gaps.map((g, i) => <li key={i}>{g.message}</li>)}</ul><p className="mt-2 text-xs">请自行改写或拆分需求，再确认可支持的部分；不会把部分完成当成完整完成。</p></div> : null}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="min-w-0 space-y-3"><div className="flex items-center justify-between"><h3 className="text-sm font-medium">你写的要求</h3><Button type="button" variant="ghost" size="sm" onClick={() => setEditing(!editing)} disabled={busy}><Pencil aria-hidden="true" className="h-3.5 w-3.5" />{editing ? "收起编辑" : "直接修改"}</Button></div>
          {editing ? <div className="space-y-2"><Label htmlFor="brief-review-text">修改这版要求（可以增删、分行）</Label><Textarea id="brief-review-text" rows={12} value={text} disabled={busy} onChange={e => setText(e.target.value)} className="resize-y leading-7" /><p className="text-xs text-muted-foreground">修改后需要重新确认，原来的覆盖记录立即失效。</p><Button type="button" size="sm" disabled={busy || !dirty || !text.trim() || Array.from(text).length > 32000} onClick={() => void onSave(text)}>保存修改，重新核对</Button></div> :
          <ol className="space-y-2">{brief.points.map((p, i) => { const item = coverage?.items.find(c => c.point_id === p.id); return <li key={p.id} className="rounded-md border border-border p-3"><div className="flex items-start gap-2"><span className="mt-0.5 text-xs text-muted-foreground">{i + 1}.</span><p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-7">{p.text}</p></div>{item ? <details className="mt-2 text-xs"><summary className="cursor-pointer text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{item.status === "retained" ? "原文已放进执行内容 · 实现方式待你核对" : "未找到执行内容中的对应原文"}</summary>{item.executable_targets.map(t => <div key={t.path} className="mt-2 rounded bg-surface-raised p-2"><p className="break-all text-muted-foreground">位置：{t.skill_version_id ? `已发布单份检查 · 版本 ${t.skill_version_id}` : t.path.startsWith("skill_spec") ? "能力的执行说明" : "流程的判断步骤"}</p><p className="mt-1 whitespace-pre-wrap break-words">{t.quote}</p></div>)}</details> : null}</li>; })}</ol>}
        </div>
        <div className="min-w-0 space-y-3"><h3 className="text-sm font-medium">对照原文</h3><div className="rounded-md border border-border bg-surface-raised p-3"><p className="whitespace-pre-wrap break-words text-sm leading-7">{brief.raw_text}</p></div>{brief.original_text !== brief.raw_text ? <details className="text-xs text-muted-foreground"><summary className="cursor-pointer focus-visible:ring-2 focus-visible:ring-ring">查看最初提交的原文</summary><p className="mt-2 whitespace-pre-wrap break-words leading-6">{brief.original_text}</p></details> : null}<ul className="space-y-2 text-xs leading-relaxed text-muted-foreground">{brief.notices.map(n => <li key={n}>{n}</li>)}</ul></div>
      </div>
      <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4"><p className="max-w-xl text-xs text-muted-foreground">{coverage ? "保留原文不代表脚本、流程或专业判断正确。请逐项查看当前草稿，应用后仍是未发布版本。" : "确认后才会生成草稿。不会自动试跑，不会自动发布。"}</p><Button type="button" disabled={busy || dirty || brief.platform_gaps.length > 0} onClick={onConfirm}>{busy ? <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" /> : <Check aria-hidden="true" className="h-4 w-4" />}{coverage ? "确认这些要求，重新生成" : "确认这些要求并生成草稿"}</Button></footer>
    </section>
  );
}
