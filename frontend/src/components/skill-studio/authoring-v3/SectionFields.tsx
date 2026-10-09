"use client";

import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { AuthoringFormCommonInput } from "@/lib/api";
import { examples, sections, type FieldKey } from "./form-content";

export function SectionFields({ form, onChange, basis, checks, disabled, stepsSlot }: {
  form: AuthoringFormCommonInput & { processing?: string }; onChange: (key: FieldKey, value: string) => void;
  basis: React.ReactNode; checks: React.ReactNode; disabled: boolean; stepsSlot?: React.ReactNode;
}) {
  const [example, setExample] = useState<FieldKey | null>(null);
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
        <Textarea id={`form-${section.key}`} aria-label={section.title} aria-required={section.required}
          readOnly={disabled} value={form[section.key]} onChange={event => { if (!disabled) onChange(section.key, event.target.value); }}
          className="min-h-28 min-w-0 resize-y" />
        {section.key === "checks" && checks}
        {section.key === "basis" && basis}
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
