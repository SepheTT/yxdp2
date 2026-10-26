"use client";

import { useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { AnnotatedField } from "./AnnotatedField";
import { AnnotationList } from "./AnnotationList";
import type { AuthoringAnalysisState } from "./use-authoring-analysis";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { AuthoringFormCommonInput } from "@/lib/api";
import { defaultExampleGroup, exampleGroups, exampleNotice, examples, sections, type FieldKey } from "./form-content";

export function SectionFields({ form, onChange, basis, checks, disabled, stepsSlot, analysis, output }: {
  form: AuthoringFormCommonInput & { mode?: string; processing?: string }; onChange: (key: FieldKey, value: string) => void;
  basis: React.ReactNode; checks: React.ReactNode; output?: React.ReactNode; disabled: boolean; stepsSlot?: React.ReactNode; analysis?: AuthoringAnalysisState;
}) {
  const [example, setExample] = useState<FieldKey | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [copyNotice, setCopyNotice] = useState<{ field: FieldKey; text: string } | null>(null);
  const copiedField = useRef<FieldKey | null>(null);
  function copyExample(field: FieldKey, text: string) {
    if (disabled) return;
    const original = form[field];
    const append = original.length > 0;
    onChange(field, append ? `${original}\n\n${text}` : text);
    setCopyNotice({ field, text: append ? "已追加到末尾，请按本院情况修改" : "已填入这一栏，请按本院情况修改" });
    copiedField.current = field;
    setExample(null);
  }
  return <>
    {sections.map((section, index) => section.key === "steps" && stepsSlot ? <div key={section.key} className="min-w-0 space-y-4">
      <div className="flex items-center justify-between"><h2 className="text-base font-semibold"><span className="mr-2 text-xs text-muted-foreground">{String(index + 1).padStart(2, "0")}</span>{section.title}</h2><Button size="sm" variant="ghost" onClick={() => setExample("steps")} aria-label="流程步骤看例子">看例子 · 各步做什么与交接</Button></div>
      {stepsSlot}
    </div> : <Card key={section.key} className="min-w-0">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base"><label htmlFor={`form-${section.key}`}>
            <span className="mr-2 text-xs text-muted-foreground">{String(index + 1).padStart(2, "0")}</span>
            {section.title}{section.required && <span className="ml-2 text-xs font-normal text-primary">必填</span>}
          </label></CardTitle>
          <Button size="sm" variant="ghost" onClick={() => setExample(section.key)} aria-label={`${section.title}看例子`}>看例子</Button>
        </div>
        <p className="text-sm leading-6 text-muted-foreground">{form.processing === "document" && section.key === "output"
          ? "这里写的栏目就是汇总表栏目，请明确写成“栏目：条目、内容、出处”。取不到栏目时会提示补充。"
          : form.processing === "document" && section.key === "basis"
            ? "下方选定的所有文档都是被整理对象，运行时无需上传；将自动切段、逐段整理，再汇总导出。"
            : section.hint}</p>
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
        {section.key === "output" && output}
        {copyNotice?.field === section.key && <p role="status" className="text-sm text-muted-foreground">{copyNotice.text}</p>}
        {analysis && <div className="min-w-0 xl:col-span-2"><AnnotationList field={section.key} value={form[section.key]} state={analysis} selected={selected} onSelect={setSelected} /></div>}
      </CardContent>
    </Card>)}
    <Dialog open={example !== null} onOpenChange={open => { if (!open) setExample(null); }}>
      <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-3xl" onCloseAutoFocus={event => {
        if (copiedField.current) {
          event.preventDefault();
          const field = document.getElementById(`form-${copiedField.current}`) as HTMLTextAreaElement | null;
          field?.focus(); field?.setSelectionRange(field.value.length, field.value.length);
          copiedField.current = null;
        }
      }}>
        <DialogHeader><DialogTitle>看例子 · {sections.find(s => s.key === example)?.title}</DialogTitle>
          <DialogDescription>{exampleNotice}</DialogDescription></DialogHeader>
        {example && <Tabs defaultValue={defaultExampleGroup(form)} className="min-w-0">
          <TabsList aria-label="例子处理类型" className="grid h-auto w-full grid-cols-5">{exampleGroups.map(group =>
            <TabsTrigger className="whitespace-normal px-2" key={group.key} value={group.key}>{group.title}</TabsTrigger>)}</TabsList>
          {exampleGroups.map(group => {
            const items = examples.filter(item => item.group === group.key);
            return <TabsContent key={group.key} value={group.key}>
              <Tabs defaultValue={items[0].title} className="min-w-0">
                <TabsList aria-label={`${group.title}场景例子`} className="flex h-auto w-full flex-wrap">{items.map(item =>
                  <TabsTrigger className="min-w-0 flex-1 basis-48 whitespace-normal px-2" key={item.title} value={item.title}>{item.title}</TabsTrigger>)}</TabsList>
                {items.map(item => <TabsContent key={item.title} value={item.title}>
                  {group.key === "workflow" && <p className="mb-2 text-sm text-muted-foreground">流程写法参考：用途、开始输入、各步做什么与交接、最终结果、注意事项；各步需选择可用的已发布能力。</p>}
                  {example === "steps" && stepsSlot && <p className="mb-2 text-sm text-muted-foreground">这里的例子仅供参考：流程的步骤请在下方步骤卡片中选择能力、连接交接结果。</p>}
                  <p className="whitespace-pre-wrap break-words rounded-md bg-secondary p-4 text-sm leading-7">{item.fields[example]}</p>
                  {!disabled && !(example === "steps" && stepsSlot) && <Button type="button" className="mt-3" onClick={() => copyExample(example, item.fields[example])}>复制到这一栏</Button>}
                </TabsContent>)}
              </Tabs>
            </TabsContent>;
          })}
        </Tabs>}
      </DialogContent>
    </Dialog>
  </>;
}
