"use client";

import { useEffect, useRef, useState, type ComponentProps } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { confirmAuthoringShape, proposeAuthoringShape, type AuthorShapeValue, type AuthoringAssist, type AuthoringFormDraft, type ShapeProposal, type DecisionRules } from "@/lib/api";
import { resultScoreNodes } from "@/components/decision-rules/presentation";
import { formError } from "./use-authoring-form";

type Field = AuthorShapeValue["fields"][number] & { allow_empty?: boolean };
type Section = AuthorShapeValue["sections"][number];
const MAX_CONCLUSIONS = 12;
const NOT_APPLICABLE = "不适用";
const PENDING = "待人工判断";
const RESERVED = [PENDING, "没查成"];
const TYPE_LABEL: Record<string, string> = { choice: "从固定选项里选", text: "文字", cited_text: "文字 · 每句带出处" };

function nextKey(shape: AuthorShapeValue) {
  const used = new Set([...shape.fields.map(f => f.key), ...shape.sections.map(s => s.key)]);
  let n = used.size + 1;
  while (used.has(`f${n}`)) n += 1;
  return `f${n}`;
}

const sameShape = (a?: AuthorShapeValue | null, b?: AuthorShapeValue | null) =>
  JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** Step ③: the result's look, drafted from the description; the author edits and confirms it. */
