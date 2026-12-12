"use client";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RunValueInput } from "@/components/skill-run/GeneralInputFields";
import type { AuthoringWorkspace, RunField, RunQuestionSuggestion } from "@/lib/api";

export const RUN_FIELD_LIMIT = 5;
/** Same caps as backend services/run_fields.py. */
export const RUN_VALUE_MAX = 200, NAME_LIST_MAX = 5000;
export type RunFieldRow = { id: string; key?: string; label: string; example: string; required: boolean; yes_no: boolean;
  name_list: boolean; list_section: string; suggested?: boolean };

/** Questions the work description itself asks for; nothing is asked until the author adopts one. */
export function runQuestionSuggestions(workspace?: AuthoringWorkspace): RunQuestionSuggestion[] {
  const view = workspace?.adapter_view as { run_questions?: RunQuestionSuggestion[] } | null | undefined;
  return Array.isArray(view?.run_questions) ? view.run_questions : [];
}

export function runFieldRows(workspace?: AuthoringWorkspace): RunFieldRow[] {
  return (workspace?.run_fields || []).map(field => ({ id: field.key || crypto.randomUUID(), key: field.key,
    label: field.label, example: field.example || "", required: field.required !== false, yes_no: Boolean(field.yes_no),
    name_list: Boolean(field.name_list), list_section: field.list_section || "" }));
}

/** Rows the server keeps: a question with words in it. */
export function namedRows(rows: RunFieldRow[]) {
  return rows.filter(row => row.label.trim());
}

export function runFieldPayload(rows: RunFieldRow[]): RunField[] {
  return namedRows(rows).map(row => ({ ...(row.key && { key: row.key }), label: row.label.trim(),
    example: row.yes_no ? "" : row.example.trim(), required: row.required, yes_no: row.yes_no,
    ...(row.name_list && { name_list: true, list_section: row.list_section })}));
}

export function sameRunFields(rows: RunFieldRow[], saved?: RunField[]) {
  const normal = (fields: RunField[]) => JSON.stringify(fields.map(field => [field.key || null, field.label,
    field.yes_no ? "" : field.example || "", field.required !== false, Boolean(field.yes_no),
    Boolean(field.name_list), field.name_list ? field.list_section || "" : ""]));
  return normal(runFieldPayload(rows)) === normal(saved || []);
}

/** Trial answers over their cap; the box keeps the whole paste, so the trial is refused here. */
export function oversizedRunFields(rows: RunFieldRow[], values: Record<string, string>) {
  return namedRows(rows).filter(row => (values[row.id] || "").length > (row.name_list ? NAME_LIST_MAX : RUN_VALUE_MAX))
    .map(row => row.label.trim());
}

/** A name list must say which report section evaluates it; the server refuses it otherwise. */
export function unfinishedNameLists(rows: RunFieldRow[], sections: string[]) {
  return namedRows(rows).filter(row => row.name_list && !sections.includes(row.list_section)).map(row => row.label.trim());
}

export function missingRunFields(rows: RunFieldRow[], values: Record<string, string>) {
  return namedRows(rows).filter(row => row.required && !(values[row.id] || "").trim()).map(row => row.label.trim());
}

/** The same field the run page receives for this question (see backend services/run_fields.py). */
function runPageField(row: RunFieldRow): Record<string, unknown> {
  return row.yes_no ? { key: row.id, label: row.label, type: "select", options: ["是", "否"] }
    : row.name_list ? { key: row.id, label: row.label, type: "textarea", maxLength: NAME_LIST_MAX, name_list: true }
    : { key: row.id, label: row.label, type: "text", maxLength: RUN_VALUE_MAX };
}

