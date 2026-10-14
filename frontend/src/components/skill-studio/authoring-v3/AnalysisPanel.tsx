"use client";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import type { AuthoringAnalysisState } from "./use-authoring-analysis";

export function AnalysisPanel({ state, disabled, dirty, saved }: { state: AuthoringAnalysisState; disabled: boolean; dirty: boolean; saved: boolean }) {
  const sections = state.targets;
  const total = sections.length;
  const workflow = !sections.some(item => item.key === "steps");
  const unit = workflow ? "栏/卡片" : "栏";
  const completed = state.analysis?.targets.filter(item => item.status === "completed").length || 0;
  return <Card className="min-w-0"><CardHeader><CardTitle className="text-base">AI 辅助分析</CardTitle>
    <p className="text-sm leading-6 text-muted-foreground">逐栏找出需要核对的地方，由你修改原文。建议可以忽略。</p></CardHeader>
    <CardContent className="min-w-0 space-y-3 text-sm">
      <div role="status" aria-live="polite" className="space-y-2">
        {(dirty || !saved) && <p>请先保存原文，再开始分析。</p>}
        {state.stale && <p>待重新分析 · 填写内容、文件或资料已变化，旧批注不能代表当前原文。</p>}
        {state.running && <p>正在分析{state.active ? `「${sections.find(item => item.key === state.active)?.title}」` : "准备中"} · {completed}/{total} {unit}已完成</p>}
        {!state.running && state.analysis && !state.stale && <p>{state.analysis.status === "cancelled" ? "已取消，已完成栏目的批注仍可核对。" : completed === total && !Object.keys(state.failures).length ? (workflow ? "分析已完成，请逐条核对批注。" : "七栏分析已完成，请逐条核对批注。") : `分析未全部完成 · ${completed}/{total} {unit}已完成`}</p>}
        {state.mustFix && <p>平台目前做不到的要求还未解决，请修改并重新核对后生成。</p>}
      </div>
      {state.error && <p role="alert">{state.error}</p>}
      {!!state.analysis?.platform_issues.length && <ul className="space-y-2 [overflow-wrap:anywhere]">{state.analysis.platform_issues.map((issue, index) =>
        <li key={index}>必须修改 · {"message_template" in issue ? issue.message_template : "请按栏目提示修改后重新核对。"}</li>)}</ul>}
      {state.running ? <Button variant="outline" onClick={state.cancel}>取消分析</Button>
        : <Button variant="outline" disabled={disabled || dirty || !saved} onClick={() => void state.start()}>{state.analysis || state.error ? "重新分析" : "开始分析"}</Button>}
      {state.analysis && <ol className="space-y-1 text-xs text-muted-foreground">{sections.map(item => {
        const target = state.analysis?.targets.find(target => target.target_id === item.key);
        const label = state.stale ? "待重新分析" : state.active === item.key ? "正在分析" : state.failures[item.key] || target?.status === "failed" ? "未完成" : target?.status === "completed" ? "已完成" : state.analysis?.status === "cancelled" ? "已取消" : "待分析";
        return <li key={item.key}><button className="max-w-full text-left hover:underline" onClick={() => document.getElementById(`annotations-${item.key}`)?.scrollIntoView({ block: "center", behavior: "smooth" })}>{item.title} · {label}</button></li>;
      })}</ol>}
    </CardContent></Card>;
}
