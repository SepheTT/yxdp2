"use client";

import { AnalysisFailureMessage } from "./AnalysisFailureMessage";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { AuthoringAnnotation } from "@/lib/api";
import { annotationRange } from "./AnnotatedField";
import type { AuthoringAnalysisState } from "./use-authoring-analysis";

export function focusAnnotation(item: AuthoringAnnotation, text: string, stale: boolean) {
  const range = stale ? null : annotationRange(text, item);
  const editor = document.getElementById(item.step_id ? `step-${item.step_id}-${item.field_key}` : `form-${item.field_key}`) as HTMLTextAreaElement | null;
  const mark = Array.from(document.querySelectorAll<HTMLElement>("mark[data-annotation-ids]")).find(element => element.dataset.annotationIds?.split(" ").includes(item.id));
  if (range && editor && mark && editor.value === text.replace(/\r\n?/g, "\n")) {
    // Textareas normalize line endings; anchors/highlights retain saved raw UTF-16.
    const offset = (position: number) => text.slice(0, position).replace(/\r\n?/g, "\n").length;
    editor.focus({ preventScroll: true }); editor.setSelectionRange(offset(range.start), offset(range.end));
    mark.scrollIntoView({ block: "center", behavior: "smooth" });
  } else {
    const entry = document.getElementById(`annotation-${item.id}`);
    entry?.scrollIntoView({ block: "center", behavior: "smooth" }); entry?.focus({ preventScroll: true });
  }
}