function DescriptionShapeConfirm({ formDraftId, revision, dirty, disabled, saved, confirmed, document, batchCapable, reportRequirement, onReportRequirement, proposal, onProposal, onSave, onConfirmed }: {
  formDraftId: string | null; revision: number; dirty: boolean; disabled: boolean;
  batchCapable?: boolean; reportRequirement?: string; onReportRequirement?: (value: string) => void;
  saved: AuthorShapeValue | undefined; confirmed: boolean; document: boolean;
  /** The last layout kept beside the draft; the card opens on it instead of asking again. */
  proposal?: ShapeProposal | null; onProposal?: (assist: AuthoringAssist) => void;
  onSave: () => Promise<AuthoringFormDraft | undefined>; onConfirmed: (draft: AuthoringFormDraft) => Promise<void> | void;
}) {
  const [shape, setShape] = useState<AuthorShapeValue | null>(saved || proposal?.shape || null);
  const [hints, setHints] = useState<string[]>(saved ? [] : proposal?.notes || []);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [request, setRequest] = useState("");
  const [preview, setPreview] = useState<"one" | "many">("one");
  const [newOption, setNewOption] = useState("");
  const asked = useRef<string | null>(null);
  useEffect(() => { if (saved && !shape) setShape(saved); }, [saved]); // eslint-disable-line react-hooks/exhaustive-deps

  async function propose(change?: string) {
    if (!formDraftId || busy) return;
    setBusy(change ? "change" : "propose"); setError(null);
    try {
      // A change starts from the shape on screen, including the author's own edits.
      const value = await proposeAuthoringShape(formDraftId, revision, change ? { request: change, shape } : undefined);
      if (value.status !== "done" || !value.shape) { setError("这次没排出来，可以重试，也可以自己加项。"); return; }
      setShape(value.shape);
      if (batchCapable && !reportRequirement && value.batch_report_requirement) onReportRequirement?.(value.batch_report_requirement);
      setHints(value.notes || []);
      if (value.assist) onProposal?.(value.assist);
      if (change) setRequest("");
    } catch (err) { setError(formError(err)); }
    finally { setBusy(null); }
  }
  // The first draft is laid out by itself once the description is saved and nothing is confirmed yet.
  useEffect(() => {
    if (!formDraftId || dirty || saved || shape || asked.current === formDraftId) return;
    asked.current = formDraftId;
    void propose();
  }); // eslint-disable-line react-hooks/exhaustive-deps

  async function confirm() {
    if (!shape || busy) return;
    setBusy("confirm"); setError(null);
    try {
      const draft = dirty ? await onSave() : undefined;
      const current = draft?.form_draft_id || formDraftId;
      if (!current) return;
      const next = await confirmAuthoringShape(current, draft?.revision ?? revision, shape);
      // The server stores the shape with its defaults filled in; adopt that copy so it compares equal once confirmed.
      const stored = "author_shape" in next.form ? next.form.author_shape : undefined;
      if (stored) setShape(stored);
      await onConfirmed(next);
    } catch (err) { setError(formError(err)); }
    finally { setBusy(null); }
  }

  const edit = (next: AuthorShapeValue) => setShape(next);
  const isConfirmed = confirmed && sameShape(shape, saved);
  const conclusion = shape?.conclusion || null;
  const previewRows = shape?.show === "all" && conclusion ? [conclusion.options[0], PENDING] : [PENDING];
  const exampleText = (label: string, value: string, choice: boolean) => {
    if (choice) return "按本栏选项填写";
    if (value !== PENDING) return "按作者要求填写";
    if (/建议|处理/.test(label)) return "补齐本项所需资料后再核对";
    if (/问题|理由|原因|说明/.test(label)) return "缺少本项所需资料，待人工核对";
    return "按作者要求填写";
  };
  return <Card className="min-w-0" data-testid="shape-confirm"><CardHeader>
    <CardTitle className="text-base">确认结果样子</CardTitle>
    <p className="text-sm text-muted-foreground">以后每跑完一份，结果就长这样。这是按 ② 改好的描述排的，你只需看一眼、改掉不对的地方；确认后才能生成和试跑。</p>
  </CardHeader><CardContent className="min-w-0 space-y-5 text-sm">
    {saved && !confirmed ? <p role="status" className="rounded-md border border-warning-border bg-warning-bg p-3 text-warning-fg">描述里的输出要求改过了，结果样子要再看一眼、再确认一次。</p> : null}
    {busy === "propose" ? <p role="status">正在按描述排结果样子…</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    {!shape && !busy ? <Button variant="outline" disabled={disabled || !formDraftId || dirty} onClick={() => void propose()}>按描述排结果样子</Button> : null}
    {shape ? <div className="grid min-w-0 gap-5 lg:grid-cols-2">
      <div className="min-w-0 space-y-5">
        {!document ? <div className="flex flex-wrap gap-2" role="group" aria-label="结果是什么形式">
          {/* Only a real switch converts; pressing the current form again changes nothing. */}
          <Button size="sm" variant={shape.kind === "row" ? "default" : "outline"} disabled={disabled} aria-pressed={shape.kind === "row"}
            onClick={() => shape.kind !== "row" && edit({ ...shape, kind: "row", show: "problems_only", fields: shape.sections.map(s => ({ key: s.key, label: s.title, type: s.cited ? "cited_text" : "text", options: [], multi: false })), sections: [] })}>一份对象一行（表格）</Button>
          <Button size="sm" variant={shape.kind === "sections" ? "default" : "outline"} disabled={disabled} aria-pressed={shape.kind === "sections"}
            onClick={() => shape.kind !== "sections" && edit({ ...shape, kind: "sections", show: "all", sections: shape.fields.filter(f => f.type !== "choice").map(f => ({ key: f.key, title: f.label, cited: f.type === "cited_text" })), fields: [] })}>分几节成文</Button>
        </div> : <p className="text-xs text-muted-foreground">按文档逐段整理：一段一行，下面的项就是表格的列。</p>}
        <section className="space-y-2"><h3 className="font-medium">结论</h3>
          {conclusion ? <>
            <Input aria-label="结论叫什么" value={conclusion.label} disabled={disabled} onChange={e => edit({ ...shape, conclusion: { ...conclusion, label: e.target.value } })} />
            <div className="flex flex-wrap items-center gap-2">
              {conclusion.options.map(option => <Badge key={option} variant="outline" className="gap-1 text-sm">{option}
                <button type="button" aria-label={`去掉选项 ${option}`} disabled={disabled || conclusion.options.length <= 1}
                  onClick={() => edit({ ...shape, conclusion: { ...conclusion, options: conclusion.options.filter(o => o !== option) } })}>×</button></Badge>)}
              <Badge variant="secondary">{PENDING} · 平台固定加</Badge>
            </div>
            <div className="flex gap-2"><Input aria-label="加一种结论" placeholder="加一种结论" value={newOption} disabled={disabled} onChange={e => setNewOption(e.target.value)} />
              <Button size="sm" variant="outline" disabled={disabled || conclusion.options.length >= MAX_CONCLUSIONS || !newOption.trim() || conclusion.options.includes(newOption.trim()) || RESERVED.includes(newOption.trim())}
                onClick={() => { edit({ ...shape, conclusion: { ...conclusion, options: [...conclusion.options, newOption.trim()] } }); setNewOption(""); }}>加一种</Button></div>
            {!conclusion.options.includes(NOT_APPLICABLE) && <Button size="sm" variant="outline" disabled={disabled || conclusion.options.length >= MAX_CONCLUSIONS}
              onClick={() => edit({ ...shape, conclusion: { ...conclusion, options: [...conclusion.options, NOT_APPLICABLE] } })}>加入不适用</Button>}
            <p className="text-xs text-muted-foreground">“待人工判断”：拿不准、材料缺信息或出处核对不上时平台自动用，不用你写规则。</p>
            <Button size="sm" variant="ghost" disabled={disabled} onClick={() => edit({ ...shape, conclusion: null })}>这个结果不需要结论</Button>
          </> : <Button size="sm" variant="outline" disabled={disabled} onClick={() => edit({ ...shape, conclusion: { label: "结论", options: ["合理", "不合理"] } })}>加一个结论</Button>}
        </section>
        <section className="space-y-2"><h3 className="font-medium">{shape.kind === "row" ? "结论下面写什么" : "分哪几节"}</h3>
          {shape.kind === "row" ? shape.fields.map((field: Field, index) => <div key={field.key} className="space-y-2 rounded-md border border-faint p-2">
            <div className="flex flex-wrap items-center gap-2">
              <Input aria-label={`第${index + 1}项名称`} className="min-w-0 flex-1" value={field.label} disabled={disabled}
                onChange={e => edit({ ...shape, fields: shape.fields.map(f => f.key === field.key ? { ...f, label: e.target.value } : f) })} />
              <select aria-label={`第${index + 1}项类型`} className="h-9 rounded-md border border-border bg-background px-2" value={field.type} disabled={disabled}
                onChange={e => edit({ ...shape, fields: shape.fields.map(f => f.key === field.key ? { ...f, type: e.target.value, options: e.target.value === "choice" ? (f.options.length ? f.options : ["是", "否"]) : [], multi: e.target.value === "choice" && f.multi } : f) })}>
                {Object.entries(TYPE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <Button size="sm" variant="ghost" disabled={disabled} onClick={() => edit({ ...shape, fields: shape.fields.filter(f => f.key !== field.key) })}>去掉</Button>
            </div>
            {field.type === "choice" ? <div className="flex flex-wrap items-center gap-2">
              <Input aria-label={`第${index + 1}项选项`} className="min-w-0 flex-1" value={field.options.join("、")} disabled={disabled}
                onChange={e => edit({ ...shape, fields: shape.fields.map(f => f.key === field.key ? { ...f, options: e.target.value.split(/[、,，]/).map(v => v.trim()).filter(Boolean) } : f) })} />
              <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={field.multi} disabled={disabled}
                onChange={e => edit({ ...shape, fields: shape.fields.map(f => f.key === field.key ? { ...f, multi: e.target.checked } : f) })} />可多选</label>
            </div> : null}
          </div>) : shape.sections.map((section: Section, index) => <div key={section.key} className="flex flex-wrap items-center gap-2 rounded-md border border-faint p-2">
            <Input aria-label={`第${index + 1}节标题`} className="min-w-0 flex-1" value={section.title} disabled={disabled}
              onChange={e => edit({ ...shape, sections: shape.sections.map(s => s.key === section.key ? { ...s, title: e.target.value } : s) })} />
            <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={section.cited} disabled={disabled}
              onChange={e => edit({ ...shape, sections: shape.sections.map(s => s.key === section.key ? { ...s, cited: e.target.checked } : s) })} />每句带出处</label>
            <Button size="sm" variant="ghost" disabled={disabled} onClick={() => edit({ ...shape, sections: shape.sections.filter(s => s.key !== section.key) })}>去掉</Button>
          </div>)}
          <Button size="sm" variant="outline" disabled={disabled} onClick={() => shape.kind === "row"
            ? edit({ ...shape, fields: [...shape.fields, { key: nextKey(shape), label: "新的一项", type: "text", options: [], multi: false }] })
            : edit({ ...shape, sections: [...shape.sections, { key: nextKey(shape), title: "新的一节", cited: true }] })}>＋ 加一{shape.kind === "row" ? "项" : "节"}</Button>
        </section>
        <section className="space-y-2"><h3 className="font-medium">没问题的方面要写出来吗？</h3>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant={shape.show !== "all" ? "default" : "outline"} disabled={disabled} onClick={() => edit({ ...shape, show: "problems_only" })}>只写有问题的</Button>
            <Button size="sm" variant={shape.show === "all" ? "default" : "outline"} disabled={disabled} onClick={() => edit({ ...shape, show: "all" })}>每个方面都写</Button>
          </div></section>
        <section className="space-y-2"><label htmlFor="shape-change" className="font-medium">或者用一句话改</label>
          <div className="flex gap-2"><Input id="shape-change" placeholder="比如：再加一项“涉及的药品”" value={request} disabled={disabled || !!busy} onChange={e => setRequest(e.target.value)} />
            <Button variant="outline" disabled={disabled || !!busy || !request.trim() || !formDraftId || dirty} onClick={() => void propose(request.trim())}>{busy === "change" ? "正在改…" : "改"}</Button></div>
          {dirty ? <p className="text-xs text-muted-foreground">描述有未保存的修改，保存后才能用一句话改。</p> : null}
        </section>
        {hints.length ? <ul className="space-y-1 text-xs text-warning-fg">{hints.map(h => <li key={h}>{h}</li>)}</ul> : null}
      </div>
      <aside className="min-w-0 space-y-3 rounded-md border border-faint p-3" aria-label="预览">
        <div className="flex items-center justify-between gap-2"><h3 className="font-medium">预览</h3>
          {shape.kind === "row" ? <div className="flex gap-1"><Button size="sm" variant={preview === "one" ? "default" : "outline"} onClick={() => setPreview("one")}>一份</Button>
            <Button size="sm" variant={preview === "many" ? "default" : "outline"} onClick={() => setPreview("many")}>多份汇总表</Button></div> : null}</div>
        <p className="rounded bg-warning-bg px-2 py-1 text-xs text-warning-fg">示意，不是真结果：只看样子</p>
        {shape.kind === "row" && preview === "many" ? <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="bg-secondary text-left">
          <th className="px-2 py-1">对象</th>{conclusion ? <th className="px-2 py-1">{conclusion.label}</th> : null}{shape.fields.map(f => <th key={f.key} className="px-2 py-1">{f.label}</th>)}</tr></thead>
          <tbody>{previewRows.map((value, n) => <tr key={n} className="border-t border-faint"><td className="px-2 py-1">示例-{n + 1}</td>
            {conclusion ? <td className="px-2 py-1">{value}</td> : null}
            {shape.fields.map(f => <td key={f.key} className="px-2 py-1 text-muted-foreground">{exampleText(f.label, value, f.type === "choice")}</td>)}</tr>)}</tbody></table>
          <p className="mt-2 text-xs text-muted-foreground">表头上方有按结论的计数，点数字就筛选；明细 Excel 还会带上原表或病历属性。</p></div>
          : <div className="space-y-2">
            {conclusion ? <p><span className="text-muted-foreground">{conclusion.label}：</span><span className="rounded-full bg-secondary px-3 py-0.5 font-medium">{previewRows[0]}</span></p> : null}
            {(shape.kind === "row" ? shape.fields.map(f => ({ key: f.key, title: f.label, cited: f.type === "cited_text", choice: f.type === "choice" }))
              : shape.sections.map(s => ({ key: s.key, title: s.title, cited: s.cited, choice: false }))).map(part =>
              <div key={part.key}><p className="text-xs text-muted-foreground">{part.title}</p>
                <p>{exampleText(part.title, previewRows[0], part.choice)}{part.cited ? <span className="ml-1 rounded bg-secondary px-1 text-xs text-primary">出处</span> : null}</p></div>)}
          </div>}
      </aside>
    </div> : null}
    {batchCapable ? <section className="space-y-2"><label htmlFor="batch-report-requirement">批量跑完后的汇总报告要求（可不填，不填就出默认汇总）</label>
      <Textarea id="batch-report-requirement" value={reportRequirement || ""} disabled={disabled} onChange={e => onReportRequirement?.(e.target.value)} />
      <p className="text-xs text-muted-foreground">要统计的分类最好定义成上面的选项列。修改要求需发布新版本。</p></section> : null}
    {shape ? <div className="flex flex-wrap items-center gap-3 border-t border-faint pt-3">
      {isConfirmed ? <p role="status" className="text-success-fg">结果样子已确认。改动后要重新确认。</p>
        : <Button disabled={disabled || !!busy || (!formDraftId && !dirty)} onClick={() => void confirm()}>{busy === "confirm" ? "正在确认…" : "样子对了，确认"}</Button>}
      {!isConfirmed && saved && confirmed ? <p className="text-xs text-warning-fg">样子改过了，确认后才生效。</p> : null}
    </div> : null}
  </CardContent></Card>;
}

type ShapeProps = ComponentProps<typeof DescriptionShapeConfirm> & { decision?: DecisionRules | null };

export function ShapeConfirm(props: ShapeProps) {
  return props.decision ? <RuleShapeConfirm {...props} decision={props.decision} /> : <DescriptionShapeConfirm {...props} />;
}

/** The decision result component owns these sections. Never propose a second layout from prose.
 * Keep the normal shape confirmation contract; rule/option content stays in decision/v1, so its
 * unrestricted labels and option counts do not have to fit the generic shape editor's limits.
 */
function RuleShapeConfirm({ decision, formDraftId, revision, dirty, disabled, saved, confirmed, batchCapable, reportRequirement, onReportRequirement, onSave, onConfirmed }: ShapeProps & { decision: DecisionRules }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const shape: AuthorShapeValue & { version: 1 } = { version: 1, kind: "sections", show: "all", conclusion: null, fields: [],
    sections: ["结论", "各章小计与总分", "转人工原因与出处", "计算明细"].map((title, i) => ({ key: `decision_${i}`, title, cited: true })) };
  const nodes = resultScoreNodes(decision).summary;
  const isConfirmed = confirmed && !!saved && saved.kind === shape.kind && saved.show === shape.show &&
    saved.conclusion === null && saved.fields.length === 0 && saved.sections.length === shape.sections.length &&
    saved.sections.every((s, i) => s.key === shape.sections[i].key && s.title === shape.sections[i].title && s.cited === shape.sections[i].cited);
  async function confirm() {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      const draft = dirty ? await onSave() : undefined;
      if (dirty && !draft) return;
      const id = draft?.form_draft_id || formDraftId;
      if (id) await onConfirmed(await confirmAuthoringShape(id, draft?.revision ?? revision, shape));
    } catch (err) { setError(formError(err)); }
    finally { setBusy(false); }
  }
  return <Card data-testid="shape-confirm"><CardHeader><CardTitle className="text-base">确认结果样子</CardTitle>
    <p className="text-sm text-muted-foreground">结果样子由规则包决定。以下内容只读；要改结论选项或评分项，请到“评分规则”修改，再确认规则。</p>
  </CardHeader><CardContent className="space-y-4 text-sm">
    <section aria-label="规则包结果样子" className="space-y-3">
      <h3 className="font-medium">{decision.conclusion.label}</h3>
      <p>结论选项：{decision.conclusion.options.map(o => o.label).join("、")}；资料不足或需人工处理时显示“待人工判断”。</p>
      <p>各章小计与总分：{nodes.length ? nodes.map(n => `${n.label}${n.max != null ? `（满分 ${n.max}）` : ""}`).join("；") : "规则包未定义评分小计，按规则显示结论和检查问题。"}</p>
      <p>默认展示各章小计、总分与结论；其余中间计算放在默认收起的“计算明细”。转人工原因与出处入口保持可见。</p>
    </section>
    {batchCapable && <section className="space-y-2"><label htmlFor="rule-batch-report">批量跑完后的汇总报告要求（可不填，不填就出默认汇总）</label>
      <Textarea id="rule-batch-report" value={reportRequirement || ""} disabled={disabled} onChange={e => onReportRequirement?.(e.target.value)} /></section>}
    {error && <p role="alert">{error}</p>}
    {isConfirmed ? <p role="status">结果样子已确认。</p> : <Button disabled={disabled || busy || (!formDraftId && !dirty)} onClick={() => void confirm()}>{busy ? "正在确认…" : "样子对了，确认"}</Button>}
  </CardContent></Card>;
}
