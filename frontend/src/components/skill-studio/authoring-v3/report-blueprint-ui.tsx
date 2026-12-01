import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ReportBlueprintView } from "@/components/skill-run/ReportBlueprintView";
import { getTrialReport, previewTrialBatchReport, regenerateTrialReport } from "@/lib/api";
import type { AuthoringWorkspace } from "@/lib/api";
import type { BatchReportPreview, ReportBlueprint, ReportBlueprintView as ReportView, ReportChoice, ReportColumn,
  ReportField, ReportFilter, ReportMeasure, ReportMetric, ReportOutlineKey, ReportPart, ReportStatus } from "@/lib/report-blueprint";
import { moveOrderedItem, OrderedItemActions } from "./ordered-items";

const statuses: Record<ReportStatus, string> = {
  issue: "有问题", manual_required: "需人工", not_checked: "没查成",
  no_concern: "未见可疑", not_applicable: "不适用", out_of_scope: "范围外",
};
const columns: Record<ReportColumn, string> = {
  object: "对象", check: "检查项", status: "结果", conclusion: "结论", reason: "原因", recommendation: "建议", basis: "出处",
};
const kinds: Record<ReportPart["kind"], string> = {
  text: "固定文字", source_table: "原始数据表", ledger: "逐项结果表", metric: "统计", prose: "文字段落",
  overview: "批量概况", aspects: "按检查项汇总", delivery: "逐份结论与限制", verdict: "汇总结论",
};
const batchKinds = ["overview", "aspects", "delivery", "verdict"];
const measures: Record<ReportMeasure, string> = { count: "数量", ratio: "占比", automatic: "自动结论率" };

function defaultMetric(): ReportMetric {
  return { unit: "item", group_by: [], measures: ["count"], filters: [], numerator: [],
    denominator: [], descending: true };
}

function newPart(kind: ReportPart["kind"], table: boolean): ReportPart {
  const base = { id: crypto.randomUUID(), title: kinds[kind] };
  const selection = { check_ids: [], statuses: [], labels: {} };
  switch (kind) {
    case "text": return { ...base, kind, text: "" };
    case "source_table": return { ...base, kind, source: table ? "table" : "document", columns: [] };
    case "ledger": return { ...base, ...selection, kind, columns: Object.keys(columns) as ReportColumn[], judgment_columns: [] };
    case "metric": return { ...base, ...selection, kind };
    case "prose": return { ...base, kind, requirement: "" };
    case "overview":
    case "aspects":
    case "delivery": return { ...base, kind };
    case "verdict": return { ...base, ...selection, kind, match: "any", label: "有问题" };
  }
}

function toggle<T>(items: T[], value: T, checked: boolean) {
  return checked ? [...items, value] : items.filter(item => item !== value);
}

export type JudgmentBinding = { outline: ReportOutlineKey; part_id: string; editor_id: string };

export type JudgmentDraft = { title: string; rule: string };

export type ReportEditorOptions = {
  addCheck?: (outline: ReportOutlineKey, partId: string, judgment: JudgmentDraft) => void;
  tableColumns?: ReportChoice[];
};

