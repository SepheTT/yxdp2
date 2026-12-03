"use client";

import { useEffect, useRef, useState } from "react";
import { CheckItemsReport, type CheckItemsReportValue } from "@/components/skill-run/CheckItemsReport";
import { TableReviewPrepare } from "@/components/skill-run/TableReviewPrepare";
import type { TableInputPolicy, TableInspection, TableMapping, TablePreview } from "@/components/skill-run/table-review-types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { ApiRequestError, uploadLibraryFiles } from "@/lib/api";
import { LibraryMaterialPicker } from "@/components/skill-editor/LibraryMaterialPicker";
import type { AuthoringWorkspace, WorkspaceMaterial, WorkspaceTarget } from "@/lib/api";
import type { JudgmentBinding, JudgmentDraft } from "./report-blueprint-ui";
import type { WorkspaceConfigurationProps, WorkspaceUi } from "./workspace-ui";

const labelCodes = ["issue", "manual_required", "no_concern", "not_checked"] as const;
type Labels = Record<typeof labelCodes[number], string>;
type Check = {check_id: string; label: string; instruction: string; source_quote: string;
  supplemental_source_quotes?: string[]; no_concern_basis_roles?: string[]; no_concern_requires_tools?: string[]};
type GroupingAnswer = "row" | "group" | "unspecified";
type Settings = {policy: TableInputPolicy; checks: Check[]; labels: Labels;
  original_grouping?: GroupingAnswer; replace_grouping_quote?: string; judgment_check_ids?: string[]};
type TableWorkspace = {settings?: Settings; checks?: Check[]; check_text?: string; file_ids: string[];
  output_sample_count: number; ready: boolean; requirements_confirmed: boolean; base?: WorkspaceTarget; revision_text?: string;
  selected_rows?: Record<string, number[]>; selected_files?: Record<string, string>;
  selected_sheets?: Record<string, string | null>; table_selection?: {file_id: string; sheet?: string}; input_sample_id?: string};
const view = (workspace?: AuthoringWorkspace) => workspace?.adapter_view as TableWorkspace | undefined;
const tableExtensions = [".xlsx", ".csv", ".tsv"];
const splitColumns = (value: string) => value.split(/[、,，]/).map(item => item.trim()).filter(Boolean);
const policyColumns = (policy: TableInputPolicy) => [...new Set([
  ...Object.values(policy.check_fields).flat(), ...(policy.group_key_field ? [policy.group_key_field] : []),
])];

/** The first thing still missing, named by the item it belongs to. */
export function requirementProblem({checks, fields, headers, text, grouping, originalGrouping, groupKey, continuation, authoredJudgments = []}: {
  checks: Check[]; fields: Record<string, string>; headers: string[]; text: string; grouping: string;
  originalGrouping: string; groupKey: string; continuation: string; authoredJudgments?: string[];
}): string {
  if (!originalGrouping) return "请在“原要求说一次查哪几行？”里对照原要求选一项。";
  if (!grouping) return "请在“一次查哪几行”里选一项。";
  if (grouping === "group" && !groupKey.trim()) return "按编号合组时，请选编号所在的列。";
  if (grouping === "group" && !continuation) return "按编号合组时，请选空编号怎么处理。";
  for (const [index, check] of checks.entries()) {
    const name = check.label.trim() ? `「${check.label.trim()}」` : `第 ${index + 1} 项`;
    if (!check.label.trim()) return `第 ${index + 1} 项还没填检查项名称。`;
    if (!check.source_quote.trim()) return `${name}还没填对应的原句。`;
    const originals = [check.source_quote, ...(check.supplemental_source_quotes || [])];
    if (authoredJudgments.includes(check.check_id)) originals.shift();
    for (const quote of originals.filter(item => item.trim())) {
      if (!text.includes(quote)) return `${name}的原句在原要求里找不到，请从原要求里原样复制。`;
    }
    const columns = splitColumns(fields[check.check_id] || "");
    if (!columns.length) return `${name}还没选要看的列。`;
    if (new Set(columns).size !== columns.length) return `${name}要看的列有重复。`;
    const unknown = headers.length ? columns.find(column => !headers.includes(column)) : undefined;
    if (unknown) return `${name}要看的列“${unknown}”不在所选表格的表头里。`;
  }
  if (grouping === "group" && headers.length && !headers.includes(groupKey.trim())) return `编号列“${groupKey.trim()}”不在所选表格的表头里。`;
  return "";
}

