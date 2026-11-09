"use client";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

export type AbilityStep = 1 | 2 | 3 | 4;
export type StepState = "done" | "current" | "todo" | "stale";
const LABELS: Record<AbilityStep, string> = { 1: "① 说需求", 2: "② 助手把关", 3: "③ 确认结果样子", 4: "④ 试跑与发布" };

/** The steps as a path the author walks; each can be opened again, and an older one says so. */
export function StepNav({ step, states, notes, onOpen, hasRules = false, questions = false }: {
  questions?: boolean;
  hasRules?: boolean;
  step: AbilityStep; states: Record<AbilityStep, StepState>; notes: Partial<Record<AbilityStep, string>>; onOpen: (step: AbilityStep) => void;
}) {
  return <nav aria-label="创建步骤" className="flex flex-wrap items-center gap-2 text-sm">
    {([1, 2, 3, 4] as AbilityStep[]).map((item, index) => {
      const state = item === step ? "current" : states[item];
      const style = state === "current" ? "bg-primary text-primary-foreground font-medium" : state === "done" ? "bg-success-bg text-success-fg"
        : state === "stale" ? "border border-warning-border bg-warning-bg text-warning-fg" : "border border-faint text-muted-foreground";
      return <span key={item} className="flex items-center gap-2">{index ? <span aria-hidden="true" className="text-muted-foreground">→</span> : null}
        <button type="button" aria-current={item === step ? "step" : undefined} className={`rounded-full px-3 py-1 ${style}`} onClick={() => onOpen(item)}>
          {questions && item === 2 ? '② 核对与补充' : questions && item === 4 ? '④ 完整创建草稿' : item===3 && hasRules ? '③ 确认规则和结果样子' : LABELS[item]}{state === "done" ? " ✓" : ""}{notes[item] ? ` · ${notes[item]}` : ""}</button></span>;
    })}
  </nav>;
}

/** Step ① for a saved draft: its name, what kind of job and material; the words themselves are edited in step ②. */
export function DescribeSettings({ name, processing, basis, materials, mode, onNext }: { name: React.ReactNode; processing: React.ReactNode; basis: React.ReactNode; materials: React.ReactNode; mode: React.ReactNode; onNext: () => void }) {
  return <div className="space-y-4">
    {mode}
    {name}
    {processing}
    <Card><CardHeader><CardTitle className="text-base">依据资料</CardTitle>
      <p className="text-sm text-muted-foreground">可选。现在不选，下一步助手也会提醒你缺哪份。</p></CardHeader>
      <CardContent>{basis}</CardContent></Card>
    {materials}
    <p className="text-sm text-muted-foreground">描述原文在下一步“助手把关”里直接改。</p>
    <div className="flex justify-end"><Button onClick={onNext}>下一步：助手把关</Button></div>
  </div>;
}

export function StepFooter({ back, children }: { back?: { label: string; onClick: () => void }; children?: React.ReactNode }) {
  return <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-4 shadow-sm">
    {back ? <Button variant="ghost" onClick={back.onClick}>← {back.label}</Button> : <span />}
    <div className="flex flex-wrap items-center gap-3">{children}</div>
  </div>;
}
