"use client";
import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { uploadFiles, inspectTableReview, previewTableReview, startTableReview, reuseTableReviewMapping, inspectCheckRunnerTrial, previewCheckRunnerTrial, type CheckRunnerTrialInspection, type CheckRunnerTrialPreview } from '@/lib/api';
import type { TableInspection, TableMapping, TablePreview, TableToolInput } from './table-review-types';
import { bindingColumn, bindingOption, toolBindingsValid } from './table-tool-bindings';
import { calculationFields, groupingSuggestion, matchCalculationColumns } from './table-review-preparation';

export function TableReviewPrepare({ skillId, versionId, canRun = true, generic = false, toolInputs = [], toolBindings, onPrepared, preselectedFileId, trial = false, restoredMapping, onInspected, onMappingChange }: { skillId: string; versionId: string; canRun?: boolean; generic?: boolean; toolInputs?: TableToolInput[]; toolBindings?: TableMapping['tool_inputs']; onMappingChange?: () => void; preselectedFileId?: string; trial?: boolean; restoredMapping?: TableMapping; onInspected?: (value: CheckRunnerTrialInspection) => void; onPrepared?: (value: { fileId: string; mapping: TableMapping; materialHash: string; mappingHash?: string; fileHash?: string } | null) => void }) {
  const router = useRouter();
  const [fileId, setFileId] = useState(preselectedFileId || '');
  const [inspection, setInspection] = useState<TableInspection | null>(null);
  const [mapping, setMapping] = useState<TableMapping | null>(null);
  const [preview, setPreview] = useState<TablePreview | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [priorRun, setPriorRun] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reused, setReused] = useState(false);
  const epoch = useRef(0);
  const scope = `${skillId}:${versionId}:${preselectedFileId || ''}`;
  const scopeRef = useRef(scope);
  if (scopeRef.current !== scope) { scopeRef.current = scope; epoch.current += 1; }
  const selectedTools = trial ? (inspection as CheckRunnerTrialInspection | null)?.tool_inputs || [] : inspection?.tool_inputs ?? toolInputs;
  toolInputs = selectedTools;
  async function inspect(payload: Parameters<typeof inspectTableReview>[0]) {
    const source = epoch.current;
    const result = await (trial ? inspectCheckRunnerTrial(payload) : inspectTableReview(payload));
    if (source !== epoch.current) throw new Error('stale');
    if (trial) onInspected?.(result as CheckRunnerTrialInspection);
    return result;
  }
  async function readPreview(payload: Parameters<typeof previewTableReview>[0]) {
    const source = epoch.current;
    const result = await (trial ? previewCheckRunnerTrial(payload) : previewTableReview(payload));
    if (source !== epoch.current) throw new Error('stale');
    return result;
  }
  useEffect(() => {
    const source = ++epoch.current;
    setFileId(preselectedFileId || ''); setInspection(null); setMapping(null); setPreview(null); setConfirmed(false); setReused(false);
    if (preselectedFileId) void action(async () => {
      const result = await inspect({skill_id:skillId, skill_version_id:versionId, file_id:preselectedFileId, ...(restoredMapping ? {sheet: restoredMapping.sheet} : {})});
      if(source !== epoch.current) return;
      setInspection(result);
      // The mapping a confirmed run used is shown as-is; showing it does not invalidate that run.
      if (restoredMapping) { setMapping(restoredMapping); setReused(true); } else edit(initialMapping(result), false);
    });
    return () => { epoch.current += 1; };
  }, [scope]);
  const identity = { skill_id: skillId, skill_version_id: versionId, file_id: fileId };
  const suggestion = generic && inspection && mapping ? groupingSuggestion(inspection, mapping) : null;
  const toolInputsValid = !generic || !mapping || toolBindingsValid(mapping, toolInputs);
  function initialMapping(result: TableInspection) {
    const value = generic && !trial ? matchCalculationColumns(result) : result.mapping;
    const definitions = result.tool_inputs ?? toolInputs;
    const bindings = trial ? toolBindings : result.tool_bindings_default ?? toolBindings;
    if (!generic || !definitions.length || !bindings) return value;
    return {...value, tool_inputs: Object.fromEntries(definitions.filter(d => bindings[d.tool]).map(d =>
      [d.tool, Object.fromEntries(d.inputs.filter(i => bindings[d.tool][i.key] && (trial || value.column_mapping[bindingColumn(bindings[d.tool][i.key])])).map(i => [i.key, bindings[d.tool][i.key]]))]))};
  }
  function edit(value: TableMapping, changed = true) { if (changed) onMappingChange?.(); setReused(false); setMapping(value); setPreview(null); setConfirmed(false); onPrepared?.(null); }
  async function action(fn: () => Promise<void>) {
    const source = epoch.current; setBusy(true); setError('');
    try { await fn(); } catch { if (source !== epoch.current) return; onPrepared?.(null); setPreview(null); setConfirmed(false); setError('操作未完成，请核对文件权限、列对应、发布版本及当前运行状态。'); }
    finally { if(source === epoch.current) setBusy(false); }
  }
  return <section className="space-y-4 rounded-md border border-border bg-card p-5" data-testid="table-review-prepare">
    <h2 className="font-semibold">{trial ? "确认列对应" : generic ? "表格逐对象审核" : "PPI处方表点评"}</h2>
    <p className="text-sm text-muted-foreground">{trial ? "选择样例，核对列对应和分组后试做。" : generic ? "上传CSV/XLSX，核对列对应，选择分组键列。最多60个对象，审核结果待人工核对。" : "上传 → 确认列对应 → 核对完整处方 → 运行。最多60张，串行初评，结论待药师审核。"}</p>
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    {trial && reused ? <p role="note" className="text-sm text-muted-foreground">已沿用最近一次试做的列对应、分组和平台能力列；改动后需重新预览并确认。</p> : null}
    {!trial && <label className="block">{generic ? "审核表" : "处方表"}（XLSX / CSV）<Input type="file" aria-label={generic ? "上传审核表" : "上传处方表"} accept=".xlsx,.csv" disabled={busy || !canRun}
      onChange={(event) => { const file = event.target.files?.[0]; if (!file) return;
        onPrepared?.(null); setInspection(null); setMapping(null); setFileId(''); setPreview(null); setConfirmed(false);
        void action(async () => { const source=epoch.current; const [id] = await uploadFiles([file]); if(source!==epoch.current)return; setFileId(id);
          const result = await inspect({ ...identity, file_id: id }); setInspection(result); edit(initialMapping(result), false); }); }} /></label>}
    {!trial && preselectedFileId && fileId === preselectedFileId && inspection?.file_name ? <p role="note" className="text-sm text-muted-foreground">已带入文件：{inspection.file_name}（重新选择可替换）</p> : null}
    {inspection && mapping ? <>
      <div className="grid gap-3 md:grid-cols-3">
        <label>工作表<select className="block w-full rounded-md border p-2" aria-label="工作表" value={mapping.sheet} disabled={busy || !canRun}
          onChange={(e) => { const sheet = e.target.value; onPrepared?.(null); setPreview(null); setConfirmed(false); setReused(false); void action(async () => {
            const result = await inspect({ ...identity, sheet }); setInspection(result); edit(initialMapping(result), false); }); }}>
          {inspection.sheets.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>表头行（逗号分隔）<Input aria-label="表头行" value={mapping.header_rows.join(',')} disabled={busy || !canRun}
          onChange={(e) => edit({ ...mapping, header_rows: e.target.value.split(',').map(Number) })} /></label>
        <label>数据起始行<Input aria-label="数据起始行" type="number" value={mapping.data_start_row} disabled={busy || !canRun}
          onChange={(e) => edit({ ...mapping, data_start_row: Number(e.target.value) })} /></label>
      </div>
      <p className="text-sm">{generic ? "列对应使用表头字段名；相同分组键归为一个审核对象，不选分组键时逐行审核。未勾选续行归组时，空分组键单独列为需人工。" : "自动对应须核对；处方号和药名必填。CSV须每行有处方号，同号连续药品行归为一张处方。"}</p>
      {generic ? <div className="space-y-2"><label>分组键列<select aria-label="分组键列" className="block w-full rounded-md border p-2" value={mapping.group_key_field || ''} disabled={busy || !canRun} onChange={e => edit({...mapping,group_key_field:e.target.value || null, group_continuation:e.target.value ? mapping.group_continuation : undefined})}><option value="">不分组，逐行审核</option>{Object.entries(inspection.fields).filter(([k])=>mapping.column_mapping[k]).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label className="flex gap-2"><input type="checkbox" checked={mapping.group_continuation === 'previous'} disabled={busy || !canRun || !mapping.group_key_field} onChange={e => edit({...mapping, group_continuation:e.target.checked ? 'previous' : undefined})} />分组列为空的行并入上一行所在组</label>
      </div> : null}
      {suggestion && mapping.group_key_field !== suggestion.field ? <div className="space-y-2 text-sm" role="note"><p>「{suggestion.label}」列有重复值（例如 {suggestion.value} 出现 {suggestion.count} 行）。如果同一编号的多行属于同一个审核对象，请按它分组；否则每行会被单独审核。</p><Button variant="outline" disabled={busy || !canRun} onClick={() => edit({...mapping, group_key_field: suggestion.field})}>按「{suggestion.label}」分组</Button></div> : null}
      <div className="grid gap-3 md:grid-cols-3">{Object.entries(inspection.fields).map(([key, label]) => <label key={key}>{label}{['prescription_id', 'medications.raw_name'].includes(key) ? ' *' : ''}
        <select className="block w-full rounded-md border p-2" aria-label={`列对应：${label}`} disabled={busy || !canRun} value={mapping.column_mapping[key] || ''}
          onChange={(e) => { const columns = { ...mapping.column_mapping }; if (e.target.value) columns[key] = e.target.value; else delete columns[key]; edit({ ...mapping, column_mapping: columns }); }}>
          <option value="">未提供</option>{inspection.columns.map((c) => <option key={c.column} value={c.column}>{c.column} · {c.label || '无表头'}</option>)}</select></label>)}</div>
      {generic && toolInputs.length ? <fieldset className="space-y-2"><legend>平台能力需要的列</legend>
        <div className="grid gap-3 md:grid-cols-3">{toolInputs.flatMap(tool => tool.inputs.map(input => <label key={`${tool.tool}:${input.key}`}>{tool.label} · {input.label}{input.required ? ' *' : ''}
          <select aria-label={`${tool.label} · ${input.label}`} className="block w-full rounded-md border p-2" disabled={busy || !canRun} value={bindingOption(mapping.tool_inputs?.[tool.tool]?.[input.key])}
            onChange={e => {const inputs = {...mapping.tool_inputs?.[tool.tool]}; if(e.target.value) { const extracted = Object.keys(inspection.fields).find(field => bindingOption({extract_from: field}) === e.target.value); inputs[input.key]=extracted ? {extract_from: extracted} : e.target.value; } else delete inputs[input.key]; edit({...mapping, tool_inputs:{...mapping.tool_inputs,[tool.tool]:inputs}});}}>
            <option value="">未提供</option>
            <optgroup label="直接取这一列的值">{Object.entries(inspection.fields).filter(([field]) => mapping.column_mapping[field]).map(([field,label]) => <option key={field} value={field}>{label}</option>)}</optgroup>
            <optgroup label="一格写了多个时，从这一列识别">{Object.entries(inspection.fields).filter(([field]) => mapping.column_mapping[field]).map(([field,label]) => <option key={`extract:${field}`} value={bindingOption({extract_from: field})}>从「{label}」里识别（一格多个）</option>)}</optgroup>
          </select></label>))}</div>
        {!toolInputsValid ? <p role="alert" className="text-sm">请核对平台能力的输入列：必填输入要选列，一次只能从同一列识别条目。</p> : null}
      </fieldset> : null}
      {generic && !trial ? <details><summary>可选：供药天数与每日剂量计算列对应</summary><p className="text-xs">仅按明确单位和固定频次计算，不判断业务合理性；输入缺失时保留计算缺口。</p><div className="grid gap-3 md:grid-cols-3">{Object.entries(calculationFields).map(([k,label])=><label key={k}>{label}<select aria-label={`计算列：${label}`} className="block w-full rounded-md border p-2" disabled={busy || !canRun} value={mapping.supply_days_mapping?.[k] || ''} onChange={e=>{const calc={...mapping.supply_days_mapping}; if(e.target.value) calc[k]=e.target.value; else delete calc[k]; edit({...mapping,supply_days_mapping:calc});}}><option value="">不提供</option>{Object.entries(inspection.fields).filter(([field])=>mapping.column_mapping[field]).map(([field,title])=><option key={field} value={field}>{title}</option>)}</select></label>)}</div></details> : null}
      <div className="flex flex-wrap items-end gap-2">{!trial && <><label>复用我之前运行的列对应<Input aria-label="之前的运行ID" value={priorRun} disabled={busy || !canRun} onChange={(e) => setPriorRun(e.target.value)} /></label>
        <Button variant="outline" disabled={busy || !canRun || !priorRun} onClick={() => void action(async () => edit(await reuseTableReviewMapping(priorRun)))}>复用列对应</Button></>}
        <Button disabled={busy || !canRun || !toolInputsValid} onClick={() => void action(async () => { onPrepared?.(null); setConfirmed(false); setPreview(await readPreview({ ...identity, mapping })); })}>{generic ? "预览审核对象" : "预览还原处方"}</Button></div>
    </> : null}
    {preview ? <>
      {generic ? <p>审核对象 {preview.counts.objects} 个 · 数据 {preview.counts.rows} 行 · 空分组键 {preview.counts.missing_group_keys} 个</p> : <p>处方 {preview.counts.prescriptions} 张 · 药品 {preview.counts.drug_lines} 行 · PPI {preview.counts.ppi_lines} 行（{preview.counts.ppi_prescriptions} 张） · 供药天数缺口 {preview.counts.supply_days_gaps} 行 · 结构阻断 {preview.counts.blocked_prescriptions} 张</p>}
      {!preview.ready ? <p role="alert">{trial ? "请核对数据行和列对应后重新预览。" : generic ? "须为1至60个审核对象且无结构阻断，请重新预览。" : "须为1至60张且无结构阻断，请修正列对应或原表后重新预览。"}</p> : null}
      {generic ? preview.samples.map((p,n)=><details key={n} className="rounded-md border p-3"><summary>{n+1}. 分组 {p.fields["分组键"] || "逐行"} · 原行 {p.rows.join(",")}</summary><pre className="whitespace-pre-wrap">{JSON.stringify(p.object_rows,null,2)}</pre>{p.gaps.map((g,i)=><p key={i}>缺口：{g.reason}</p>)}</details>) : preview.samples.map((p, n) => <details key={n} className="rounded-md border p-3"><summary>{n+1}. 处方 {p.fields.prescription_id} · 原行 {p.rows.join(',')} · {p.medications?.length || 0} 条药品</summary>
        <p>诊断：{p.fields.diagnoses || '未提供'} · 科室：{p.fields.department || '未提供'} · 医生工号：{p.fields.doctor_id || '未提供'}</p>
        {p.gaps.map((g, i) => <p key={i}>结构缺口：{g.reason}</p>)}
        {(p.medications || []).map((m) => <p key={m.row} className="text-sm">第{m.row}行：{m.fields.raw_name} {m.is_ppi ? '（PPI）' : ''} · {m.fields.specification} · 数量 {m.fields.quantity} · 剂量 {m.fields.dose} · {m.fields.frequency} · {m.fields.route} · 供药天数 {m.supply_days.days || `无法计算：${m.supply_days.reason}`} {m.supply_days.formula}</p>)}</details>)}
      <label className="flex gap-2"><input type="checkbox" checked={confirmed} disabled={busy || !canRun || !preview.ready || !toolInputsValid} onChange={(e) => {setConfirmed(e.target.checked); if(!e.target.checked) onPrepared?.(null);}} />{generic ? "我已核对列对应、分组键和完整审核对象" : "我已核对列对应、处方分组、完整药品和供药天数"}</label>
      <Button disabled={busy || !preview.ready || !confirmed || !canRun || !toolInputsValid} onClick={() => void action(async () => {
        if (!mapping) return; if (onPrepared) { onPrepared({fileId,mapping,materialHash:preview.material_hash, ...(trial ? {mappingHash:(preview as CheckRunnerTrialPreview).mapping_hash, fileHash:(preview as CheckRunnerTrialPreview).file_hash} : {})}); return; } const result = await startTableReview({ ...identity, mapping, material_hash: preview.material_hash }); router.push(`/skill-runs/${result.run_id}`);
      })}>{busy ? '正在处理…' : onPrepared ? '确认测试输入' : generic ? '开始审核' : '开始PPI点评'}</Button>
    </> : null}
  </section>;
}