export function RunFieldsEditor({ rows, onRows, disabled, sections = [], suggestions = [], onSettle }: {
  rows: RunFieldRow[]; onRows: (rows: RunFieldRow[]) => void; disabled: boolean; sections?: string[];
  /** Suggestions the author has not adopted or declined yet; `onSettle` records either choice. */
  suggestions?: RunQuestionSuggestion[]; onSettle?: (label: string) => void;
}) {
  const edit = (id: string, fields: Partial<RunFieldRow>) => onRows(rows.map(row => row.id === id ? { ...row, ...fields } : row));
  const listRow = rows.find(row => row.name_list)?.id;
  const full = rows.length >= RUN_FIELD_LIMIT;
  const offered = suggestions.filter(item => !rows.some(row => row.label.trim() === item.label));
  const adopt = (item: RunQuestionSuggestion) => {
    onRows([...rows, { id: crypto.randomUUID(), label: item.label, example: "", required: true, yes_no: false,
      name_list: item.name_list, list_section: item.name_list && sections.includes(item.list_section) ? item.list_section : "",
      suggested: true }]);
    onSettle?.(item.label);
  };
  return <section aria-label="使用时要问使用者的" className="space-y-3 border-t pt-4">
    <div>
      <h3 className="font-medium">使用时要问使用者的</h3>
      <p className="text-sm text-muted-foreground">病历里没有、但完成这件事必须知道的信息。使用者每次开始前会先填这些。不需要就留空。</p>
    </div>
    {offered.length > 0 && <div role="group" aria-label="根据工作说明建议" className="space-y-2">
      <p className="text-sm">工作说明里写了下面这些要使用者每次填写。采用后可以再改，不需要就点“不要”。</p>
      {offered.map(item => {
        const listTaken = item.name_list && Boolean(listRow);
        return <div key={item.label} role="group" aria-label={`建议：${item.label}`}
          className="space-y-1 rounded-md border border-dashed border-faint p-3 text-sm">
          <p className="font-medium">{item.label}{item.name_list ? "（一份名单）" : ""}</p>
          <p className="text-muted-foreground">工作说明原句：“{item.source_quote}”</p>
          {item.name_list && <p className="text-muted-foreground">{sections.includes(item.list_section)
            ? `在报告的“${item.list_section}”部分逐项评价` : "采用后请选在报告的哪一部分逐项评价"}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" disabled={disabled || full || listTaken} onClick={() => adopt(item)}>采用</Button>
            <Button variant="ghost" size="sm" disabled={disabled} onClick={() => onSettle?.(item.label)}>不要</Button>
            {full ? <span className="text-xs text-muted-foreground">已有 {RUN_FIELD_LIMIT} 条，先删掉一条才能采用</span>
              : listTaken && <span className="text-xs text-muted-foreground">已经有一份名单，只能有一份</span>}
          </div>
        </div>;
      })}
    </div>}
    {rows.map(row => <div key={row.id} className="space-y-2 rounded-md border border-faint p-3">
      {row.suggested && <p className="text-xs text-muted-foreground">根据工作说明建议，可以修改或删除</p>}
      <div className="flex flex-wrap items-center gap-3">
        <Input aria-label="要问什么" className="min-w-0 flex-1" value={row.label} maxLength={30} disabled={disabled}
          placeholder="要问什么，例如：患者体重（kg）" onChange={event => edit(row.id, { label: event.target.value })} />
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={row.required} disabled={disabled}
            onChange={() => edit(row.id, { required: !row.required })} />必须填
        </label>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={row.yes_no} disabled={disabled}
            onChange={() => edit(row.id, { yes_no: !row.yes_no, name_list: false, list_section: "" })} />只答是或否
        </label>
        {sections.length > 0 && <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={row.name_list} disabled={disabled || Boolean(listRow && listRow !== row.id)}
            onChange={() => edit(row.id, { name_list: !row.name_list, yes_no: false,
              list_section: row.name_list ? "" : sections.length === 1 ? sections[0] : "" })} />这是一份名单
        </label>}
        <Button variant="ghost" size="sm" aria-label="删除这一条" disabled={disabled}
          onClick={() => onRows(rows.filter(item => item.id !== row.id))}>删除</Button>
      </div>
      {row.name_list && <div className="space-y-1 text-sm">
        <p className="text-muted-foreground">使用者整段粘贴名单（一行一项，最多 {NAME_LIST_MAX} 字）。程序先按名单在病历原文里逐项查找，
          只把找到的项交给报告逐项评价；没找到的、报告漏评的，会在结果末尾“补充说明”里列出。</p>
        <label className="flex flex-wrap items-center gap-2">在报告的哪一部分逐项评价
          <select aria-label="在报告的哪一部分逐项评价" className="h-9 rounded-md border border-input bg-background px-2"
            value={row.list_section} disabled={disabled} onChange={event => edit(row.id, { list_section: event.target.value })}>
            <option value="">请选择</option>
            {sections.map(title => <option key={title} value={title}>{title}</option>)}
          </select>
        </label>
        {!sections.includes(row.list_section) && <p className="text-danger-fg">请选一个报告部分</p>}
      </div>}
      {!row.yes_no && <Input aria-label="给使用者看的示例" className="text-sm" value={row.example} maxLength={60} disabled={disabled}
        placeholder="给使用者看的示例（可不写），例如：62" onChange={event => edit(row.id, { example: event.target.value })} />}
    </div>)}
    <div className="flex items-center gap-3">
      {rows.length < RUN_FIELD_LIMIT && <Button variant="outline" size="sm" disabled={disabled}
        onClick={() => onRows([...rows, { id: crypto.randomUUID(), label: "", example: "", required: true, yes_no: false,
          name_list: false, list_section: "" }])}>＋加一条</Button>}
      <span className="text-xs text-muted-foreground">最多 {RUN_FIELD_LIMIT} 条，每条不超过 30 字</span>
    </div>
  </section>;
}

/** Before a trial the author answers exactly what the user will see on the run page. */
export function RunFieldAnswers({ rows, values, onValues, disabled, notice }: {
  rows: RunFieldRow[]; values: Record<string, string>; onValues: (values: Record<string, string>) => void; disabled: boolean;
  notice?: string;
}) {
  const named = namedRows(rows);
  if (!named.length) return null;
  return <section aria-label="试跑前填写" className="space-y-3 border-t pt-4">
    <div>
      <h3 className="font-medium">试跑前填写</h3>
      <p className="text-sm text-muted-foreground">下面这些框，就是使用者以后开始前看到的样子。</p>
    </div>
    {named.map(row => {
      const id = `run-answer-${row.id}`;
      return <div key={row.id} className="space-y-2">
        <div>
          <Label htmlFor={id}>{row.label.trim()}{row.required ? " *" : ""}</Label>
          {!row.required && <span className="ml-1 text-xs text-muted-foreground">（选填）</span>}
        </div>
        <div className="max-w-md">
          <RunValueInput id={id} field={runPageField(row)} value={values[row.id] ?? ""} disabled={disabled}
            onChange={value => onValues({ ...values, [row.id]: String(value) })} />
        </div>
        {!row.yes_no && row.example.trim() && <p className="text-xs text-muted-foreground">示例：{row.example.trim()}</p>}
      </div>;
    })}
    {notice && <p className="text-sm text-danger-fg">{notice}</p>}
  </section>;
}