/** Server refusals mapped back to the item they concern. */
function requirementError(reason: unknown, checks: Check[]): string {
  if (!(reason instanceof ApiRequestError)) return "没能保存检查要求，请稍后重试。";
  if (reason.error_code === "workspace_table_check_quote_replaced") return reason.message;
  if (reason.error_code === "workspace_table_grouping_confirmation_required") return "请对照原要求确认一次查哪几行；与原要求不同时，请粘贴要替换的原句。";
  const detail = reason.raw_detail as {fields?: string[]} | undefined;
  if (reason.error_code === "workspace_table_grouping_quote_invalid" || detail?.fields?.includes("replace_grouping_quote")) {
    return "请在“一次查哪几行”里，从原要求原样复制一段只出现一次的行组规则。";
  }
  const field = detail?.fields?.find(item => /^checks\.\d+(?:\.|$)/.test(item));
  if (reason.error_code === "workspace_check_quote_invalid") {
    const index = field ? Number(field.split(".")[1]) : undefined;
    const label = index === undefined ? "" : checks[index]?.label.trim();
    const name = label ? `「${label}」` : index === undefined ? "有一项" : `第 ${index + 1} 项`;
    const quote = field?.includes(".supplemental_source_quotes.") ? "补充原句" : "原句";
    return `${name}的${quote}在原要求里找不到或出现了不止一次，请原样复制一段只出现一次的原话。`;
  }
  if (field) {
    const index = Number(field.split(".")[1]);
    const name = checks[index]?.label.trim() ? `「${checks[index].label.trim()}」` : `第 ${index + 1} 项`;
    return `${name}的内容不完整或太长，请核对名称、原句和要看的列。`;
  }
  if (detail?.fields?.some(item => item.startsWith("policy"))) return "请核对一次查哪几行、编号列和每项要看的列。";
  if (detail?.fields?.some(item => item.startsWith("labels"))) return "“结果怎么写”里的用语不能为空，也不能超过 80 个字。";
  if (reason.error_code === "workspace_judgment_rule_invalid") return "请写一句新的判断标准，并确认没有和已有原句重复。";
  return "没能保存检查要求，请核对后重试。";
}

