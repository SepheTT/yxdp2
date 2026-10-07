"use client";

import { useEffect, useRef, useState } from "react";
import { BookOpen, ChevronDown, FileText, ListChecks, MessageSquare, Stethoscope } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";
import type { SkillBriefChoices, SkillBriefOptions } from "@/lib/api";
import type { BriefExamples } from "./skill-brief-examples";

export type SkillBriefDraftChoices = Omit<SkillBriefChoices, "object"> & { object: SkillBriefChoices["object"] | null };
export const initialBriefChoices: SkillBriefDraftChoices = { object: null, source: "runtime", result: "text", multiple_steps: false };
const objects = [
  { id: "single", title: "一次住院", description: "逐项检查一份病历", icon: Stethoscope },
  { id: "batch", title: "一批住院", description: "逐份检查，再汇总", icon: ListChecks },
  { id: "table", title: "独立表格", description: "逐行或按分组核对表格", icon: ListChecks },
  { id: "question", title: "资料问答", description: "在指定资料里找答案", icon: MessageSquare },
  { id: "document", title: "整理文档", description: "整理成你需要的内容", icon: FileText },
] as const;
const selectClass = "h-10 w-full rounded-sm border border-input bg-surface-raised px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function SkillBriefEditor({ value, onChange, choices, onChoicesChange, options, examples, examplesNotice, disabled, children }: {
  value: string; onChange: (text: string) => void;
  choices: SkillBriefDraftChoices; onChoicesChange: (value: SkillBriefDraftChoices) => void;
  options: SkillBriefOptions | null; examples: BriefExamples; examplesNotice?: string;
  disabled?: boolean; children?: React.ReactNode;
}) {
  const editor = useRef<HTMLTextAreaElement>(null);
  const [exampleId, setExampleId] = useState(examples.examples[0]?.id ?? "");
  useEffect(() => {
    const matching = examples.examples.find(e => e.topic === choices.object);
    if (matching) setExampleId(matching.id);
  }, [choices.object, examples]);
  const example = examples.examples.find(e => e.id === exampleId) ?? examples.examples[0];
  const selected = options?.objects.find(o => o.id === choices.object);
  const childOptions = choices.object === "table" ? options?.table_children : options?.batch_children;
  const selectedChild = options?.batch_children?.find(c => c.skill_id === choices.batch_child?.skill_id && c.skill_version_id === choices.batch_child?.skill_version_id);
  const batch = choices.object === "batch";
  const clinical = choices.object === "single" || choices.object === "batch";
  function chooseObject(object: SkillBriefChoices["object"]) {
    const clinical = object === "single" || object === "batch";
    onChoicesChange({ ...choices, object, source: clinical ? "records" : choices.source === "records" ? "runtime" : choices.source,
      result: object === "table" ? "json" : clinical ? "report" : choices.result === "report" ? "text" : choices.result,
      multiple_steps: object === "batch" ? true : clinical ? false : choices.multiple_steps, template_variant: null, batch_child: null });
  }
  function insertExample() {
    // Append, never replace existing writing or silently change platform choices.
    onChange(value + (value ? "\n\n" : "") + example.detailed);
    requestAnimationFrame(() => { editor.current?.focus(); editor.current?.setSelectionRange(editor.current.value.length, editor.current.value.length); });
  }
  return (
    <div className="space-y-5" data-testid="skill-brief-editor">
      <section className="space-y-4 rounded-lg border border-border bg-card p-4 sm:p-5">
        <fieldset disabled={disabled}>
          <legend className="mb-3 text-sm font-medium">处理什么</legend>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
            {objects.map(({ id, title, description, icon: Icon }) => (
              <button key={id} type="button" aria-pressed={choices.object === id} onClick={() => chooseObject(id)}
                className={cn("min-w-0 rounded-md border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", choices.object === id ? "border-primary bg-accent" : "border-border bg-surface-raised hover:bg-accent")}>
                <Icon aria-hidden="true" className={cn("mb-2 h-4 w-4", choices.object === id ? "text-primary" : "text-muted-foreground")} />
                <span className="block text-sm font-medium">{title}</span>
                <span className="mt-1 block text-xs leading-relaxed text-muted-foreground">{description}</span>
              </button>
            ))}
          </div>
        </fieldset>
        {selected && !selected.available ? <p role="status" className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-sm text-warning-fg">{selected.note}{choices.object === "batch" ? <a href="/patient-records" className="ml-2 underline">去病历中心</a> : null}</p> : null}
        {!options ? <p className="text-xs text-muted-foreground">正在核对当前账号可用的处理路径；核对完成后才能继续。</p> : null}
        {choices.object === "single" ? <div className="space-y-2"><Label htmlFor="brief-template">按你写明的要求选择检查方式</Label>
          <select id="brief-template" className={selectClass} disabled={disabled} value={choices.template_variant ?? ""} onChange={e => onChoicesChange({ ...choices, template_variant: e.target.value as SkillBriefChoices["template_variant"] })}>
            <option value="">请选择</option>{options?.templates.filter(t => t.selectable).map(t => <option key={t.variant} value={t.variant ?? ""}>{t.label}{t.catalog_status === "trial" ? "（试用）" : ""}</option>)}
          </select></div> : null}
        {choices.object === "batch" || choices.object === "table" ? <div className="space-y-2"><Label htmlFor="brief-child">{choices.object === 'table' ? '单对象审核者' : '选择你已核对并发布的单对象检查'}</Label>
          <select id="brief-child" className={selectClass} disabled={disabled} value={choices.batch_child?.skill_version_id ?? ""} onChange={e => {
            const child = childOptions?.find(c => c.skill_version_id === e.target.value);
            onChoicesChange({ ...choices, batch_child: child ? { skill_id: child.skill_id, skill_version_id: child.skill_version_id } : null });
          }}><option value="">{choices.object === 'table' ? '一起创建单对象审核（推荐）' : '请选择精确版本'}</option>{childOptions?.map(c => <option key={c.skill_version_id} value={c.skill_version_id}>{c.display_name} · {c.skill_version_id}</option>)}</select>
          {selectedChild?.wrapper ? <p className="text-sm">已有精确匹配的已发布流程，优先<a className="underline" href={`/skills/${encodeURIComponent(selectedChild.wrapper.skill_id)}/run?skill_version_id=${encodeURIComponent(selectedChild.wrapper.skill_version_id)}`}>复用此流程</a>；需要另建时再继续核对需求。</p> : null}
          <p className="text-xs text-muted-foreground">{choices.object === 'table' && !choices.batch_child ? '先生成单对象审核草稿；试跑、核对并发布后，自动生成关联的批量草稿，无需再次描述需求。批量也需核对、试跑并发布。' : selected?.note}{batch ? <> 已有匹配流程可在<a href="/patient-records" className="underline">病历中心</a>选择复用；</> : null}继续创建会生成逐项调用同一检查的流程草稿。</p>
        </div> : null}
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-2"><Label htmlFor="brief-source">资料从哪里来</Label><select id="brief-source" className={selectClass} disabled={disabled || clinical} value={choices.source} onChange={e => onChoicesChange({ ...choices, source: e.target.value as SkillBriefChoices["source"] })}>
            {clinical ? <option value="records">病历中心</option> : <><option value="runtime">运行时上传或提供资料</option><option value="bound">绑定已有资料</option><option value="undecided">还没决定</option>{options?.operations.length ? <option value="operation">信息中心已配置的取数操作</option> : null}</>}
          </select><p className="text-xs text-muted-foreground">{clinical ? "运行时选择住院；患者补充资料不能当作普通知识绑定。" : choices.source === "bound" ? choices.object === "document" ? "从下方选择要整理的正式资料；运行时无需上传，可填写补充说明。" : "下方选择正式知识库判断依据；待审核表格在运行时上传。" : "这一步不需要上传真实业务数据。"}</p></div>
          <div className="space-y-2"><Label htmlFor="brief-result">希望拿到什么</Label><select id="brief-result" className={selectClass} disabled={disabled || clinical || choices.object === "table"} value={choices.result} onChange={e => onChoicesChange({ ...choices, result: e.target.value as SkillBriefChoices["result"] })}>
            {choices.object === "table" ? <option value="json">逐对象结构化结论与 Excel 导出</option> : clinical ? <option value="report">{choices.object === "batch" ? "逐份检查报告与汇总" : "检查报告"}</option> : <><option value="text">页面文字</option><option value="json">分项列出的结构化结果</option><option value="file">可下载文件</option></>}
          </select><p className="text-xs text-muted-foreground">{clinical ? "栏目要求可以写在下方；报告结构由系统核对。" : choices.object === "document" && choices.source === "bound" && ["file", "json"].includes(choices.result) ? "把栏目写在需求里；提供逐行原文依据和 Excel 下载，依据不足标为需人工。" : "具体栏目或文件格式写在需求里，草稿会说明可交付范围。"}</p></div>
        </div>
        {choices.source === "operation" ? <div className="space-y-2"><Label htmlFor="brief-operation">用哪个取数操作</Label><select id="brief-operation" className={selectClass} disabled={disabled} value={choices.operation ? JSON.stringify(choices.operation) : ""} onChange={e => onChoicesChange({ ...choices, operation: e.target.value ? JSON.parse(e.target.value) : null })}><option value="">请选择</option>{options?.operations.map(o => <option key={`${o.connection_id}:${o.operation_id}`} value={JSON.stringify({ connection_id: o.connection_id, operation_id: o.operation_id })}>{o.label}</option>)}</select><p className="text-xs text-muted-foreground">只展示平台当前可用的取数操作；需要什么业务参数，请写在需求里。</p></div> : null}
        {!clinical && options?.workflow_available ? <label className="flex items-start gap-2 text-sm"><input type="checkbox" data-testid="authoring-create-workflow-card" className="mt-1 accent-primary" checked={choices.multiple_steps} disabled={disabled} onChange={e => onChoicesChange({ ...choices, multiple_steps: e.target.checked })} /><span>需要把多个步骤串起来<span className="mt-1 block text-xs text-muted-foreground">例如：先查资料，再整理结果。请在需求里写清先后关系。</span></span></label> : null}
      </section>

      <section className="space-y-4 rounded-lg border border-border bg-card p-4 sm:p-5">
        {batch ? <div className="space-y-2"><Label htmlFor="brief-inherited">单份检查的专业要求（来自已发布版本，只读）</Label>
          {selectedChild ? <><p className="text-xs text-muted-foreground">{selectedChild.display_name} · 版本 {selectedChild.skill_version_id}</p><Textarea id="brief-inherited" readOnly value={selectedChild.professional_requirements} rows={8} className="leading-7" /></> : <p role="status" className="text-sm text-muted-foreground">选择单份检查后，这里会自动显示它的专业要求，无需复制粘贴。</p>}
        </div> : null}
        <div><Label htmlFor="brief-text" className="text-base font-semibold">{batch ? "汇总/展示方面的要求（可选）" : "写下你的需求"}</Label><p id="brief-writing-help" className="mt-1 text-sm text-muted-foreground">{batch ? "专业检查会沿用上面的单份版本。这里只写希望怎样汇总、展示结果；留空也能创建固定批量流程。" : "像给同事交代工作一样写，顺序、篇幅由你决定。"}</p></div>
        <div id="brief-quality-note" className="rounded-md border border-warning-border bg-warning-bg px-3 py-3 text-sm leading-relaxed text-warning-fg">
          {batch ? "已支持每份问题数、总问题数、执行状态和逐份报告链接。分类计数、优先复核名单等要求会单独说明是否支持，不影响创建固定流程。" : "写得越具体，生成的能力越贴合你的要求。写得太简单、太粗略，效果通常不好；平台不会替你补专业判断。"}
          <p className="mt-1 text-xs">{batch ? "要新增检查项或改变判断标准，请先修改单份检查、试跑、核对并发布，再选择新版本。" : "没写判断标准或依据，只能形成待人工核对的提示，不能给出已核实结论。"}</p>
        </div>
        <Textarea ref={editor} id="brief-text" aria-describedby="brief-writing-help brief-quality-note brief-length" value={value} disabled={disabled} onChange={e => onChange(e.target.value)} rows={batch ? 5 : 12} className={cn("resize-y leading-7", batch ? "min-h-[8rem]" : "min-h-[20rem]")} placeholder={batch ? "例如：显示每份问题数、各类问题出现份数、哪些需药师优先复核。下一步会逐项说明支持范围。" : "写清要处理什么、怎么检查或整理、按什么依据、哪些情况例外，以及结果给谁看。可以分段写，也可以直接粘贴自己已有的说明。"} />
        <p id="brief-length" className="text-xs text-muted-foreground">已写 {Array.from(value).length} 字。{Array.from(value).length > 32000 ? "超过单次接收范围，请自行拆分；已输入内容未截断。" : "内容是否清楚不按字数评分。"}</p>
        {!batch ? <details className="rounded-md border border-border bg-surface-raised">
          <summary className="cursor-pointer px-3 py-3 text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"><span className="inline-flex items-center gap-2"><BookOpen aria-hidden="true" className="h-4 w-4 text-primary" />仔细写是什么样子<ChevronDown aria-hidden="true" className="h-3.5 w-3.5" /></span></summary>
          <div className="space-y-3 border-t border-border p-3 sm:p-4">
            <p className="text-xs text-muted-foreground">仅示范描述的详细程度，请按自己的需要写；范例不是已核实的医学规则。</p>
            {examplesNotice ? <p className="text-xs text-muted-foreground" role="status">{examplesNotice}</p> : null}
            <Label htmlFor="brief-example">查看范例</Label><select id="brief-example" className={selectClass} value={example.id} onChange={e => setExampleId(e.target.value)}>{examples.examples.map(e => <option key={e.id} value={e.id}>{e.title}</option>)}</select>
            <div className="grid gap-3 md:grid-cols-[1fr_2fr]">
              <div className="rounded-md border border-border bg-card p-3"><p className="mb-2 text-xs font-medium text-muted-foreground">写得太粗略</p><p className="text-sm leading-relaxed">{example.rough}</p></div>
              <div className="rounded-md border border-border bg-card p-3"><p className="mb-2 text-xs font-medium text-primary">仔细写</p><p className="whitespace-pre-wrap break-words text-sm leading-7">{example.detailed}</p></div>
            </div>
            <div className="flex flex-wrap items-center gap-3"><Button type="button" variant="outline" size="sm" disabled={disabled} onClick={insertExample}>把详细范例插到文末</Button><span className="text-xs text-muted-foreground">保留你已经写的内容，插入后请自行改写。</span></div>
          </div>
        </details> : null}
        {children}
      </section>
    </div>
  );
}