export function ReportBlueprintEditor({ workspace, disabled, save, upload, options, onStartRevision, batchTrial }: {
  workspace: AuthoringWorkspace;
  disabled: boolean;
  save: (value: ReportBlueprint) => void;
  upload: (outline: ReportOutlineKey, file: File) => void;
  options?: ReportEditorOptions;
  onStartRevision?: () => void;
  batchTrial?: { draftId: string; runId: string };
}) {
  const [value, setValue] = useState(workspace.report_blueprint);
  const [outline, setOutline] = useState<ReportOutlineKey>(workspace.report_single_capable === false ? "batch" : "single");
  const [kind, setKind] = useState<ReportPart["kind"]>("text");
  const [expanded, setExpanded] = useState<string>();
  const [judgment, setJudgment] = useState<(JudgmentDraft & { outline: ReportOutlineKey; partId: string })>();
  const [batchPreview, setBatchPreview] = useState<BatchReportPreview>();
  const [previewError, setPreviewError] = useState("");
  const [generating, setGenerating] = useState(false);
  const trialId = batchTrial?.draftId;
  const trialRun = batchTrial?.runId;
  useEffect(() => setValue(workspace.report_blueprint), [workspace.report_blueprint]);
  useEffect(() => { setBatchPreview(undefined); setPreviewError(""); }, [trialId, trialRun]);
  useEffect(() => {
    if (!trialId || !trialRun || !value) return;
    let active = true;
    const timer = window.setTimeout(() => {
      void previewTrialBatchReport(trialId, trialRun, value).then(result => {
        if (active) { setBatchPreview(result); setPreviewError(""); }
      }, () => {
        if (active) { setBatchPreview(undefined); setPreviewError("暂时无法查看汇总，请检查大纲和试用材料。"); }
      });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [trialId, trialRun, value, workspace.workspace_revision]);
  if (!value) return null;

  const isTable = workspace.adapter_key === "table-checking" ||
    batchPreview?.fields.some(field => field.key.startsWith("table:")) === true;
  const checks = workspace.report_checks || [];
  const sources = workspace.report_sources || [];
  const selected = outline === "batch" && !value.batch.parts.length && workspace.report_batch_defaults
    ? { ...value.batch, parts: workspace.report_batch_defaults } : value[outline];
  const changed = JSON.stringify(value) !== JSON.stringify(workspace.report_blueprint);
  const invalid = [value.single, value.batch].some(section => section.parts.some(part =>
    !part.title.trim() || part.kind === "prose" && !part.requirement.trim() || part.kind === "verdict" && !part.label.trim()));
  const update = (next: typeof selected) => setValue({ ...value, [outline]: next });
  const updatePart = (next: ReportPart) => update({ ...selected, parts: selected.parts.map(part => part.id === next.id ? next : part) });

  return <fieldset className="space-y-3 rounded-md border p-4" disabled={disabled}>
    <legend className="px-1 font-semibold">报告怎么展示</legend>
    <div className="flex gap-2" role="group" aria-label="选择报告">
      {(["single", "batch"] as const).filter(key => key === "batch" || workspace.report_single_capable !== false)
        .map(key => <Button key={key} type="button" aria-pressed={outline === key}
        variant={outline === key ? "default" : "outline"} onClick={() => { setOutline(key); setExpanded(undefined); setKind("text"); }}>
        {key === "single" ? "单份结果" : "批量汇总"}
      </Button>)}
    </div>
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
              {(part.source === "table" ? options?.tableColumns || batchPreview?.fields.filter(field => field.key.startsWith("table:"))
                .map(field => ({ ...field, key: field.key.slice(6) })) || [] : sources.find(source => source.key === part.row_type)?.columns || [])
                .map(column => <label className="flex gap-1" key={column.key}>
                  <input type="checkbox" checked={part.columns.some(item => item.key === column.key)} onChange={event =>
                    updatePart({ ...part, columns: event.target.checked ? [...part.columns, column] :
                      part.columns.filter(item => item.key !== column.key) })} />{column.title}
                </label>)}
              <span className="text-muted-foreground">{part.source === "document" ? "原始行列由人工核对。" : "未选时显示可读取的列。"}</span>
            </fieldset>
          </>}
          {part.kind === "metric" && outline === "batch" && <MetricEditor value={part.query || defaultMetric()}
            fields={batchPreview?.fields || []} update={query => updatePart({ ...part, query })} />}
          {part.kind === "verdict" && <div className="flex flex-wrap gap-2">
            <label>何时写进汇总 <select value={part.match} onChange={event =>
              updatePart({ ...part, match: event.target.value === "all" ? "all" : "any" })}>
              <option value="any">任一项符合</option><option value="all">每一项都符合</option>
            </select></label>
            <label>显示的结论<Input value={part.label} onChange={event => updatePart({ ...part, label: event.target.value })} /></label>
          </div>}
          {(part.kind === "ledger" || part.kind === "metric" || part.kind === "verdict") && <>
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
                onClick={() => setJudgment({ outline, partId: part.id, title: "", rule: "" })}>新增判断列</Button>}
            </div>
            {options?.addCheck && judgment?.outline === outline && judgment.partId === part.id && <fieldset className="space-y-2" disabled={disabled || changed}>
              <label className="block">判断列名称<Input autoFocus maxLength={80} value={judgment.title}
                onChange={event => setJudgment({ ...judgment, title: event.target.value })} /></label>
              <label className="block">怎么判<Textarea value={judgment.rule} maxLength={2000} rows={2}
                onChange={event => setJudgment({ ...judgment, rule: event.target.value })} /></label>
              <Button type="button" variant="outline" disabled={!judgment.title.trim() || !judgment.rule.trim()} onClick={() => {
                options.addCheck?.(outline, part.id, { title: judgment.title.trim(), rule: judgment.rule.trim() });
                setJudgment(undefined);
              }}>加入检查项</Button>
              <Button type="button" variant="ghost" onClick={() => setJudgment(undefined)}>取消</Button>
            </fieldset>}
          </>}
        </div>}
      </li>)}
    </ol>
    <div className="flex flex-wrap gap-2">
      <select aria-label="添加哪一块内容" className="rounded border bg-background p-2" value={kind}
        onChange={event => setKind(event.target.value as ReportPart["kind"])}>
        {(Object.keys(kinds) as ReportPart["kind"][]).filter(key => outline === "batch" || !batchKinds.includes(key)).map(key => <option key={key} value={key}
          disabled={outline === "batch" && key === "prose" && selected.parts.some(part => part.kind === "prose")}>{kinds[key]}</option>)}
      </select>
      <Button type="button" variant="outline" disabled={disabled || selected.parts.length >= 24 ||
        outline === "batch" && kind === "prose" && selected.parts.some(part => part.kind === "prose")}
        onClick={() => {
          const empty = newPart(kind, isTable);
          const part = empty.kind === "metric" && outline === "batch" ? { ...empty, query: defaultMetric() } : empty;
          update({ ...selected, parts: [...selected.parts, part] }); setExpanded(part.id);
        }}>
        添加一块
      </Button>
      <Button type="button" disabled={disabled || !changed || invalid} onClick={() => save(value)}>保存报告大纲</Button>
      {workspace.report_requires_revision && onStartRevision && <Button type="button" variant="outline" disabled={disabled || changed}
        onClick={onStartRevision}>用这个大纲试跑新版</Button>}
    </div>
    {trialId && trialRun && <>
      {previewError && <p role="alert">{previewError}</p>}
      {batchPreview && <ReportBlueprintView view={batchPreview.view} runId={trialRun} batchPreview />}
      {batchPreview?.can_generate && value.batch.parts.some(part => part.kind === "prose") &&
        <Button type="button" variant="outline" disabled={generating || changed || invalid}
          onClick={() => void (async () => {
            setGenerating(true);
            try {
              setBatchPreview(await previewTrialBatchReport(trialId, trialRun, undefined, workspace.workspace_revision));
              setPreviewError("");
            } catch { setPreviewError("分析未生成，可重新生成"); }
            finally { setGenerating(false); }
          })()}>生成分析预览</Button>}
    </>}
  </fieldset>;
}

