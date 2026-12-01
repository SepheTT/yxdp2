import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ReportBlueprintView } from "@/components/skill-run/ReportBlueprintView";
import { getTrialReport, regenerateTrialReport } from "@/lib/api";
import type { AuthoringWorkspace } from "@/lib/api";
import type { ReportBlueprint, ReportBlueprintView as ReportView, ReportChoice, ReportColumn, ReportOutlineKey, ReportPart, ReportStatus } from "@/lib/report-blueprint";
import { moveOrderedItem, OrderedItemActions } from "./ordered-items";

const statuses: Record<ReportStatus, string> = {
  issue: "问题", manual_required: "待核对", not_checked: "没检查",
  no_concern: "未见问题", not_applicable: "不适用", out_of_scope: "范围外",
};
const columns: Record<ReportColumn, string> = {
  object: "对象", check: "检查项", status: "结果", conclusion: "结论", reason: "原因", recommendation: "建议", basis: "出处",
};
const kinds: Record<ReportPart["kind"], string> = {
  text: "固定文字", source_table: "原始数据表", ledger: "逐项结果表", metric: "统计", prose: "文字段落",
};

function newPart(kind: ReportPart["kind"], table: boolean): ReportPart {
  const base = { id: crypto.randomUUID(), title: kinds[kind] };
  const selection = { check_ids: [], statuses: [], labels: {} };
  switch (kind) {
    case "text": return { ...base, kind, text: "" };
    case "source_table": return { ...base, kind, source: table ? "table" : "document", columns: [] };
    case "ledger": return { ...base, ...selection, kind, columns: Object.keys(columns) as ReportColumn[], judgment_columns: [] };
    case "metric": return { ...base, ...selection, kind };
    case "prose": return { ...base, kind, requirement: "" };
  }
}

function toggle<T>(items: T[], value: T, checked: boolean) {
  return checked ? [...items, value] : items.filter(item => item !== value);
}

export type JudgmentBinding = { outline: ReportOutlineKey; part_id: string; editor_id: string };

export type ReportEditorOptions = {
  addCheck?: (outline: ReportOutlineKey, partId: string) => void;
  tableColumns?: ReportChoice[];
};

