"use client";

import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { AnnotatedField } from "./AnnotatedField";
import { AnnotationList } from "./AnnotationList";
import type { AuthoringAnalysisState } from "./use-authoring-analysis";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { AuthoringFormCommonInput } from "@/lib/api";
import { examples, sections, type FieldKey } from "./form-content";

export function SectionFields({ form, onChange, basis, checks, disabled, stepsSlot, analysis }: {
  form: AuthoringFormCommonInput & { processing?: string }; onChange: (key: FieldKey, value: string) => void;
  basis: React.ReactNode; checks: React.ReactNode; disabled: boolean; stepsSlot?: React.ReactNode; analysis?: AuthoringAnalysisState;
}) {
  const [example, setExample] = useState<FieldKey | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  return <>
    {sections.map((section, index) => section.key === "steps" && stepsSlot ? <div key={section.key} className="min-w-0 space-y-4">{stepsSlot}</div> : <Card key={section.key} className="min-w-0">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base"><label htmlFor={`form-${section.key}`}>
            <span className="mr-2 text-xs text-muted-foreground">{String(index + 1).padStart(2, "0")}</span>
            {section.title}{section.required && <span className="ml-2 text-xs font-normal text-primary">必填</span>}
          </label></CardTitle>
          <Button size="sm" variant="ghost" onClick={() => setExample(section.key)} aria-label={`${section.title}看例子`}>看例子</Button>
        </div>
        <p className="text-sm leading-6 text-muted-foreground">{section.hint}</p>
      </CardHeader>
      <CardContent className={section.key === "checks" && form.processing === "table" ? "grid min-w-0 gap-4 xl:grid-cols-2" : "space-y-3"}>
        <AnnotatedField field={section.key} title={section.title} required={section.required} disabled={disabled} value={form[section.key]}
          onChange={value => onChange(section.key, value)} annotations={analysis?.annotations.filter(item => item.section === section.key && item.field_key === section.key && !analysis.ignored.has(item.id)) || []}
          stale={analysis?.stale || false} selected={selected} onSelect={ids => {
            const id = ids[(ids.indexOf(selected || "") + 1) % ids.length];
            setSelected(id);
            const entry = document.getElementById(`annotation-${id}`); entry?.scrollIntoView({ block: "center", behavior: "smooth" }); entry?.focus({ preventScroll: true });
          }} />
        {section.key === "checks" && checks}
        {section.key === "basis" && basis}
        {analysis && <div className="min-w-0 xl:col-span-2"><AnnotationList field={section.key} value={form[section.key]} state={analysis} selected={selected} onSelect={setSelected} /></div>}
      </CardContent>
    </Card>)}
    <Dialog open={example !== null} onOpenChange={open => { if (!open) setExample(null); }}>
      <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-xl">
        <DialogHeader><DialogTitle>看例子 · {sections.find(s => s.key === example)?.title}</DialogTitle>
          <DialogDescription>仅供参考写法，请按自己的工作填写；切换例子不会改动原文。</DialogDescription></DialogHeader>
        <Tabs defaultValue="0" className="min-w-0">
          <TabsList className="grid h-auto w-full grid-cols-3">{examples.map((item, index) =>
            <TabsTrigger className="whitespace-normal px-1" key={item.title} value={String(index)}>{item.title}</TabsTrigger>)}</TabsList>
          {examples.map((item, index) => <TabsContent key={item.title} value={String(index)}>
            <p className="whitespace-pre-wrap break-words rounded-md bg-secondary p-4 text-sm leading-7">{example && item.fields[example]}</p>
          </TabsContent>)}
        </Tabs>
      </DialogContent>
    </Dialog>
  </>;
}