function MetricEditor({ value, fields, update }: {
  value: ReportMetric; fields: ReportField[]; update: (value: ReportMetric) => void;
}) {
  const ledger = fields.filter(field => field.key === "status" || field.key === "check");
  return <div className="space-y-3 text-sm">
    <label>按什么数 <select value={value.unit} onChange={event =>
      update({ ...value, unit: event.target.value === "item" ? "item" : "object" })}>
      <option value="item">检查项条目</option><option value="object">资料对象</option>
    </select></label>
    <fieldset className="space-y-2"><legend>按什么分组</legend>
      {[0, 1, 2].map(index => <div key={index} className="flex flex-wrap gap-2">
        <select aria-label={`第 ${index + 1} 个分组`} value={value.group_by[index]?.field || ""}
          disabled={index > value.group_by.length} onChange={event => {
            const next = [...value.group_by];
            if (event.target.value) next[index] = { field: event.target.value };
            else next.splice(index, 1);
            update({ ...value, group_by: next });
          }}>
          <option value="">不分组</option>
          {fields.filter(field => !value.group_by.some((item, i) => i !== index && item.field === field.key))
            .map(field => <option key={field.key} value={field.key}>{field.title}</option>)}
        </select>
        {value.group_by[index] && !ledger.some(field => field.key === value.group_by[index].field) &&
          <label>用什么符号拆开 <input className="w-24 border" maxLength={12} placeholder="不拆开"
            value={value.group_by[index].split || ""} onChange={event => update({ ...value,
              group_by: value.group_by.map((group, i) => i === index ? { ...group, split: event.target.value || null } : group),
            })} /></label>}
      </div>)}
    </fieldset>
    <fieldset className="flex flex-wrap gap-3"><legend>统计什么</legend>
      {(Object.keys(measures) as ReportMeasure[]).map(key => <label key={key}>
        <input type="checkbox" checked={value.measures.includes(key)}
          disabled={value.measures.length === 1 && value.measures.includes(key)}
          onChange={event => update({ ...value, measures: toggle(value.measures, key, event.target.checked),
            sort_by: !event.target.checked && value.sort_by === key ? null : value.sort_by })} /> {measures[key]}
      </label>)}
    </fieldset>
    <MetricFilters title="只看哪些" fields={fields} selected={value.filters} update={filters => update({ ...value, filters })} />
    {value.measures.includes("ratio") && <>
      <MetricFilters title="占比算哪些" fields={ledger} selected={value.numerator} update={numerator => update({ ...value, numerator })} />
      <MetricFilters title="占比和哪些比" fields={ledger} selected={value.denominator} update={denominator => update({ ...value, denominator })} />
    </>}
    <div className="flex flex-wrap gap-3">
      <label>按什么排序 <select value={value.sort_by || ""} onChange={event =>
        update({ ...value, sort_by: (event.target.value as ReportMeasure) || null })}>
        <option value="">按分组</option>
        {value.measures.map(key => <option key={key} value={key}>{measures[key]}</option>)}
      </select></label>
      {value.sort_by && <label>顺序 <select value={value.descending ? "desc" : "asc"} onChange={event =>
        update({ ...value, descending: event.target.value === "desc" })}>
        <option value="desc">从多到少</option><option value="asc">从少到多</option>
      </select></label>}
      <label>显示前几组 <input type="number" min={1} max={1000} className="w-24 border" placeholder="全部"
        value={value.limit ?? ""} onChange={event => update({ ...value, limit: event.target.value ? Number(event.target.value) : null })} /></label>
    </div>
  </div>;
}