export function ReportBlueprintEditor({ workspace, disabled, save, upload, options, onStartRevision }: {
  workspace: AuthoringWorkspace;
  disabled: boolean;
  save: (value: ReportBlueprint) => void;
  upload: (outline: ReportOutlineKey, file: File) => void;
  options?: ReportEditorOptions;
  onStartRevision?: () => void;
}) {
  const [value, setValue] = useState(workspace.report_blueprint);
  const [outline, setOutline] = useState<ReportOutlineKey>("single");
  const [kind, setKind] = useState<ReportPart["kind"]>("text");
  const [expanded, setExpanded] = useState<string>();
  useEffect(() => setValue(workspace.report_blueprint), [workspace.report_blueprint]);
  if (!value) return null;

  const isTable = workspace.adapter_key === "table-checking";
  const checks = workspace.report_checks || [];
  const sources = workspace.report_sources || [];
  const selected = value[outline];
  const changed = JSON.stringify(value) !== JSON.stringify(workspace.report_blueprint);
  const invalid = [value.single, value.batch].some(section => section.parts.some(part =>
    !part.title.trim() || part.kind === "prose" && !part.requirement.trim()));
  const update = (next: typeof selected) => setValue({ ...value, [outline]: next });
  const updatePart = (next: ReportPart) => update({ ...selected, parts: selected.parts.map(part => part.id === next.id ? next : part) });

  return <fieldset className="space-y-3 rounded-md border p-4" disabled={disabled}>
    <legend className="px-1 font-semibold">报告怎么展示</legend>
    <div className="flex gap-2" role="group" aria-label="选择报告">
      {(["single", "batch"] as const).map(key => <Button key={key} type="button" aria-pressed={outline === key}
        variant={outline === key ? "default" : "outline"} onClick={() => { setOutline(key); setExpanded(undefined); }}>
        {key === "single" ? "单份结果" : "批量汇总"}
      </Button>)}
    </div>
    {outline === "batch" && <p className="text-sm text-muted-foreground">可以先保存大纲。试跑预览展示单份结果。</p>}
    <div className="flex flex-wrap items-center gap-3">
      <label className="text-sm">报告外观
        <select className="ml-2 rounded border bg-background p-2" value={selected.template || ""}
          onChange={event => update({ ...selected, template: event.target.value || null })}>
          <option value="">使用默认样式</option>
          {Object.entries(workspace.report_templates || {}).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>
      <label className="text-sm">上传 Word 样式模板
        <input type="file" accept=".docx,.dotx" className="ml-2" disabled={disabled || changed} onChange={event => {
          const file = event.target.files?.[0];
          if (file) upload(outline, file);
          event.target.value = "";
        }} />
      </label>
    </div>
    <ol className="space-y-2">
      {selected.parts.map((part, index) => <li key={part.id} className="rounded-md border p-3">
        <div className="flex items-center gap-2">
          <span className="w-24 text-sm text-muted-foreground">{kinds[part.kind]}</span>
          <Input aria-label={`第 ${index + 1} 块标题`} value={part.title} maxLength={120}
            onChange={event => updatePart({ ...part, title: event.target.value })} />
          <OrderedItemActions label={part.title} disabled={disabled} first={index === 0} last={index === selected.parts.length - 1}
            expanded={expanded === part.id}
            onMoveUp={() => update({ ...selected, parts: moveOrderedItem(selected.parts, index, index - 1) })}
            onMoveDown={() => update({ ...selected, parts: moveOrderedItem(selected.parts, index, index + 1) })}
            onToggle={() => setExpanded(expanded === part.id ? undefined : part.id)}
            onRemove={() => update({ ...selected, parts: selected.parts.filter(item => item.id !== part.id) })} />
        </div>
        {expanded === part.id && <div className="mt-3 space-y-3 border-t pt-3">
          {part.kind === "text" && <label>正文<Textarea value={part.text} maxLength={12000}
            onChange={event => updatePart({ ...part, text: event.target.value })} /></label>}
          {part.kind === "prose" && <label>这段要说明什么<Textarea value={part.requirement} maxLength={4000}
            onChange={event => updatePart({ ...part, requirement: event.target.value })} /></label>}
          {part.kind === "source_table" && <>
            {isTable ? <p className="text-sm">从本次核对的原表行取数。</p> : <label>原始资料
              <select className="ml-2 rounded border bg-background p-2" value={part.row_type || ""}
                onChange={event => updatePart({ ...part, source: event.target.value ? "structured" : "document",
                  row_type: event.target.value || null, columns: [] })}>
                <option value="">PDF 等文书（待人工核对）</option>
                {sources.map(source => <option key={source.key} value={source.key}>{source.title}</option>)}
              </select>
            </label>}
            <fieldset className="flex flex-wrap gap-3 text-sm">
              <legend>显示哪些原始列</legend>
              {(part.source === "table" ? options?.tableColumns || [] : sources.find(source => source.key === part.row_type)?.columns || [])
                .map(column => <label className="flex gap-1" key={column.key}>
                  <input type="checkbox" checked={part.columns.some(item => item.key === column.key)} onChange={event =>
                    updatePart({ ...part, columns: event.target.checked ? [...part.columns, column] :
                      part.columns.filter(item => item.key !== column.key) })} />{column.title}
                </label>)}
              <span className="text-muted-foreground">{part.source === "document" ? "原始行列由人工核对。" : "未选时显示可读取的列。"}</span>
            </fieldset>
          </>}
          {(part.kind === "ledger" || part.kind === "metric") && <>
            {!!checks.length && <fieldset className="flex flex-wrap gap-3 text-sm">
              <legend>选择检查项（留空用全部）</legend>
              {checks.map(check => <label key={check.key} className="flex gap-1">
                <input type="checkbox" checked={part.check_ids.includes(check.key)} onChange={event =>
                  updatePart({ ...part, check_ids: toggle(part.check_ids, check.key, event.target.checked) })} />{check.title}
              </label>)}
            </fieldset>}
            <fieldset className="grid grid-cols-3 gap-2 text-sm">
              <legend>选择状态和显示用语</legend>
              {(Object.keys(statuses) as ReportStatus[]).map(code => <div key={code}>
                <label className="flex gap-1"><input type="checkbox" checked={part.statuses.includes(code)} onChange={event =>
                  updatePart({ ...part, statuses: toggle(part.statuses, code, event.target.checked) })} />{statuses[code]}</label>
                <Input aria-label={`${statuses[code]}的显示用语`} placeholder={statuses[code]} maxLength={120}
                  value={part.labels[code] || ""} onChange={event => {
                    const labels = { ...part.labels };
                    if (event.target.value) labels[code] = event.target.value;
                    else delete labels[code];
                    updatePart({ ...part, labels });
                  }} />
              </div>)}
            </fieldset>
          </>}
          {part.kind === "ledger" && <>
            <fieldset className="flex flex-wrap gap-3 text-sm">
              <legend>逐项结果表的栏目</legend>
              {(Object.keys(columns) as ReportColumn[]).map(column => <label key={column} className="flex gap-1">
                <input type="checkbox" checked={part.columns.includes(column)} disabled={part.columns.length === 1 && part.columns.includes(column)}
                  onChange={event => updatePart({ ...part, columns: toggle(part.columns, column, event.target.checked) })} />{columns[column]}
              </label>)}
            </fieldset>
            <div className="flex flex-wrap gap-2">
              {part.judgment_columns.map(column => <Button key={column.key} variant="outline" type="button"
                onClick={() => updatePart({ ...part, judgment_columns: part.judgment_columns.filter(item => item.key !== column.key) })}>
                移除“{column.title}”列
              </Button>)}
              {!!checks.length && <select className="rounded border bg-background p-2 text-sm" aria-label="绑定已有检查项" value=""
                onChange={event => {
                  const check = checks.find(item => item.key === event.target.value);
                  if (check) updatePart({ ...part, judgment_columns: [...part.judgment_columns, check] });
                }}>
                <option value="" disabled>绑定已有检查项</option>
                {checks.filter(check => !part.judgment_columns.some(col => col.key === check.key)).map(check =>
                  <option key={check.key} value={check.key}>{check.title}</option>)}
              </select>}
              {options?.addCheck && <Button type="button" variant="outline" disabled={disabled || changed}
                onClick={() => options.addCheck?.(outline, part.id)}>新增判断列</Button>}
            </div>
          </>}
        </div>}
      </li>)}
    </ol>
    <div className="flex flex-wrap gap-2">
      <select aria-label="添加哪一块内容" className="rounded border bg-background p-2" value={kind}
        onChange={event => setKind(event.target.value as ReportPart["kind"])}>
        {(Object.keys(kinds) as ReportPart["kind"][]).map(key => <option key={key} value={key}
          disabled={outline === "batch" && key === "prose" && selected.parts.some(part => part.kind === "prose")}>{kinds[key]}</option>)}
      </select>
      <Button type="button" variant="outline" disabled={disabled || selected.parts.length >= 24 ||
        outline === "batch" && kind === "prose" && selected.parts.some(part => part.kind === "prose")}
        onClick={() => { const part = newPart(kind, isTable); update({ ...selected, parts: [...selected.parts, part] }); setExpanded(part.id); }}>
        添加一块
      </Button>
      <Button type="button" disabled={disabled || !changed || invalid} onClick={() => save(value)}>保存报告大纲</Button>
      {workspace.report_requires_revision && onStartRevision && <Button type="button" variant="outline" disabled={disabled || changed}
        onClick={onStartRevision}>用这个大纲试跑新版</Button>}
    </div>
  </fieldset>;
}

export function TrialReport({ draftId, runId, revision, canWrite, hasProse }: {
  draftId: string; runId: string; revision: number; canWrite: boolean; hasProse: boolean;
}) {
  const [report, setReport] = useState<ReportView>();
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  useEffect(() => {
    let active = true;
    setReport(undefined);
    setError("");
    void getTrialReport(draftId, runId).then(value => {
      if (active) setReport(value);
    }, () => {
      if (active) setError("暂时无法查看这次试跑的报告。");
    });
    return () => { active = false; };
  }, [draftId, runId, revision]);

  async function regenerate() {
    setWorking(true);
    setError("");
    try {
      setReport(await regenerateTrialReport(draftId, runId, revision));
    } catch {
      setError("没能重新生成文字段落，请重试。");
    } finally {
      setWorking(false);
    }
  }

  return <div className="space-y-3">
    {error && <p role="alert">{error}</p>}
    {report && <ReportBlueprintView view={report} runId={runId} draftId={draftId} />}
    {!error && !report && <p role="status">正在读取单份报告…</p>}
    {report && hasProse && canWrite && <Button type="button" variant="outline" disabled={working}
      onClick={() => void regenerate()}>重新生成文字段落</Button>}
  </div>;
}
