"use client";
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { uploadFiles, inspectTableReview, previewTableReview, startTableReview, reuseTableReviewMapping } from '@/lib/api';
import type { TableInspection, TableMapping, TablePreview } from './table-review-types';

export function TableReviewPrepare({ skillId, versionId, canRun = true }: { skillId: string; versionId: string; canRun?: boolean }) {
  const router = useRouter();
  const [fileId, setFileId] = useState('');
  const [inspection, setInspection] = useState<TableInspection | null>(null);
  const [mapping, setMapping] = useState<TableMapping | null>(null);
  const [preview, setPreview] = useState<TablePreview | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [priorRun, setPriorRun] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const identity = { skill_id: skillId, skill_version_id: versionId, file_id: fileId };
  function edit(value: TableMapping) { setMapping(value); setPreview(null); setConfirmed(false); }
  async function action(fn: () => Promise<void>) {
    setBusy(true); setError('');
    try { await fn(); } catch { setPreview(null); setConfirmed(false); setError('操作未完成，请核对文件权限、列对应、发布版本及当前运行状态。'); }
    finally { setBusy(false); }
  }
  return <section className="space-y-4 rounded-md border border-border bg-card p-5" data-testid="table-review-prepare">
    <h2 className="font-semibold">PPI处方表点评</h2>
    <p className="text-sm text-muted-foreground">上传 → 确认列对应 → 核对完整处方 → 运行。最多60张，串行初评，结论待药师审核。</p>
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    <label className="block">处方表（XLSX / CSV）<Input type="file" aria-label="上传处方表" accept=".xlsx,.csv" disabled={busy || !canRun}
      onChange={(event) => { const file = event.target.files?.[0]; if (!file) return;
        setInspection(null); setMapping(null); setFileId(''); setPreview(null); setConfirmed(false);
        void action(async () => { const [id] = await uploadFiles([file]); setFileId(id);
          const result = await inspectTableReview({ ...identity, file_id: id }); setInspection(result); edit(result.mapping); }); }} /></label>
    {inspection && mapping ? <>
      <div className="grid gap-3 md:grid-cols-3">
        <label>工作表<select className="block w-full rounded-md border p-2" aria-label="工作表" value={mapping.sheet} disabled={busy}
          onChange={(e) => { const sheet = e.target.value; setPreview(null); setConfirmed(false); void action(async () => {
            const result = await inspectTableReview({ ...identity, sheet }); setInspection(result); edit(result.mapping); }); }}>
          {inspection.sheets.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label>表头行（逗号分隔）<Input aria-label="表头行" value={mapping.header_rows.join(',')} disabled={busy}
          onChange={(e) => edit({ ...mapping, header_rows: e.target.value.split(',').map(Number) })} /></label>
        <label>数据起始行<Input aria-label="数据起始行" type="number" value={mapping.data_start_row} disabled={busy}
          onChange={(e) => edit({ ...mapping, data_start_row: Number(e.target.value) })} /></label>
      </div>
      <p className="text-sm">自动对应须核对；处方号和药名必填。CSV须每行有处方号，同号连续药品行归为一张处方。</p>
      <div className="grid gap-3 md:grid-cols-3">{Object.entries(inspection.fields).map(([key, label]) => <label key={key}>{label}{['prescription_id', 'medications.raw_name'].includes(key) ? ' *' : ''}
        <select className="block w-full rounded-md border p-2" aria-label={`列对应：${label}`} disabled={busy} value={mapping.column_mapping[key] || ''}
          onChange={(e) => { const columns = { ...mapping.column_mapping }; if (e.target.value) columns[key] = e.target.value; else delete columns[key]; edit({ ...mapping, column_mapping: columns }); }}>
          <option value="">未提供</option>{inspection.columns.map((c) => <option key={c.column} value={c.column}>{c.column} · {c.label || '无表头'}</option>)}</select></label>)}</div>
      <div className="flex flex-wrap items-end gap-2"><label>复用我之前运行的列对应<Input aria-label="之前的运行ID" value={priorRun} disabled={busy} onChange={(e) => setPriorRun(e.target.value)} /></label>
        <Button variant="outline" disabled={busy || !priorRun} onClick={() => void action(async () => edit(await reuseTableReviewMapping(priorRun)))}>复用列对应</Button>
        <Button disabled={busy} onClick={() => void action(async () => { setConfirmed(false); setPreview(await previewTableReview({ ...identity, mapping })); })}>预览还原处方</Button></div>
    </> : null}
    {preview ? <>
      <p>处方 {preview.counts.prescriptions} 张 · 药品 {preview.counts.drug_lines} 行 · PPI {preview.counts.ppi_lines} 行（{preview.counts.ppi_prescriptions} 张） · 供药天数缺口 {preview.counts.supply_days_gaps} 行 · 结构阻断 {preview.counts.blocked_prescriptions} 张</p>
      {!preview.ready ? <p role="alert">须为1至60张且无结构阻断，请修正列对应或原表后重新预览。</p> : null}
      {preview.samples.map((p, n) => <details key={n} className="rounded-md border p-3"><summary>{n+1}. 处方 {p.fields.prescription_id} · 原行 {p.rows.join(',')} · {p.medications.length} 条药品</summary>
        <p>诊断：{p.fields.diagnoses || '未提供'} · 科室：{p.fields.department || '未提供'} · 医生工号：{p.fields.doctor_id || '未提供'}</p>
        {p.gaps.map((g, i) => <p key={i}>结构缺口：{g.reason}</p>)}
        {p.medications.map((m) => <p key={m.row} className="text-sm">第{m.row}行：{m.fields.raw_name} {m.is_ppi ? '（PPI）' : ''} · {m.fields.specification} · 数量 {m.fields.quantity} · 剂量 {m.fields.dose} · {m.fields.frequency} · {m.fields.route} · 供药天数 {m.supply_days.days || `无法计算：${m.supply_days.reason}`} {m.supply_days.formula}</p>)}</details>)}
      <label className="flex gap-2"><input type="checkbox" checked={confirmed} disabled={busy || !preview.ready} onChange={(e) => setConfirmed(e.target.checked)} />我已核对列对应、处方分组、完整药品和供药天数</label>
      <Button disabled={busy || !preview.ready || !confirmed || !canRun} onClick={() => void action(async () => {
        if (!mapping) return; const result = await startTableReview({ ...identity, mapping, material_hash: preview.material_hash }); router.push(`/skill-runs/${result.run_id}`);
      })}>{busy ? '正在处理…' : '开始PPI点评'}</Button>
    </> : null}
  </section>;
}