function MetricFilters({ title, fields, selected, update }: {
  title: string; fields: ReportField[]; selected: ReportFilter[]; update: (filters: ReportFilter[]) => void;
}) {
  const [key, setKey] = useState("");
  const field = fields.find(item => item.key === key);
  return <fieldset className="space-y-1">
    <legend>{title}</legend>
    <select aria-label={title} value={key} onChange={event => setKey(event.target.value)}>
      <option value="">选择一栏</option>
      {fields.map(item => <option key={item.key} value={item.key}>{item.title}</option>)}
    </select>
    <div className="flex flex-wrap gap-2">
      {field?.values.map(item => <label key={item.key}>
        <input type="checkbox" checked={selected.some(filter => filter.field === key && filter.values.includes(item.key))}
          onChange={event => {
            const values = toggle(selected.find(filter => filter.field === key)?.values || [], item.key, event.target.checked);
            update([...selected.filter(filter => filter.field !== key), ...(values.length ? [{ field: key, values }] : [])]);
          }} /> {item.title}
      </label>)}
    </div>
    {selected.map(filter => <button key={filter.field} type="button" className="mr-2 underline"
      onClick={() => update(selected.filter(item => item !== filter))}>
      清除{fields.find(item => item.key === filter.field)?.title || "此栏"}的选择
    </button>)}
  </fieldset>;
}

export function HistoricalBatchReport({ draftId, runId }: { draftId: string; runId: string }) {
  const [preview, setPreview] = useState<BatchReportPreview>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    setPreview(undefined); setFailed(false);
    void previewTrialBatchReport(draftId, runId).then(result => {
      if (active) setPreview(result);
    }, () => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [draftId, runId]);
  if (failed) return <p role="alert">暂时无法查看这批试用材料的汇总。</p>;
  return preview ? <ReportBlueprintView view={preview.view} runId={runId} batchPreview /> : null;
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