function SelectTable({policy, action, disabled, base, slot, fileId, sheet, preparedMapping, showFilePicker = true, onSelected}: {
  policy: TableInputPolicy; action: WorkspaceConfigurationProps['action']; disabled: boolean;
  slot: "primary" | "secondary"; fileId?: string; sheet?: string; base?: WorkspaceTarget;
  preparedMapping?: TableMapping; showFilePicker?: boolean;
  onSelected: (ref: WorkspaceMaterial, rows: number[]) => void;
}) {
  const [paste, setPaste] = useState("");
  const [oneObject, setOneObject] = useState(false);
  const [error, setError] = useState("");
  return <>{(showFilePicker || preparedMapping) && <TableReviewPrepare skillId="workspace" versionId={base?.version_id || "draft"} preselectedFileId={fileId} preselectedSheet={sheet}
    inputPolicy={policy} requiredGrouping={policy.grouping} canRun={!disabled}
    declaredColumns={policyColumns(policy).map(key => ({ key, label: key, required: true }))}
    workspaceSelection={{
      preparedMapping,
      inspect: async (file_id, sheet) => {
        const result = await action<TableInspection>("inspect_material", {file_id, ...(sheet && {sheet})}, base);
        if (!result) throw new Error("无法打开这份表");
        return result;
      },
      preview: async (file_id, { sheet, header_rows, data_start_row, column_mapping, mapping_version }) => {
        const result = await action<TablePreview>("preview_material", {file_id, mapping: {
          sheet, header_rows, data_start_row, column_mapping, mapping_version }}, base);
        if (!result) throw new Error("请核对表头和列对应");
        return result;
      },
      select: async ({fileId: file_id, mapping: {sheet, header_rows, data_start_row, column_mapping, mapping_version}, materialHash, rows}) => {
        const ref = await action<WorkspaceMaterial>("confirm_material", {file_id, mapping: {
          sheet, header_rows, data_start_row, column_mapping, mapping_version }, material_hash: materialHash, rows, slot}, base);
        if (ref) onSelected(ref, rows);
      },
    }} />}
    {!preparedMapping && <details><summary>粘贴一组原表内容</summary>
      <Textarea aria-label="一组原表内容" value={paste} disabled={disabled} onChange={event => setPaste(event.target.value)} />
      <label className="flex gap-2"><input type="checkbox" checked={oneObject} disabled={disabled}
        onChange={event => setOneObject(event.target.checked)}/>这些行属于同一组</label>
      <Button variant="outline" disabled={disabled || !oneObject || !paste.trim()} onClick={() => {
        setError("");
        void action<WorkspaceMaterial>("confirm_text", {text: paste, one_object: true, slot}, base)
          .then(ref => { if (ref) onSelected(ref, paste.split(/\r?\n/).flatMap((line,index) => line.trim() ? [index + 1] : [])); })
          .catch(() => setError("未能确认这组原文，请核对后重试。"));
      }}>确认这组原文</Button>
      {error && <p role="alert">{error}</p>}
    </details>}</>;
}

