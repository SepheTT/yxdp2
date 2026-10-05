import React, { useState } from "react";
import { createRoot } from "react-dom/client";
import { SkillBriefEditor } from "@/components/skill-studio/authoring/SkillBriefEditor";
import { SkillBriefReview } from "@/components/skill-studio/authoring/SkillBriefReview";
import { draftBriefExamples } from "@/components/skill-studio/authoring/skill-brief-examples";
import { Button } from "@/components/ui/button";
import type { SkillBriefChoices, SkillBriefOptions, SkillBrief } from "@/lib/api";

const options: SkillBriefOptions = { catalog_revision: "component-qa", workflow_available: true, operations: [],
  templates: [{ variant: "medication_review", label: "用药检查", selectable: true, catalog_status: "trial" }],
  objects: ["single", "batch", "table", "question", "document"].map(id => ({ id: id as SkillBriefChoices["object"], title: id, description: "", available: id !== "batch", note: "批量检查需要已发布的单份能力和合格流程；新需求不会自动创建或发布它们。" })),
};
function Preview() {
  const [value, setValue] = useState("审核我提供的收费表和结算表。按我说明的业务键关联；重复键不自动合并，空值不当零。\n逐项核对数量、单价、金额，列两边行号、原值、差值和算式。\n匹配不上的记录单列，供信息科复核，不回写任何系统。");
  const [choices, setChoices] = useState<SkillBriefChoices>({ object: "table", source: "runtime", result: "file", multiple_steps: false });
  const [review, setReview] = useState(false);
  const brief: SkillBrief = { schema_version: "skill_brief_v1", revision: 1, original_text: value, raw_text: value, raw_text_hash: "mock", content_hash: "mock", choices,
    points: value.split("\n").filter(Boolean).map((text, i) => ({ id: `p${i+1}`, text, source_spans: [] })), notices: ["这是组件级截图样例，没有创建会话或调用模型。", "缺少专业内容只列提醒，不替你补专业判断。"],
    platform_gaps: [], route: { object_type: "skill", catalog_revision: "component-qa", exact_entry_refs: [], binding_refs: [] }, confirmation: null };
  return <main className="mx-auto max-w-6xl space-y-5 p-4 sm:p-6">
    <header className="space-y-1"><p className="text-xs text-muted-foreground">创作中心 · 组件级预览</p><h1 className="text-2xl font-semibold tracking-tight">把你的需求变成可复用的能力</h1><p className="text-sm text-muted-foreground">先写清要求，再核对；草稿由你决定是否应用。</p></header>
    <ol className="grid grid-cols-3 gap-2 rounded-lg border border-border bg-card p-3 sm:p-4" aria-label="创建进度">{["写需求", "核对要求", "查看草稿"].map((label, i) => <li className="flex items-center gap-2 text-xs sm:text-sm" key={label}><span className={`flex h-6 w-6 items-center justify-center rounded-full ${i === (review ? 1 : 0) ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground"}`}>{i+1}</span>{label}</li>)}</ol>
    {review ? <SkillBriefReview brief={brief} busy={false} onSave={async text => { setValue(text); }} onConfirm={() => undefined} onChangePath={() => setReview(false)} /> : <SkillBriefEditor value={value} onChange={setValue} choices={choices} onChoicesChange={next => { if (next.object) setChoices({ ...next, object: next.object }); }} options={options} examples={draftBriefExamples} examplesNotice="写法草案 · 未经专业审核"><footer className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4"><p className="text-xs text-muted-foreground">下一步只列出原文供你核对，不会调用生成模型。</p><Button onClick={() => setReview(true)}>整理需求，先核对</Button></footer></SkillBriefEditor>}
  </main>;
}
createRoot(document.getElementById("root")!).render(<Preview />);
