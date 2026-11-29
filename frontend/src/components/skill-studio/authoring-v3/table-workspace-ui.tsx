"use client";

import { useState } from "react";
import { CheckItemsReport, type CheckItemsReportValue } from "@/components/skill-run/CheckItemsReport";
import { TableReviewPrepare } from "@/components/skill-run/TableReviewPrepare";
import type { TableInputPolicy, TableInspection, TablePreview } from "@/components/skill-run/table-review-types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { ApiRequestError } from "@/lib/api";
import type { AuthoringWorkspace, WorkspaceMaterial, WorkspaceTarget } from "@/lib/api";
import type { WorkspaceConfigurationProps, WorkspaceUi } from "./workspace-ui";

const words = { issue: "有问题", manual_required: "需人工核对", no_concern: "未见问题", not_checked: "未完成" };
type Check = {check_id: string; label: string; instruction: string; source_quote: string;
  supplemental_source_quotes?: string[]; no_concern_basis_roles?: string[]; no_concern_requires_tools?: string[]};
type GroupingAnswer = "row" | "group" | "unspecified";
type Settings = {policy: TableInputPolicy; checks: Check[]; labels: typeof words; batch_report: {requirement: string};
  original_grouping?: GroupingAnswer; replace_grouping_quote?: string};
type TableWorkspace = {settings?: Settings; checks?: Check[]; check_text?: string; file_ids: string[];
  output_sample_count: number; ready: boolean; requirements_confirmed: boolean; base?: WorkspaceTarget; revision_text?: string;
  selected_rows?: Record<string, number[]>; selected_files?: Record<string, string>; input_sample_id?: string};
const view = (workspace?: AuthoringWorkspace) => workspace?.adapter_view as TableWorkspace | undefined;

function SelectTable({policy, action, disabled, base, slot, fileId, onSelected}: {
  policy: TableInputPolicy; action: WorkspaceConfigurationProps['action']; disabled: boolean;
  slot: "primary" | "secondary"; fileId?: string; base?: WorkspaceTarget;
  onSelected: (ref: WorkspaceMaterial, rows: number[]) => void;
}) {
  const columns = [...new Set([...Object.values(policy.check_fields).flat(), ...(policy.group_key_field ? [policy.group_key_field] : [])])];
  const [paste, setPaste] = useState("");
  const [oneObject, setOneObject] = useState(false);
  const [error, setError] = useState("");
  return <><TableReviewPrepare skillId="workspace" versionId={base?.version_id || "draft"} preselectedFileId={fileId}
    inputPolicy={policy} requiredGrouping={policy.grouping} canRun={!disabled}
    declaredColumns={columns.map(key => ({ key, label: key, required: true }))}
    workspaceSelection={{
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
    }} />
    <details><summary>粘贴一组原表内容</summary>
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
    </details></>;
}

