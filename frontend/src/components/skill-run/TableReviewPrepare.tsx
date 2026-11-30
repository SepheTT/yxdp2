"use client";
import { useLayoutEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { LibraryMaterialPicker } from '@/components/skill-editor/LibraryMaterialPicker';
import { BATCH_OBJECT_MAX, uploadCaseFiles, inspectTableReview, previewTableReview, startTableReview, inspectCheckRunnerTrial, previewCheckRunnerTrial, type CheckRunnerTrialInspection, type CheckRunnerTrialPreview, type SkillTableColumn } from '@/lib/api';
import type { TableInputPolicy, TableInspection, TableMapping, TablePreview, TableToolInput } from './table-review-types';
import { bindingColumn, bindingOption, toolBindingsValid } from './table-tool-bindings';
import { tablePreparationError } from './table-review-errors';
import { calculationFields, groupingSuggestion, matchCalculationColumns } from './table-review-preparation';

export function tableTemplateHelp(declaredColumns: SkillTableColumn[]) {
  const template = declaredColumns.length ? "data:text/csv;charset=utf-8," + encodeURIComponent(
    "\uFEFF" + declaredColumns.map(({ label }) => '"' + (/^\s*[=+@-]/.test(label) ? "'" : "") + label.replace(/"/g, '""') + '"').join(",") + "\r\n"
  ) : undefined;
  return template ? <div className="space-y-1 text-sm">
      <p>表格第一行请填写列名。{declaredColumns.map(column => column.label + (column.required ? "（必需）" : "（选填）")).join("、")}</p>
      <a className="text-primary underline underline-offset-2" href={template} download="表格模板.csv">下载空白表格模板</a>
    </div> : <p className="text-sm text-muted-foreground">这个能力还没有提供表格模板或必需列说明。</p>;
}

type ObjectSelection = { fileId: string; mapping: TableMapping; materialHash: string; rows: number[] };
type WorkspaceSelection = {
  inspect: (fileId: string, sheet?: string) => Promise<TableInspection>;
  preview: (fileId: string, mapping: TableMapping) => Promise<TablePreview>;
  select: (value: ObjectSelection) => Promise<void>;
  // The whole previewed table is one trial; there is no per-group choice.
  wholeTable?: boolean;
  allowLibrary?: boolean;
  preparedMapping?: TableMapping;
};

export function TableReviewPrepare({ skillId, versionId, canRun = true, toolInputs = [], toolBindings, onPrepared, preselectedFileId, preselectedSheet, trial = false, restoredMapping, onInspected, onMappingChange, preparationOnly = false, requiredGrouping, declaredColumns = [], inputPolicy, workspaceSelection, allowLibrary = false }: { allowLibrary?: boolean; declaredColumns?: SkillTableColumn[]; requiredGrouping?: "row" | "group" | null; skillId: string; versionId: string; canRun?: boolean; preparationOnly?: boolean; generic?: boolean; toolInputs?: TableToolInput[]; toolBindings?: TableMapping['tool_inputs']; onMappingChange?: () => void; preselectedFileId?: string; preselectedSheet?: string; trial?: boolean; restoredMapping?: TableMapping; onInspected?: (value: CheckRunnerTrialInspection) => void; onPrepared?: (value: { fileId: string; mapping: TableMapping; materialHash: string; mappingHash?: string; fileHash?: string; libraryFileName?: string } | null, replacedFileId?: string) => void; inputPolicy?: TableInputPolicy; workspaceSelection?: WorkspaceSelection }) {
  const router = useRouter();
  const [fileId, setFileId] = useState(preselectedFileId || '');
  const [inspection, setInspection] = useState<TableInspection | null>(null);
  const [mapping, setMapping] = useState<TableMapping | null>(null);
  const [preview, setPreview] = useState<TablePreview | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reused, setReused] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [libraryName, setLibraryName] = useState('');
  const extensions = inputPolicy ? ['.xlsx', '.csv', '.tsv'] : ['.xlsx', '.csv'];
  const epoch = useRef(0);
  const preparedMapping = workspaceSelection?.preparedMapping;
  const scope = JSON.stringify([skillId, versionId, preselectedFileId, preselectedSheet, preparedMapping]);
  const scopeRef = useRef(scope);
  if (scopeRef.current !== scope) { scopeRef.current = scope; epoch.current += 1; }
  const selectedTools = trial ? (inspection as CheckRunnerTrialInspection | null)?.tool_inputs || [] : inspection?.tool_inputs ?? toolInputs;
  toolInputs = selectedTools;
  async function inspect(payload: Parameters<typeof inspectTableReview>[0]) {
    const source = epoch.current;
    const result = await (workspaceSelection ? workspaceSelection.inspect(payload.file_id, payload.sheet)
      : trial ? inspectCheckRunnerTrial(payload) : inspectTableReview(payload));
    if (source !== epoch.current) throw new Error('stale');
    if (trial) onInspected?.(result as CheckRunnerTrialInspection);
    return result;
  }
  async function readPreview(payload: Parameters<typeof previewTableReview>[0]) {
    const source = epoch.current;
    const result = await (workspaceSelection ? workspaceSelection.preview(payload.file_id, payload.mapping)
      : trial ? previewCheckRunnerTrial(payload) : previewTableReview(payload));
    if (source !== epoch.current) throw new Error('stale');
    return result;
  }
  // Initialise the scope before the file picker becomes interactive. An early upload
  // must not be invalidated by a later mount effect and left permanently busy.
  useLayoutEffect(() => {
    const source = ++epoch.current;
    if (preparationOnly) onPrepared?.(null);
    setFileId(preselectedFileId || ''); setInspection(null); setMapping(null); setPreview(null); setConfirmed(false); setReused(false);
    setLibraryOpen(false); setLibraryName('');
    if (preselectedFileId && preparedMapping) {
      setMapping(preparedMapping);
      void action(async () => setPreview(await readPreview({
        skill_id: skillId, skill_version_id: versionId, file_id: preselectedFileId, mapping: preparedMapping,
      })));
      return () => { epoch.current += 1; };
    }
    if (preselectedFileId) void action(async () => {
      const sheet = restoredMapping?.sheet || preselectedSheet;
      const result = await inspect({skill_id:skillId, skill_version_id:versionId, file_id:preselectedFileId, ...(sheet && {sheet})});
      if(source !== epoch.current) return;
      setInspection(result);
      // The mapping a confirmed run used is shown as-is; showing it does not invalidate that run.
      if (restoredMapping) { setMapping(requiredGrouping === 'row' ? {...restoredMapping, group_key_field:null,group_continuation:undefined} : restoredMapping); setReused(true); } else initializeMapping(result);
    });
    return () => { epoch.current += 1; };
  }, [scope]);
  const identity = { skill_id: skillId, skill_version_id: versionId, file_id: fileId };
  const suggestion = !inputPolicy && inspection && mapping ? groupingSuggestion(inspection, mapping) : null;
  const fields = inputPolicy ? Object.fromEntries(declaredColumns.map(column => [column.key || column.label, column.label])) : inspection?.fields || {};
  const toolInputsValid = !mapping || toolBindingsValid(mapping, toolInputs);
  const groupingValid = !mapping || (inputPolicy ? declaredColumns.every(column => !column.required || mapping.column_mapping[column.key || column.label])
    : !requiredGrouping || (requiredGrouping === 'row' ? !mapping.group_key_field : !!mapping.group_key_field));
  function initialMapping(result: TableInspection) {
    const value = inputPolicy ? {...result.mapping, column_mapping: {}, group_key_field: inputPolicy.group_key_field,
      group_continuation: inputPolicy.group_continuation} : !trial ? matchCalculationColumns(result) : result.mapping;
    const definitions = result.tool_inputs ?? toolInputs;
    const bindings = trial ? toolBindings : result.tool_bindings_default ?? toolBindings;
    if (!definitions.length || !bindings) return value;
    return {...value, tool_inputs: Object.fromEntries(definitions.filter(d => bindings[d.tool]).map(d =>
      [d.tool, Object.fromEntries(d.inputs.filter(i => bindings[d.tool][i.key] && (trial || value.column_mapping[bindingColumn(bindings[d.tool][i.key])])).map(i => [i.key, bindings[d.tool][i.key]]))]))};
  }
  function initializeMapping(result: TableInspection) {
    const value = initialMapping(result);
    edit(requiredGrouping === 'row' ? {...value, group_key_field: undefined, group_continuation: undefined} : value, false);
  }
  function edit(value: TableMapping, changed = true) { if (changed) onMappingChange?.(); setReused(false); setMapping(value); setPreview(null); setConfirmed(false); onPrepared?.(null); }
  async function action(fn: () => Promise<void>) {
    const source = epoch.current; setBusy(true); setError('');
    try { await fn(); } catch (reason) { if (source !== epoch.current) return; onPrepared?.(null); setPreview(null); setConfirmed(false); setError(tablePreparationError(reason)); }
    finally { if(source === epoch.current) setBusy(false); }
  }
  function resetFile() {
    onPrepared?.(null, fileId); setInspection(null); setMapping(null); setFileId(''); setPreview(null); setConfirmed(false); setReused(false);
    setLibraryName('');
  }
  async function inspectFile(id: string, name = '') {
    setFileId(id);
    const result = await inspect({ ...identity, file_id: id });
    setInspection(result);
    initializeMapping(result);
    setLibraryName(name);
  }
  const hasTemplate = declaredColumns.length > 0;
  return <section className="space-y-4 rounded-md border border-border bg-card p-5" data-testid="table-review-prepare">
    <h2 className="font-semibold">{preparedMapping ? "选择试跑的行" : trial ? "确认列对应" : preparationOnly ? "选择文件并确认列对应" : "表格逐对象审核"}</h2>
    {preparedMapping ? <p className="text-sm text-muted-foreground">使用上面选好的表格和列，选择一条记录或一组同行试跑。</p>
      : <p className="text-sm text-muted-foreground">{trial || workspaceSelection?.allowLibrary ? "选好表格后，核对列对应和分组。" : `${allowLibrary ? '选择表格后' : '上传CSV/XLSX'}，确认每一列的内容，再选择每行查一份或按同一编号合并多行。一次最多检查 ${BATCH_OBJECT_MAX} 份。`}</p>}
    {!trial && !preparedMapping ? tableTemplateHelp(declaredColumns) : null}
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    {preparedMapping && busy && <p role="status">正在读取可试跑的行…</p>}
    {preparedMapping && error && <Button variant="outline" disabled={busy || !canRun}
      onClick={() => void action(async () => setPreview(await readPreview({...identity, mapping: preparedMapping})))}>
      重新读取表格
    </Button>}
    {trial && reused ? <p role="note" className="text-sm text-muted-foreground">已沿用最近一次试做的列对应、分组和平台能力列；改动后需重新预览并确认。</p> : null}
    {!trial && reused ? <p role="note" className="text-sm text-muted-foreground">已带入上次运行的设置，可直接预览，也可修改</p> : null}
    {!preparedMapping && (workspaceSelection?.allowLibrary ?? allowLibrary) && <>
      <Button type="button" variant="outline" disabled={busy || !canRun} onClick={() => setLibraryOpen(true)}>从资料库选择表格</Button>
      <LibraryMaterialPicker open={libraryOpen} onClose={() => setLibraryOpen(false)} extensions={extensions} authoringBindableOnly
        onSelect={file => { resetFile(); void action(() => inspectFile(file.file_id, file.original_name)); }} />
      {libraryName && <p className="text-sm">已选：{libraryName}</p>}
    </>}
    {!trial && !preparedMapping && <label className="block">审核表<Input type="file" aria-label={"上传审核表"} accept={extensions.join(",")} disabled={busy || !canRun}
      onChange={(event) => { const file = event.target.files?.[0]; if (!file) return;
        resetFile();
        if (!extensions.some(ext => file.name.toLowerCase().endsWith(ext))) {
          setError(inputPolicy ? '请上传 XLSX、CSV 或 TSV 文件。' : '请上传 XLSX 或 CSV 文件。'); return;
        }
        void action(async () => {
          const source = epoch.current;
          const [id] = await uploadCaseFiles([file]);
          if (source === epoch.current) await inspectFile(id);
        }); }} /></label>}
    {!trial && preselectedFileId && fileId === preselectedFileId && inspection?.file_name ? <p role="note" className="text-sm text-muted-foreground">已带入文件：{inspection.file_name}（重新选择可替换）</p> : null}
    {inspection && mapping ? <>
      <div className="grid gap-3 md:grid-cols-3">
        <label>工作表<select className="block w-full rounded-md border p-2" aria-label="工作表" value={mapping.sheet} disabled={busy || !canRun}
          onChange={(e) => { const sheet = e.target.value; onPrepared?.(null); setPreview(null); setConfirmed(false); setReused(false); void action(async () => {
            const result = await inspect({ ...identity, sheet }); setInspection(result); initializeMapping(result); }); }}>
          {inspection.sheets.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>表头行（逗号分隔）<Input aria-label="表头行" value={mapping.header_rows.join(',')} disabled={busy || !canRun}
          onChange={(e) => edit({ ...mapping, header_rows: e.target.value.split(',').map(Number) })} /></label>
        <label>数据起始行<Input aria-label="数据起始行" type="number" value={mapping.data_start_row} disabled={busy || !canRun}
          onChange={(e) => edit({ ...mapping, data_start_row: Number(e.target.value) })} /></label>
      </div>
      {inputPolicy ? <p className="text-sm">{inputPolicy.grouping === 'row' ? '每行各给结论。'
        : `按「${inputPolicy.group_key_field}」合组。${inputPolicy.group_continuation === 'previous' ? '空编号的行接到上一组。' : '空编号的行留待核对。'}`}</p> : <>
      <p className="text-sm">如果同一份材料占多行，请选写着共同编号的那一列。</p>
      {<div className="space-y-2"><label>用于合并的编号列<select aria-label="用于合并的编号列" className="block w-full rounded-md border p-2" value={mapping.group_key_field || ''} disabled={busy || !canRun || requiredGrouping === 'row'} onChange={e => edit({...mapping,group_key_field:e.target.value || null, group_continuation:e.target.value ? mapping.group_continuation : undefined})}><option value="">不分组，逐行审核</option>{Object.entries(inspection.fields).filter(([k])=>mapping.column_mapping[k]).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label className="flex gap-2"><input type="checkbox" checked={mapping.group_continuation === 'previous'} disabled={busy || !canRun || !mapping.group_key_field} onChange={e => edit({...mapping, group_continuation:e.target.checked ? 'previous' : undefined})} />编号为空的行接在上一条有编号的材料后</label>
      </div>}</>}
      {suggestion && requiredGrouping !== 'row' ? <div className="space-y-2 text-sm" role="note"><p>{suggestion.continuation
        ? `「${suggestion.label}」列有空着的行接在有值的行下面（例如 ${suggestion.value} 连同下面空着的共 ${suggestion.count} 行），像是一个审核对象分几行写。如果是，请按它分组，空着的行并入上一行所在的组；否则每行会被单独审核。`
        : `「${suggestion.label}」列相同的值都连在一起（例如 ${suggestion.value} 连续 ${suggestion.count} 行）。如果同一编号的多行属于同一个审核对象，请按它分组；否则每行会被单独审核。`}</p>
        <Button type="button" variant="outline" disabled={busy || !canRun} onClick={() => edit({...mapping, group_key_field: suggestion.field, ...(suggestion.continuation ? {group_continuation: 'previous' as const} : {})})}>按「{suggestion.label}」分组</Button></div> : null}
      <div className="grid gap-3 md:grid-cols-3">{Object.entries(fields).map(([key, label]) => <label key={key}>{label}{declaredColumns.some(column => (column.key || column.label) === key && column.required) ? ' *' : ''}
        <select className="block w-full rounded-md border p-2" aria-label={`列对应：${label}`} disabled={busy || !canRun} value={mapping.column_mapping[key] || ''}
          onChange={(e) => { const columns = { ...mapping.column_mapping }; if (e.target.value) columns[key] = e.target.value; else delete columns[key]; edit({ ...mapping, column_mapping: columns }); }}>
          <option value="">未提供</option>{inspection.columns.map((c) => <option key={c.column} value={c.column}>{c.column} · {c.label || '无表头'}</option>)}</select></label>)}</div>
      {toolInputs.length ? <fieldset className="space-y-2"><legend>平台能力需要的列</legend>
        <div className="grid gap-3 md:grid-cols-3">{toolInputs.flatMap(tool => tool.inputs.map(input => <label key={`${tool.tool}:${input.key}`}>{tool.label} · {input.label}{input.required ? ' *' : ''}
          <select aria-label={`${tool.label} · ${input.label}`} className="block w-full rounded-md border p-2" disabled={busy || !canRun} value={bindingOption(mapping.tool_inputs?.[tool.tool]?.[input.key])}
            onChange={e => {const inputs = {...mapping.tool_inputs?.[tool.tool]}; if(e.target.value) { const extracted = Object.keys(inspection.fields).find(field => bindingOption({extract_from: field}) === e.target.value); inputs[input.key]=extracted ? {extract_from: extracted} : e.target.value; } else delete inputs[input.key]; edit({...mapping, tool_inputs:{...mapping.tool_inputs,[tool.tool]:inputs}});}}>
            <option value="">未提供</option>
            <optgroup label="直接取这一列的值">{Object.entries(inspection.fields).filter(([field]) => mapping.column_mapping[field]).map(([field,label]) => <option key={field} value={field}>{label}</option>)}</optgroup>
            <optgroup label="一格写了多个时，从这一列识别">{Object.entries(inspection.fields).filter(([field]) => mapping.column_mapping[field]).map(([field,label]) => <option key={`extract:${field}`} value={bindingOption({extract_from: field})}>从「{label}」里识别（一格多个）</option>)}</optgroup>
          </select></label>))}</div>
        {!toolInputsValid ? <p role="alert" className="text-sm">请核对平台能力的输入列：必填输入要选列，一次只能从同一列识别条目。</p> : null}
      </fieldset> : null}
      {!trial && !inputPolicy ? <details><summary>可选：供药天数与每日剂量计算列对应</summary><p className="text-xs">仅按明确单位和固定频次计算，不判断业务合理性；输入缺失时保留计算缺口。</p><div className="grid gap-3 md:grid-cols-3">{Object.entries(calculationFields).map(([k,label])=><label key={k}>{label}<select aria-label={`计算列：${label}`} className="block w-full rounded-md border p-2" disabled={busy || !canRun} value={mapping.supply_days_mapping?.[k] || ''} onChange={e=>{const calc={...mapping.supply_days_mapping}; if(e.target.value) calc[k]=e.target.value; else delete calc[k]; edit({...mapping,supply_days_mapping:calc});}}><option value="">不提供</option>{Object.entries(inspection.fields).filter(([field])=>mapping.column_mapping[field]).map(([field,title])=><option key={field} value={field}>{title}</option>)}</select></label>)}</div></details> : null}
      {requiredGrouping && <p className="text-sm">{requiredGrouping === 'row' ? '本流程每行一份，不合并多行。' : '本流程按同一编号合并多行，请选择用于合并的编号列。'}</p>}
      {!groupingValid && <p role="alert" className="text-sm">请先选择用于合并的编号列，再预览。</p>}
      <div className="flex flex-wrap items-end gap-2">
        <Button type="button" disabled={busy || !canRun || !toolInputsValid || !groupingValid} onClick={() => void action(async () => { onPrepared?.(null); setConfirmed(false); setPreview(await readPreview({ ...identity, mapping })); })}>{"预览审核对象"}</Button></div>
    </> : null}
    {preview ? <>
      {<p>审核对象 {preview.counts.objects} 个 · 数据 {preview.counts.rows} 行 · 缺编号 {preview.counts.missing_group_keys} 行</p>}
      {!trial && !preparedMapping && <p role="note" className="text-sm text-warning-fg">{hasTemplate ? '表格结构已核对，请对照前面的列说明检查信息是否齐全。' : preview.input_completeness_notice || '本技能未声明必要列，尚未核对所需信息是否齐全。请按技能要求核对原表。'}</p>}
      {preparedMapping && (!preview.samples.length || preview.samples.every(sample => sample.group_unknown)) && <p role="alert">当前工作表没有可试跑的行，请核对数据和编号列。</p>}
      {!preview.ready ? <p role="alert">{trial ? "请核对数据行和列对应后重新预览。" : `须为1至${BATCH_OBJECT_MAX}个审核对象且无结构阻断，请重新预览。`}</p> : null}
      {preview.samples.map((p,n)=>{
        const selectGroup = workspaceSelection && !workspaceSelection.wholeTable && mapping && <Button type="button" variant="outline"
          disabled={busy || !canRun || p.group_unknown}
          onClick={() => void action(() => workspaceSelection.select({fileId, mapping, materialHash: preview.material_hash, rows: p.rows}))}>选这组试跑</Button>;
        return <div key={n} className="rounded-md border p-3">
        <details><summary>{n+1}. 分组 {p.fields["分组键"] || "逐行"} · 原行 {p.rows.join(",")}</summary>
        {(p.object_rows || []).map(row => <table key={row.row} aria-label={`原行 ${row.row}`} className="mt-3 w-full text-sm"><caption className="text-left">原行 {row.row}</caption><tbody>
          {Object.entries(row.fields).map(([label, value]) => <tr key={label}><th scope="row" className="w-40 p-2 text-left font-medium">{label}</th><td className="whitespace-pre-wrap break-words p-2">{value || '未填写'}</td></tr>)}
        </tbody></table>)}
        {p.gaps.map((g,i)=><p key={i}>{g.coordinate ? `${g.coordinate} 的公式值未核对` : '部分信息缺失，请核对原表。'}</p>)}
        {!preparedMapping && selectGroup}
        </details>
        {preparedMapping && selectGroup}
      </div>;})}
      {preview.notice ? <p role="alert" className="text-sm">{preview.notice}</p> : null}
      {workspaceSelection?.wholeTable && mapping && <Button type="button" variant="outline" disabled={busy || !canRun || !preview.ready}
        onClick={() => void action(() => workspaceSelection.select({fileId, mapping, materialHash: preview.material_hash,
          rows: preview.samples.flatMap(sample => sample.rows)}))}>用这份表试跑</Button>}
      {!workspaceSelection && <label className="flex gap-2"><input type="checkbox" checked={confirmed} disabled={busy || !canRun || !preview.ready || !toolInputsValid} onChange={(e) => {setConfirmed(e.target.checked); if(!e.target.checked) onPrepared?.(null); if (preparationOnly && e.target.checked && mapping) onPrepared?.({fileId, mapping, materialHash: preview.material_hash, libraryFileName: libraryName});}} />{"我已核对列对应、合并方式和每份材料"}</label>}
      {!workspaceSelection && !preparationOnly && <Button type="button" disabled={busy || !preview.ready || !confirmed || !canRun || !toolInputsValid} onClick={() => void action(async () => {
        if (!mapping) return; if (onPrepared) { onPrepared({fileId,mapping,materialHash:preview.material_hash, ...(trial ? {mappingHash:(preview as CheckRunnerTrialPreview).mapping_hash, fileHash:(preview as CheckRunnerTrialPreview).file_hash} : {})}); return; } const result = await startTableReview({ ...identity, mapping, material_hash: preview.material_hash }); router.push(`/skill-runs/${result.run_id}`);
      })}>{busy ? '正在处理…' : onPrepared ? '确认测试输入' : '开始审核'}</Button>}
    </> : null}
  </section>;
}