function Configuration({draft, action, disabled, onMaterial, locked, shape, setShape, renderReport}: WorkspaceConfigurationProps) {
  const saved = view(draft.workspace)!;
  const words = draft.workspace?.report_status_labels;
  const [checks, setChecks] = useState<Check[]>(saved.settings?.checks || saved.checks || []);
  const [fields, setFields] = useState(() => Object.fromEntries(Object.entries(saved.settings?.policy.check_fields || {})
    .map(([key, values]) => [key, values.join("、")])));
  const [grouping, setGrouping] = useState<"row" | "group" | "">(saved.settings?.policy.grouping || "");
  const [originalGrouping, setOriginalGrouping] = useState<GroupingAnswer | "">(
    saved.requirements_confirmed ? saved.settings?.original_grouping || "" : "");
  const [useNewGrouping, setUseNewGrouping] = useState(Boolean(saved.requirements_confirmed && saved.settings?.replace_grouping_quote));
  const [groupingQuote, setGroupingQuote] = useState(saved.requirements_confirmed ? saved.settings?.replace_grouping_quote || "" : "");
  const [groupKey, setGroupKey] = useState(saved.settings?.policy.group_key_field || "");
  const [continuation, setContinuation] = useState<"previous" | "unconfirmed" | "">(saved.settings?.policy.group_continuation || "");
  const [labels, setLabels] = useState<Labels>(saved.settings?.labels ||
    Object.fromEntries(labelCodes.map(code => [code, words?.[code] || ""])) as Labels);
  const [confirmed, setConfirmed] = useState(saved.requirements_confirmed);
  const [judgment, setJudgment] = useState<JudgmentBinding>();
  const [message, setMessage] = useState("");
  const text = saved.revision_text || draft.form.authoring_entry?.original_text || "";
  const [checkText, setCheckText] = useState(saved.check_text || "");
  const selectedFile = saved.selected_files?.primary;
  const sampleFile = selectedFile || saved.table_selection?.file_id || saved.input_sample_id;
  const sampleSheet = (selectedFile ? saved.selected_sheets?.primary : saved.table_selection?.sheet) || undefined;
  const [table, setTable] = useState<{id: string; name: string; inspection: TableInspection}>();
  const [tablePicker, setTablePicker] = useState(false);
  const [tableError, setTableError] = useState("");
  const [removedColumns, setRemovedColumns] = useState<string[]>([]);
  const [inspecting, setInspecting] = useState(false);
  const inspectionRequest = useRef(0);
  const tableFile = table?.id || sampleFile;
  const headers = [...new Set(table?.inspection.columns.map(column => column.label.trim()).filter(Boolean))];
  async function openTable(fileId: string, name?: string, sheet?: string, changing = false) {
    const request = ++inspectionRequest.current;
    setTableError("");
    setInspecting(true);
    try {
      const inspected = await action<TableInspection>("inspect_material", {file_id: fileId, ...(sheet && {sheet})});
      if (!inspected) throw new Error("missing table");
      if (request !== inspectionRequest.current) return;
      const names = [...new Set(inspected.columns.map(column => column.label.trim()).filter(Boolean))];
      setTable({id: fileId, name: name || inspected.file_name || "所选表格", inspection: inspected});
      if (changing) {
        setRemovedColumns([]);
        if (names.length) {
          const removed = [...Object.values(fields).flatMap(splitColumns), groupKey.trim()]
            .filter(column => column && !names.includes(column));
          setFields(Object.fromEntries(Object.entries(fields).map(([key, columns]) =>
            [key, splitColumns(columns).filter(column => names.includes(column)).join("、")])));
          if (!names.includes(groupKey.trim())) setGroupKey("");
          setRemovedColumns([...new Set(removed)]);
        }
        setMessage("");
        markEdited();
      }
    } catch {
      if (request === inspectionRequest.current) setTableError("这份表格打不开。请换一份 XLSX、CSV 或 TSV 表格。");
    } finally {
      if (request === inspectionRequest.current) setInspecting(false);
    }
  }
  useEffect(() => {
    if (sampleFile && !locked) void openTable(sampleFile, undefined, sampleSheet);
    // Read the saved table's header when the form opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  async function uploadTable(files: FileList | null) {
    const file = files?.[0];
    if (!file) return;
    if (!tableExtensions.some(ext => file.name.toLowerCase().endsWith(ext))) { setTableError("请上传 XLSX、CSV 或 TSV 表格。"); return; }
    const uploaded = await uploadLibraryFiles({ files: [file], library_category: "my_files", visibility_scope: "user", upload_origin: "authoring_form" })
      .catch(() => undefined);
    const id = uploaded?.files[0]?.file_id || uploaded?.skipped[0]?.existing_file_id;
    if (!id) { setTableError("表格没能上传，请重试。"); return; }
    await openTable(id, file.name, undefined, true);
  }
  const savedPolicy = saved.settings?.policy;
  const groupingConflict = originalGrouping && originalGrouping !== "unspecified" && grouping && originalGrouping !== grouping;
  const policy = grouping && {grouping, ...(grouping === "group" && {group_key_field: groupKey.trim(),
    group_continuation: continuation || undefined}), check_fields: Object.fromEntries(checks.map(check => [
      check.check_id, (fields[check.check_id] || "").split(/[、,，]/).map(value => value.trim()).filter(Boolean)]))};
  function columnsFor(policy: TableInputPolicy) {
    return policyColumns(policy).map(name => ({
      name, matches: table?.inspection.columns.filter(column => column.label.trim() === name) || [],
    }));
  }
  const trialColumns = savedPolicy && table ? columnsFor(savedPolicy) : [];
  const ambiguousColumn = trialColumns.find(({matches}) => matches.length !== 1);
  const preparedMapping = !locked && table && trialColumns.length && !ambiguousColumn ? {
    ...table.inspection.mapping,
    column_mapping: Object.fromEntries(trialColumns.map(({name, matches}) => [name, matches[0].column])),
  } : undefined;
  const edit = (key: string, delta: Partial<Check>) => setChecks(list => list.map(check =>
    check.check_id === key ? {...check, ...delta} : check));
  function editQuotes(check: Check, sourceQuote: string, supplements = check.supplemental_source_quotes || []) {
    edit(check.check_id, {source_quote: sourceQuote, supplemental_source_quotes: supplements,
      instruction: [sourceQuote, ...supplements.filter(quote => quote.trim())].join("\n")});
  }
  function markEdited() {
    setConfirmed(false);
    setShape({pending_confirmation: true});
  }
  const authoredJudgments = [...(saved.settings?.judgment_check_ids || []), ...(judgment ? [judgment.editor_id] : [])];
  function addCheck(binding?: Pick<JudgmentBinding, "outline" | "part_id">, value?: JudgmentDraft) {
    const id = "check-" + crypto.randomUUID();
    setChecks(items => [...items, {check_id: id, label: value?.title || "", instruction: value?.rule || "", source_quote: value?.rule || ""}]);
    if (binding) setJudgment({ ...binding, editor_id: id });
    markEdited();
    requestAnimationFrame(() => document.getElementById("table-check-" + id)?.focus());
  }
  async function apply(fn: () => Promise<void>) {
    setMessage("");
    try { await fn(); } catch (reason) {
      setMessage(requirementError(reason, checks));
    }
  }
  function toggleColumn(checkId: string, column: string, on: boolean) {
    setFields(old => {
      const current = splitColumns(old[checkId] || "");
      return {...old, [checkId]: (on ? [...current.filter(item => item !== column), column] : current.filter(item => item !== column)).join("、")};
    });
    markEdited();
  }
  return <div className="space-y-5">
    {!locked && <>
      <section className="space-y-2" aria-label="要检查的表格">
        <h3 className="font-semibold">要检查的表格</h3>
        <p className="text-sm text-muted-foreground">先选好表格，下面就能直接从表头里勾选每项要看的列。</p>
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="outline" disabled={disabled} onClick={() => setTablePicker(true)}>{tableFile ? "换一份表格" : "从资料库选择表格"}</Button>
          <label className="text-sm">上传表格 <input type="file" aria-label="上传要检查的表格" accept={tableExtensions.join(",")}
            disabled={disabled} onChange={event => void uploadTable(event.target.files)} /></label>
        </div>
        {inspecting && <p role="status" className="text-sm">正在读取表头…</p>}
        {table && <p className="text-sm">已选：{table.name}{headers.length ? `（表头：${headers.join("、")}）` : "（没读到表头）"}</p>}
        {table && table.inspection.sheets.length > 1 && <label className="block text-sm">工作表
          <select className="ml-2 rounded border p-2" value={table.inspection.mapping.sheet} disabled={disabled || inspecting}
            onChange={event => void openTable(table.id, table.name, event.target.value, true)}>
            {table.inspection.sheets.map(sheet => <option key={sheet} value={sheet}>{sheet}</option>)}
          </select>
        </label>}
        {removedColumns.length > 0 && <p role="status" className="text-sm">已清除新表头中没有的列：{removedColumns.join("、")}。请重新选择。</p>}
        {tableError && <p role="alert" className="text-sm text-danger-fg">{tableError}</p>}
        <LibraryMaterialPicker open={tablePicker} onClose={() => setTablePicker(false)} extensions={tableExtensions} authoringBindableOnly
          onSelect={file => { setTablePicker(false); void openTable(file.file_id, file.original_name, undefined, true); }} />
      </section>
      <details><summary>查看原要求</summary><p className="mt-2 whitespace-pre-wrap text-sm">{text}</p></details>
      <fieldset className="space-y-3" disabled={disabled || inspecting} onChange={markEdited}>
        <legend className="font-semibold">一次查哪几行</legend>
        <label className="block">原要求说一次查哪几行？
          <select className="block rounded border p-2" value={originalGrouping}
            onChange={event => { setOriginalGrouping(event.target.value as GroupingAnswer | ""); setUseNewGrouping(false); setGroupingQuote(""); }}>
            <option value="">请对照原要求选择</option><option value="row">每行各给结论</option>
            <option value="group">同一编号的几行合给结论</option><option value="unspecified">原要求没有写</option>
          </select>
        </label>
        <select aria-label="一次查哪几行" className="rounded border p-2" value={grouping}
          onChange={event => { setGrouping(event.target.value as typeof grouping); setUseNewGrouping(false); setGroupingQuote(""); }}>
          <option value="">请选择</option><option value="row">每行各给结论</option><option value="group">同一编号的几行合给结论</option>
        </select>
        {grouping === "group" && <div className="flex gap-3">
          <label>编号列叫什么{headers.length ? <select aria-label="编号列" className="block rounded border p-2" value={groupKey}
            onChange={event => setGroupKey(event.target.value)}><option value="">请选择</option>
            {headers.map(header => <option key={header} value={header}>{header}</option>)}</select>
            : <Input value={groupKey} onChange={event => setGroupKey(event.target.value)} />}</label>
          <label>空编号怎么处理<select className="block rounded border p-2" value={continuation}
            onChange={event => setContinuation(event.target.value as typeof continuation)}>
            <option value="">请选择</option><option value="previous">接到上一组</option><option value="unconfirmed">留待核对</option>
          </select></label>
        </div>}
        {groupingConflict && <div className="space-y-2" role="group" aria-label="确认采用哪条行组规则">
          <p>原要求与本次选择不同。请确认采用哪条。</p>
          <Button variant="outline" onClick={() => {
            if (originalGrouping === "row" || originalGrouping === "group") setGrouping(originalGrouping);
            setUseNewGrouping(false); setGroupingQuote(""); markEdited();
          }}>按原要求</Button>
          <label className="flex gap-2"><input type="checkbox" checked={useNewGrouping}
            onChange={event => setUseNewGrouping(event.target.checked)}/>按本次选择，替换原要求中的行组规则</label>
          {useNewGrouping && <label>粘贴要替换的完整原句<Textarea value={groupingQuote}
            onChange={event => setGroupingQuote(event.target.value)} /></label>}
        </div>}
      </fieldset>
      {!saved.base && !checks.length && <fieldset className="space-y-3" disabled={disabled} aria-label="从工作说明提取检查项">
        <Textarea aria-label="检查要求原句" placeholder="可粘贴需整理的连续原话，留空则整理整份说明。" value={checkText}
          onChange={event => setCheckText(event.target.value)} />
        <Button variant="outline" onClick={() => void apply(async () => {
          const result = await action<{checks: Check[]}>("organize_checks", checkText ? {text: checkText} : {});
          if (result?.checks) { setChecks(result.checks); markEdited(); }
        })}>整理检查项</Button>
      </fieldset>}
      <fieldset className="space-y-3" disabled={disabled || inspecting} onChange={markEdited}>
        <legend className="font-semibold">查什么、看哪些列、凭什么</legend>
        {checks.map(check => <div key={check.check_id} className="space-y-2 rounded border p-3">
          <label>检查项名称<Input id={"table-check-" + check.check_id} value={check.label} onChange={event => edit(check.check_id, {label: event.target.value})}/></label>
          <label>{authoredJudgments.includes(check.check_id) ? "判断标准" : "对应的原句"}<Textarea rows={3} value={check.source_quote}
            onChange={event => editQuotes(check, event.target.value)}/></label>
          {check.supplemental_source_quotes?.map((quote, index, quotes) => <label key={index}>
            补充原句（清空可移除）<Textarea rows={2} value={quote} onChange={event => editQuotes(check,
              check.source_quote, quotes.map((original, position) => position === index ? event.target.value : original))}/>
          </label>)}
          {headers.length ? <fieldset className="space-y-1" aria-label={`${check.label || "这一项"}要看的列`}>
            <legend className="text-sm">要看的列</legend>
            <div className="flex flex-wrap gap-3">{headers.map(header => <label key={header} className="flex gap-1 text-sm">
              <input type="checkbox" checked={splitColumns(fields[check.check_id] || "").includes(header)}
                onChange={event => toggleColumn(check.check_id, header, event.target.checked)} />{header}</label>)}</div>
          </fieldset> : <label>要看的列（先选好表格可直接勾选；也可手填，用顿号分隔）<Input value={fields[check.check_id] || ""}
            onChange={event => setFields(old => ({...old, [check.check_id]: event.target.value}))}/></label>}
          <label className="flex gap-2"><input type="checkbox" checked={check.no_concern_basis_roles?.includes("reference_original") || false}
            onChange={event => edit(check.check_id, {no_concern_basis_roles: event.target.checked ? ["object_original", "reference_original"] : ["object_original"]})} />
            判为未见问题时也须查到参考原文</label>
          <Button variant="ghost" onClick={() => {
            setChecks(items => items.filter(item => item.check_id !== check.check_id)); markEdited();
          }}>移除这一项</Button>
        </div>)}
        <Button variant="outline" onClick={() => addCheck()}>手填一项</Button>
        {saved.file_ids.length > 0 && <p>沿用已选的 {saved.file_ids.length} 份参考资料。</p>}
        {saved.output_sample_count > 0 && <p>已保留 {saved.output_sample_count} 份结果示例。</p>}
        {judgment && <p role="status">请为新增检查项选好要看的列，再确认检查要求。</p>}
      </fieldset>
      <fieldset className="space-y-3" disabled={disabled || inspecting}>
        <legend className="font-semibold">结果怎么写</legend>
        <div className="grid grid-cols-2 gap-2" onChange={markEdited}>{labelCodes.map(key => <label key={key}>{words?.[key] || labels[key]}的用语
          <Input value={labels[key]} onChange={event => setLabels(old => ({...old, [key]: event.target.value}))} />
        </label>)}</div>
        <p className="text-sm">问题、需人工和未完成会列明，正常项计数。需要先计算的表格请提供已有数值，再确认本次可查的列。</p>
        <label className="flex gap-2"><input type="checkbox" checked={confirmed} onChange={event => {
          setConfirmed(event.target.checked); setShape({pending_confirmation: true});
        }}/>
          我已核对行组、检查项、依据和结果用语</label>
        <Button variant="outline" disabled={!checks.length || !confirmed || inspecting || Boolean(table && !headers.length)}
          onClick={() => void apply(async () => {
            const problem = requirementProblem({checks, fields, headers, text, grouping, originalGrouping, groupKey, continuation, authoredJudgments})
              || (groupingConflict && (!useNewGrouping || !groupingQuote.trim()) ? "原要求与本次选的“一次查哪几行”不同，请按原要求，或粘贴要替换的原句。" : "");
            if (problem || !policy) { setMessage(problem || "请在“一次查哪几行”里选一项。"); return; }
            const duplicate = table && columnsFor(policy).find(({matches}) => matches.length > 1);
            if (duplicate) { setMessage(`表头有多列叫“${duplicate.name}”。请区分列名后重新选择表格。`); return; }
            const confirmedChecks = checks.map(check => ({...check,
              supplemental_source_quotes: check.supplemental_source_quotes?.filter(quote => quote.trim())}));
            await action("save_requirements", {policy, checks: confirmedChecks, labels, file_ids: saved.file_ids, original_grouping: originalGrouping,
              ...(groupingConflict && useNewGrouping && {replace_grouping_quote: groupingQuote.trim()}),
              confirmed: true,
              ...(table && {table_selection: {file_id: table.id, sheet: table.inspection.mapping.sheet}}),
              ...(judgment && checks.some(check => check.check_id === judgment.editor_id) && {report_judgment: judgment})}, saved.base);
            setJudgment(undefined);
            setShape(undefined);
          })}>确认检查要求</Button>
      </fieldset>
    </>}
    {renderReport?.({ tableColumns: headers.map(key => ({ key, title: key })),
      addCheck: !locked && !judgment ? (outline, part_id, value) => addCheck({ outline, part_id }, value) : undefined })}
    {message && <p role="alert">{message}</p>}
    {saved.selected_rows?.primary && <p>已选原表第 {saved.selected_rows.primary.join("、")} 行。</p>}
    {savedPolicy && (locked || (saved.requirements_confirmed && !shape?.pending_confirmation)) && <>
      {!locked && !inspecting && !table && <p>请在上方选择要试跑的表格，或在下方粘贴一组原表内容。</p>}
      {!locked && ambiguousColumn && <p role="alert">请核对选定工作表里的“{ambiguousColumn.name}”列，确保该列名只出现一次。</p>}
      <SelectTable policy={savedPolicy} disabled={disabled || inspecting} action={action} preparedMapping={preparedMapping}
      showFilePicker={locked} base={saved.base} slot="primary" fileId={tableFile} sheet={table?.inspection.mapping.sheet || sampleSheet} onSelected={(ref, rows) => {
        onMaterial({id: ref.material_id, revision: ref.material_revision, label: `原表第 ${rows.join("、")} 行`});
      }}/></>}
  </div>;
}

export const tableWorkspaceUi: WorkspaceUi = {
  materialName: "行组",
  isInputSample: name => /\.(xlsx|xls|csv|tsv)$/i.test(name),
  noResult: "这次没有可查看的逐项结果。",
  markPlaceholder: "例：请核对这一项的原格，并说明为什么需要人工。",
  step: () => "materials",
  editableShape: () => undefined,
  savedShape: () => undefined,
  ready: (workspace, shape) => view(workspace)?.ready === true && !shape?.pending_confirmation,
  revision: workspace => view(workspace)?.base,
  revisionAction: "open_revision",
  cancelRevisionAction: "cancel_revision",
  configOwnsMaterial: true,
  configOwnsSwap: true,
  Configuration,
  Picker: ({open, onClose, onSelect, draft, action, slot}) => {
    const settings = view(draft?.workspace)?.settings;
    return <Dialog open={open} onOpenChange={value => { if (!value) onClose(); }}><DialogContent className="max-h-[85vh] max-w-4xl overflow-auto">
      <DialogTitle>选择另一组</DialogTitle>{settings && action && <SelectTable action={action} policy={settings.policy}
        slot={slot || "secondary"} disabled={false} fileId={view(draft?.workspace)?.selected_files?.primary}
        onSelected={(ref, rows) => {onSelect({id: ref.material_id, revision: ref.material_revision, label: `第 ${rows.join("、")} 行`}); onClose();}}/>}
    </DialogContent></Dialog>;
  },
  renderResult: preview => {
    const report = preview.workspace_result as CheckItemsReportValue | undefined;
    return report?.schema_version === "check_items/v1" ? <CheckItemsReport report={{...report, packet_presentation: preview.packet_presentation}} readOnly
      tableSource={{runId: preview.run_id, itemIndex: "current"}} inProgress={preview.status === "running"} />
      : null;
  },
  Comparison: ({comparison, views}) => {
    if (!comparison.groups.some(group => group.rows.length)) return <p>核对结果与上一次一致。</p>;
    const before = views[comparison.before_run_id]?.units || [];
    const after = views[comparison.after_run_id]?.units || [];
    return <ul>{comparison.groups.flatMap(group => group.rows).map((row, index) => <li key={index}>
      {row.before.map(id => before.find(unit => unit.unit_id === id)?.text).filter(Boolean).join("；")} → {row.after.map(id => after.find(unit => unit.unit_id === id)?.text).filter(Boolean).join("；")}
    </li>)}</ul>;
  },
};