function Configuration({draft, action, disabled, onMaterial, locked, shape, setShape}: WorkspaceConfigurationProps) {
  const saved = view(draft.workspace)!;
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
  const [labels, setLabels] = useState(saved.settings?.labels || words);
  const [requirement, setRequirement] = useState(saved.settings?.batch_report.requirement || "");
  const [confirmed, setConfirmed] = useState(saved.requirements_confirmed);
  const [discard, setDiscard] = useState(false);
  const [message, setMessage] = useState("");
  const text = saved.revision_text || draft.form.authoring_entry?.original_text || "";
  const [checkText, setCheckText] = useState(saved.check_text || "");
  const sampleFile = saved.selected_files?.primary || saved.input_sample_id;
  const savedPolicy = saved.settings?.policy;
  const groupingConflict = originalGrouping && originalGrouping !== "unspecified" && grouping && originalGrouping !== grouping;
  const policy = grouping && {grouping, ...(grouping === "group" && {group_key_field: groupKey.trim(),
    group_continuation: continuation || undefined}), check_fields: Object.fromEntries(checks.map(check => [
      check.check_id, (fields[check.check_id] || "").split(/[、,，]/).map(value => value.trim()).filter(Boolean)]))};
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
  async function apply(fn: () => Promise<void>) {
    setMessage("");
    try { await fn(); } catch (reason) {
      setMessage(reason instanceof ApiRequestError && reason.error_code === "workspace_table_check_quote_replaced"
        ? reason.message : "请核对原话、每项需要的列和分组要求，再确认。");
    }
  }
  return <div className="space-y-5">
    {!locked && <>
      <details><summary>查看原要求</summary><p className="mt-2 whitespace-pre-wrap text-sm">{text}</p></details>
      <fieldset className="space-y-3" disabled={disabled} onChange={markEdited}>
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
          <label>编号列叫什么<Input value={groupKey} onChange={event => setGroupKey(event.target.value)} /></label>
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
      <fieldset className="space-y-3" disabled={disabled} onChange={markEdited}>
        <legend className="font-semibold">查什么、看哪些列、凭什么</legend>
        {!saved.base && !checks.length && <>
          <Textarea aria-label="检查要求原句" placeholder="可粘贴需整理的连续原话，留空则整理整份说明。" value={checkText}
            onChange={event => setCheckText(event.target.value)} />
          <Button variant="outline" onClick={() => void apply(async () => {
            const result = await action<{checks: Check[]}>("organize_checks", checkText ? {text: checkText} : {});
            if (result?.checks) { setChecks(result.checks); markEdited(); }
          })}>整理检查项</Button>
        </>}
        {checks.map(check => <div key={check.check_id} className="space-y-2 rounded border p-3">
          <label>检查项名称<Input value={check.label} onChange={event => edit(check.check_id, {label: event.target.value})}/></label>
          <label>对应的原句<Textarea rows={3} value={check.source_quote}
            onChange={event => editQuotes(check, event.target.value)}/></label>
          {check.supplemental_source_quotes?.map((quote, index, quotes) => <label key={index}>
            补充原句（清空可移除）<Textarea rows={2} value={quote} onChange={event => editQuotes(check,
              check.source_quote, quotes.map((original, position) => position === index ? event.target.value : original))}/>
          </label>)}
          <label>要看的列（用顿号分隔）<Input value={fields[check.check_id] || ""}
            onChange={event => setFields(old => ({...old, [check.check_id]: event.target.value}))}/></label>
          <label className="flex gap-2"><input type="checkbox" checked={check.no_concern_basis_roles?.includes("reference_original") || false}
            onChange={event => edit(check.check_id, {no_concern_basis_roles: event.target.checked ? ["object_original", "reference_original"] : ["object_original"]})} />
            判为未见问题时也须查到参考原文</label>
          <Button variant="ghost" onClick={() => {
            setChecks(items => items.filter(item => item.check_id !== check.check_id)); markEdited();
          }}>移除这一项</Button>
        </div>)}
        <Button variant="outline" onClick={() => {
          setChecks(items => [...items, {check_id: "check-" + crypto.randomUUID(), label: "", instruction: "", source_quote: ""}]);
          markEdited();
        }}>手填一项</Button>
        {saved.file_ids.length > 0 && <p>沿用已选的 {saved.file_ids.length} 份参考资料。</p>}
        {saved.output_sample_count > 0 && <label className="flex gap-2"><input type="checkbox" checked={discard}
          onChange={event => setDiscard(event.target.checked)} />我确认本次不采用 {saved.output_sample_count} 份结果示例</label>}
      </fieldset>
      <fieldset className="space-y-3" disabled={disabled}>
        <legend className="font-semibold">结果怎么写</legend>
        <div className="grid grid-cols-2 gap-2" onChange={markEdited}>{Object.entries(words).map(([key, label]) => <label key={key}>{label}的用语
          <Input value={labels[key as keyof typeof words]} onChange={event => setLabels(old => ({...old, [key]: event.target.value}))} />
        </label>)}</div>
        <label>整表 Word 报告要求（留空使用标准汇总）<Textarea value={requirement}
          onChange={event => { setRequirement(event.target.value); markEdited(); }} /></label>
        <p className="text-sm">问题、需人工和未完成会列明，正常项计数。需要先计算的表格请提供已有数值，再确认本次可查的列。</p>
        <label className="flex gap-2"><input type="checkbox" checked={confirmed} onChange={event => {
          setConfirmed(event.target.checked); setShape({pending_confirmation: true});
        }}/>
          我已核对行组、检查项、依据和结果用语</label>
        <Button variant="outline" disabled={!policy || !originalGrouping || Boolean(groupingConflict && (!useNewGrouping || !groupingQuote.trim()))
          || !checks.length || !confirmed || Boolean(saved.output_sample_count && !discard)}
          onClick={() => void apply(async () => {
            const confirmedChecks = checks.map(check => ({...check,
              supplemental_source_quotes: check.supplemental_source_quotes?.filter(quote => quote.trim())}));
            await action("save_requirements", {policy, checks: confirmedChecks, labels, file_ids: saved.file_ids, original_grouping: originalGrouping,
              ...(groupingConflict && useNewGrouping && {replace_grouping_quote: groupingQuote.trim()}),
              batch_report: {requirement}, discard_output_samples: discard, confirmed: true}, saved.base);
            setShape(undefined);
          })}>确认检查要求</Button>
      </fieldset>
    </>}
    {message && <p role="alert">{message}</p>}
    {saved.selected_rows?.primary && <p>已选原表第 {saved.selected_rows.primary.join("、")} 行。</p>}
    {savedPolicy && (locked || (saved.requirements_confirmed && !shape?.pending_confirmation)) && <SelectTable policy={savedPolicy} disabled={disabled} action={action}
      base={saved.base} slot="primary" fileId={sampleFile} onSelected={(ref, rows) => {
        onMaterial({id: ref.material_id, revision: ref.material_revision, label: `原表第 ${rows.join("、")} 行`});
      }}/>}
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
  Result: ({preview}) => {
    const report = preview.workspace_result as CheckItemsReportValue | undefined;
    return report?.schema_version === "check_items/v1" ? <CheckItemsReport report={report} readOnly
      tableSource={{runId: preview.run_id, itemIndex: "current"}} inProgress={preview.status === "running"} />
      : <p>暂时没有可查看的逐项结果。</p>;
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