export function AnnotationList({ field, stepId, targetId = field, value, state, selected, onSelect }: {
  field: string; stepId?: string; targetId?: string; value: string; state: AuthoringAnalysisState; selected: string | null; onSelect: (id: string) => void;
}) {
  const target = state.analysis?.targets.find(item => item.target_id === targetId);
  const items = state.annotations.filter(item => item.section === (stepId ? "steps" : field) && item.field_key === field && (item.step_id || undefined) === stepId);
  const issues = stepId ? [] : state.analysis?.platform_issues.filter(issue => "field_keys" in issue && issue.field_keys.includes(field)) || [];
  const failure = state.failures[targetId] || target?.status === "failed";
  const allComparisons = target?.envelope.dependencies?.comparisons.filter(item => !["present", "not_applicable"].includes(item.status) && (!stepId || !item.model_information || item.model_information.field_key === field)) || [];
  const comparisons=allComparisons.filter(item=>item.status==='missing'||item.status==='ambiguous');
  const unavailable=allComparisons.filter(item=>item.status==='unknown');
  const groups=[...items.reduce((groups,item)=>{
    const range=annotationRange(value,item);
    const key=JSON.stringify([item.quote,range?.start,range?.end]);
    groups.set(key,[...(groups.get(key)||[]),item]);return groups;
  },new Map<string,AuthoringAnnotation[]>()).values()];
  const unchecked = !!target && !!(target.envelope.projection.unavailable_checks?.length || target.envelope.projection.unprojected_checks?.length);
  if (!target && !issues.length) return null;
  return <div id={stepId ? `annotations-${targetId}-${field}` : `annotations-${field}`} aria-label={`${field}批注列表`} className="min-w-0 space-y-3 border-t pt-3 text-sm">
    {state.stale && <p className="text-muted-foreground">待重新分析 · 以下是旧批注。</p>}
    {failure && <div className="flex flex-wrap items-center gap-2"><AnalysisFailureMessage reasonCode={target?.reason_code} />
      <Button variant="outline" size="sm" disabled={state.running || !state.current} onClick={() => void state.retry(targetId)}>重试本栏</Button></div>}
    {target?.status === "completed" && !state.stale && !failure && !items.length && !issues.length && !comparisons.length && !unavailable.length && !unchecked && <p className="text-muted-foreground">
      {target.model_analyzed && value.trim() ? "AI 没发现明显问题，请你再核对一遍" : stepId ? "本栏没有填写文字，没有原文可分析。" : "本栏没有填写文字，未调用 AI。"}</p>}
    {issues.map((issue, index) => <p key={index} className="break-words"><Badge variant="destructive">必须修改</Badge> {"message_template" in issue ? issue.message_template : "请调整本栏后重新核对。"}</p>)}
    {unchecked && <p className="text-muted-foreground">平台还有项目暂时无法核对，请你再确认；这不代表平台做不到。</p>}
    {comparisons.map((item, index) => {
      const id = `${state.analysis!.analysis_id}-${targetId}-${field}-information-${index}`;
      const ignored = state.ignored.has(id);
      return <div key={id} className={`min-w-0 space-y-2 rounded-md border p-3 [overflow-wrap:anywhere] ${ignored ? "opacity-60" : ""}`}>
        <Badge variant="secondary">建议</Badge><p>信息核对 · {item.label}</p><p className="text-muted-foreground">{item.message}</p>
        <p className="text-xs text-muted-foreground">这里只核对资料结构，未检查每条记录的值是否齐全。</p>
        <Button variant="ghost" size="sm" disabled={state.stale} onClick={() => state.ignore(id)}>{ignored ? "恢复建议" : "忽略建议"}</Button>
      </div>;
    })}
    {groups.map((group,index)=><div key={index} className="space-y-2" data-testid="annotation-group">
      {group[0].quote && <blockquote className="whitespace-pre-wrap border-l-2 pl-2 text-xs text-muted-foreground">{group[0].quote}</blockquote>}
      {group.map(item => {
      const hard = item.kind === "must_fix" && item.source === "platform" && !!item.rule_evidence;
      const ignored = !hard && state.ignored.has(item.id);
      const range = annotationRange(value, item);
      return <div id={`annotation-${item.id}`} key={item.id} tabIndex={-1}
        className={`min-w-0 space-y-2 rounded-md border p-3 [overflow-wrap:anywhere] ${selected === item.id ? "border-primary" : ""} ${ignored ? "opacity-60" : ""}`}>
        <div className="flex flex-wrap items-center gap-2"><Badge variant={hard ? "destructive" : "secondary"}>{hard ? "必须修改" : "建议"}</Badge>
          {ignored && <span className="text-xs text-muted-foreground">已忽略</span>}</div>
        <p>{item.problem}</p><p className="text-muted-foreground">{item.advice}</p>
        {(!range || state.stale) && <p className="text-xs text-muted-foreground">{state.stale ? "原文已变化，请重新分析后定位。" : item.anchor.status === "ambiguous" ? "这段文字出现多次，请在本栏核对；未标记某一次。" : "未能准确定位，请在本栏核对。"}</p>}
        <div className="flex flex-wrap gap-2"><Button variant="ghost" size="sm" onClick={() => { onSelect(item.id); focusAnnotation(item, value, state.stale); }}>定位原文</Button>
          {!hard && <Button variant="ghost" size="sm" disabled={state.stale} onClick={() => state.ignore(item.id)}>{ignored ? "恢复建议" : "忽略建议"}</Button>}</div>
        {item.related_locations.filter(location => location.step_id ? location.section === "steps" && ["description", "handoff_text"].includes(location.field_key) : location.field_key === location.section).map((location, index) => <Button key={index} variant="link" size="sm" className="h-auto max-w-full whitespace-normal text-left" onClick={() => {
          const element = document.getElementById(location.step_id ? `step-${location.step_id}-${location.field_key}` : `form-${location.field_key}`); element?.scrollIntoView({ block: "center", behavior: "smooth" }); element?.focus();
        }}>另见原文：{location.quote}</Button>)}
      </div>;
    })}</div>)}
    {!!unavailable.length && <p className="text-xs text-muted-foreground">以下内容暂时无法自动核对：{[...new Set(unavailable.map(item=>item.label))].join('、')}。</p>}
  </div>;
}
