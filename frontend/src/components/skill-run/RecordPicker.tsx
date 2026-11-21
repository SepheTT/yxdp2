"use client";

import { Files } from "lucide-react";
import { Fragment, useEffect, useMemo, useState } from "react";
import { BATCH_OBJECT_MAX, listRunnableEncounters, type EncounterRunFilters, type PatientRecordEncounter } from "@/lib/api";
import { EMPTY_HIS_MESSAGE, encounterLocationDisplay, patientRecordDisplay, patientRecordNotReadyReason } from "@/lib/patient-records";
import { ENCOUNTER_PAGE_SIZE as PAGE_SIZE, useEncounterPage } from "@/components/patient-records/useEncounterPage";
import { RecordVersionChoices } from "@/components/patient-records/RecordVersionChoices";
import { encounterDate } from "@/lib/encounter-date";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { localTime } from "@/lib/local-time";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { BatchResource } from "./batch-check-types";

export type SelectedRecord = BatchResource & { record: PatientRecordEncounter; runReady?: boolean; versionSequence?: number; versionVisitDate?: string | null };
export function selectedRecord(record: PatientRecordEncounter, versionId = record.default_readable_version_id): SelectedRecord | null {
  return versionId && record.default_run_ready ? { encounter_id: record.encounter_id, version_id: versionId, record, runReady: true } : null;
}
function selectedVisitDate(record: PatientRecordEncounter, selected?: SelectedRecord): string {
  const defaultDate = !selected || selected.version_id === record.default_readable_version_id ? record.default_visit_date : null;
  return encounterDate(record.encounter_time?.trim() || selected?.versionVisitDate || defaultDate);
}
const selectClass = "h-10 rounded-md border border-input bg-background px-3 text-sm";

export function RecordPicker({ open, onOpenChange, skillId, value, onConfirm, max = BATCH_OBJECT_MAX }: {
  open: boolean; onOpenChange: (open: boolean) => void; skillId: string; value: SelectedRecord[];
  onConfirm: (records: SelectedRecord[]) => void; max?: number;
}) {
  const single = max === 1;
  const [draft, setDraft] = useState(value);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [q, setQ] = useState("");
  const [location, setLocation] = useState("");
  const [period, setPeriod] = useState("all");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [ready, setReady] = useState(true);
  const [ran, setRan] = useState("");
  const [page, setPage] = useState(0);
  const [versionRecord, setVersionRecord] = useState<string | null>(null);
  const [locations, setLocations] = useState<string[]>([]);
  const [organizingCount, setOrganizingCount] = useState(0);
  const [selecting, setSelecting] = useState(false);
  const [notice, setNotice] = useState("");
  const filters = useMemo<EncounterRunFilters>(() => {
    let start = from;
    if (period === "7" || period === "30") {
      const date = new Date(); date.setDate(date.getDate() - Number(period) + 1);
      start = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
    }
    return { skill_id: skillId, q: q.trim() || undefined, location: location || undefined, ready_only: ready,
      ran: ran === "yes" || ran === "no" ? ran : undefined,
      encounter_time_from: period === "all" ? undefined : start || undefined,
      encounter_time_to: period === "custom" ? to || undefined : undefined };
  }, [skillId, q, location, ready, ran, period, from, to]);
  const { items, result, loading, setLoading, error, setError, epoch, retry } = useEncounterPage(open, filters, page);
  const counts = { total: result?.total || 0, selectable: result?.selectable_count || 0 };
  useEffect(() => { if (open) { setDraft(single ? value.slice(-1) : value); setConfirmDiscard(false); setError(""); setNotice(""); setVersionRecord(null); } }, [open, value, setError, single]);
  useEffect(() => {
    if (!result) return;
    // The server supplies options/counts with the page; no hidden encounter scan.
    setLocations(previous => [...new Set([...previous, ...(result.location_options || [])])].sort());
    setOrganizingCount(result.organizing_count || 0);
  }, [result]);
  const selectedIds = new Set(draft.map(row => row.encounter_id));
  const selectable = items.filter(row => selectedRecord(row) || draft.some(chosen => chosen.encounter_id === row.encounter_id && chosen.runReady));
  function changeFilter(fn: () => void) { epoch.current++; setLoading(true); setPage(0); setVersionRecord(null); setNotice(""); fn(); }
  function toggle(rows: PatientRecordEncounter[], checked: boolean) {
    if (!checked) { const ids = new Set(rows.map(row => row.encounter_id)); setDraft(previous => previous.filter(row => !ids.has(row.encounter_id))); return; }
    if (single) { const row = selectedRecord(rows[0]); if (row) { setDraft([row]); setError(""); } return; }
    const additions = rows.filter(row => !selectedIds.has(row.encounter_id)).map(row => selectedRecord(row)).filter((row): row is SelectedRecord => Boolean(row));
    if (draft.length + additions.length > max) { setError(`一次最多选择 ${max} 份病历，请调整选择。`); return; }
    setDraft(previous => [...previous, ...additions]); setError("");
  }
  async function selectAll() {
    const request = epoch.current; setSelecting(true); setError("");
    try {
      const result = await listRunnableEncounters(filters, { ids_only: true });
      // Fetch the same selectable rows in pages for their summary and latest-run projection.
      const pages = await Promise.all(Array.from({ length: Math.ceil(result.returned_count / 200) }, (_, i) =>
        listRunnableEncounters({ ...filters, ready_only: true }, { limit: 200, offset: i * 200 })));
      if (request !== epoch.current) return;
      const byId = new Map(pages.flatMap(p => p.items).map(row => [row.encounter_id, row]));
      const additions = result.items.filter(row => !selectedIds.has(row.encounter_id)).map(row => {
        const record = byId.get(row.encounter_id);
        if (!record || record.default_readable_version_id !== row.version_id || !record.default_run_ready) throw new Error("病历状态已变化，请重新筛选后选择。");
        return { ...row, record, runReady: true };
      });
      const kept = additions.slice(0, max - draft.length);
      setDraft(previous => [...previous, ...kept]);
      setNotice(`共匹配 ${result.total} 份，可运行 ${result.selectable_count} 份，接口返回 ${result.returned_count} 份；本次新增 ${kept.length} 份${result.selectable_count > result.returned_count || kept.length < additions.length ? `，最多选择 ${max} 份` : ""}。`);
    } catch (reason) { if (request === epoch.current) setError(reason instanceof Error ? reason.message : "全部选择失败，请重试。"); }
    finally { setSelecting(false); }
  }
  function requestClose() {
    const original = new Map(value.map(row => [row.encounter_id, row.version_id]));
    const changed = draft.length !== value.length || draft.some(row => original.get(row.encounter_id) !== row.version_id);
    if (changed) setConfirmDiscard(true);
    else onOpenChange(false);
  }
  return <><Dialog open={open} onOpenChange={next => { if (!next) requestClose(); }}><DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-5xl" onPointerDownOutside={event => event.preventDefault()} onInteractOutside={event => event.preventDefault()}>
    <DialogHeader><DialogTitle>选择病历</DialogTitle><DialogDescription>{single ? '选择一份准备完成的病历。' : <>一次最多 {max} 份；只选择准备完成的病历。</>}</DialogDescription></DialogHeader>
    <div className="flex flex-wrap items-center gap-2">
      <Input type="search" aria-label="搜索病历" placeholder="姓名、病案号" className="min-w-52 flex-1" value={q} onChange={e => changeFilter(() => setQ(e.target.value))} />
      <select aria-label="医院或来源" className={selectClass} value={location} onChange={e => changeFilter(() => setLocation(e.target.value))}><option value="">全部医院 / 来源</option>{locations.map(v => <option key={v}>{v}</option>)}</select>
      <select aria-label="就诊时间" className={selectClass} value={period} onChange={e => changeFilter(() => setPeriod(e.target.value))}><option value="all">就诊时间：不限</option><option value="7">最近 7 天</option><option value="30">最近 30 天</option><option value="custom">自定义…</option></select>
      <select aria-label="这个能力跑过没有" className={selectClass} value={ran} onChange={e => changeFilter(() => setRan(e.target.value))}><option value="">跑过没有：不限</option><option value="no">这个能力还没跑过的</option><option value="yes">跑过的</option></select>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={ready} onChange={e => changeFilter(() => setReady(e.target.checked))} />只看能运行的</label>
      {period === "custom" ? <><Input className="w-auto" type="date" aria-label="就诊开始日期" value={from} onChange={e => changeFilter(() => setFrom(e.target.value))} /><span>至</span><Input className="w-auto" type="date" aria-label="就诊结束日期" value={to} onChange={e => changeFilter(() => setTo(e.target.value))} /></> : null}
    </div>
    {error ? <p role="alert" className="text-sm text-destructive">{error} <button type="button" onClick={retry}>重试</button></p> : null}
    {ready && !loading && !q.trim() && !location && period === "all" && !ran && organizingCount > 0
      ? <p role="status" className="text-sm text-muted-foreground">另有 {organizingCount} 份病历尚未就绪，准备完成后才能选</p> : null}
    <div className="overflow-x-auto rounded-md border" aria-busy={loading}><table className="w-full text-left text-sm"><thead className="bg-muted"><tr>
      <th className="p-3">{!single && <input type="checkbox" aria-label="全选本页" disabled={loading || selecting || !selectable.length} checked={selectable.length > 0 && selectable.every(row => selectedIds.has(row.encounter_id))} onChange={e => toggle(selectable, e.target.checked)} />}</th>
      {["病历", "病案号", "医院 / 数据来源（名称或编号）", "就诊时间", "这个能力"].map(label => <th key={label} className="p-3 font-medium">{label}</th>)}</tr></thead>
      <tbody>{!loading && items.map(row => {
        const chosen = draft.find(record => record.encounter_id === row.encounter_id);
        const runnable = Boolean(chosen?.runReady || selectedRecord(row));
        const title = patientRecordDisplay(row, false).title;
        const latest = row.latest_skill_run;
        const unavailableReason = row.default_empty_source ? EMPTY_HIS_MESSAGE : patientRecordNotReadyReason();
        return <Fragment key={row.encounter_id}><tr className={`border-t ${runnable ? "" : "text-muted-foreground"}`}><td className="p-3"><input type="checkbox" aria-label={runnable ? `选择${title}` : `${title} ${unavailableReason}`} disabled={!runnable || selecting} checked={selectedIds.has(row.encounter_id)} onChange={e => toggle([row], e.target.checked)} /></td>
          <td className="p-3">{title}<br /><button type="button" className="underline" disabled={selecting} aria-label={`选择${title}的版本`} onClick={() => setVersionRecord(current => current === row.encounter_id ? null : row.encounter_id)}>选择版本</button>{chosen && <span className="ml-2">已固定{chosen.versionSequence ? `第 ${chosen.versionSequence} 版` : "默认版本"}</span>}</td><td className="p-3">{row.identifier_summary.find(v => v.identifier_type === "medical_record_no")?.raw_value || "—"}</td><td className="p-3">{encounterLocationDisplay(row) || "—"}</td><td className="p-3">{selectedVisitDate(row, chosen) || "未提供"}</td><td className="p-3">{!runnable ? unavailableReason : latest ? `这个能力最近一次：${localTime(latest.created_at)} · ${latest.conclusion || ({failed:"失败",cancelled:"已取消",running:"运行中",queued:"排队中"}[latest.status] || "暂无结论")}` : "没跑过"}</td></tr>
          {versionRecord === row.encounter_id && <tr><td colSpan={6} className="p-3"><RecordVersionChoices encounterId={row.encounter_id} requireReady disabled={selecting} actionLabel="选择此版" onChoose={version => {
            if (!single && !selectedIds.has(row.encounter_id) && draft.length >= max) { setError(`一次最多选择 ${max} 份病历，请调整选择。`); return; }
            setDraft(previous => [...(single ? [] : previous.filter(record => record.encounter_id !== row.encounter_id)), { encounter_id: row.encounter_id, version_id: version.version_id, versionSequence: version.upload_sequence, versionVisitDate: version.visit_date, record: row, runReady: true }]);
            setError(""); setVersionRecord(null);
          }} /></td></tr>}
        </Fragment>;
      })}</tbody></table>{loading ? <p role="status" className="p-4">正在加载病历…</p> : !items.length ? <p className="p-4 text-sm">没有符合条件的病历</p> : null}</div>
    <div className="flex items-center justify-between text-sm text-muted-foreground"><span>共 {counts.total} 份 · 第 {page + 1} / {Math.max(1, Math.ceil(counts.total / PAGE_SIZE))} 页</span><div className="flex gap-2"><Button variant="outline" disabled={page === 0 || loading || selecting} onClick={() => setPage(p => p - 1)}>上一页</Button><Button variant="outline" disabled={(page + 1) * PAGE_SIZE >= counts.total || loading || selecting} onClick={() => setPage(p => p + 1)}>下一页</Button></div></div>
    {!single && <Button className="justify-start px-0" variant="link" disabled={loading || selecting || !counts.selectable} onClick={() => void selectAll()}>把筛选出来的 {counts.total} 份全部选上</Button>}
    {notice ? <p role="status" className="text-sm text-muted-foreground">{notice}</p> : null}
    <div className="flex items-center justify-between border-t pt-4"><span className="text-sm">已选 <strong>{draft.length}</strong> 份 <Button variant="link" disabled={selecting} onClick={() => setDraft([])}>清空</Button></span><div className="flex gap-2"><Button variant="outline" onClick={requestClose}>取消</Button><Button disabled={selecting} onClick={() => { onConfirm(draft); onOpenChange(false); }}>确定（{draft.length} 份）</Button></div></div>
  </DialogContent></Dialog>
    <AlertDialog open={confirmDiscard} onOpenChange={setConfirmDiscard}><AlertDialogContent>
      <AlertDialogHeader><AlertDialogTitle>放弃这次选择？</AlertDialogTitle><AlertDialogDescription>本次未确认的勾选变化将丢失。</AlertDialogDescription></AlertDialogHeader>
      <AlertDialogFooter><AlertDialogCancel>继续选择</AlertDialogCancel><AlertDialogAction onClick={() => { epoch.current++; onOpenChange(false); }}>放弃选择</AlertDialogAction></AlertDialogFooter>
    </AlertDialogContent></AlertDialog></>;
}

export function RecordSelectionSummary({ records, onEdit, onClear, max = BATCH_OBJECT_MAX, disabled = false, compact = false, showLimit = true }: { records: SelectedRecord[]; onEdit: () => void; onClear: () => void; max?: number; disabled?: boolean; compact?: boolean; showLimit?: boolean }) {
  if (compact) return <div className="flex flex-wrap items-center gap-2 text-xs">
    {records.slice(0, 5).map(row => <span key={row.encounter_id} className="inline-flex items-center gap-1 rounded-sm border border-faint bg-surface px-2 py-1"><Files className="size-3" />{patientRecordDisplay(row.record).title} · 固定版本 · {row.runReady ?? row.record.default_run_ready ? '可处理' : '不可用'}</span>)}
    {records.length > 5 ? <span>等 {records.length} 份</span> : null}
    <Button type="button" size="sm" variant="outline" disabled={disabled} onClick={onEdit}>{records.length ? '修改病历' : '选择病历'}</Button>
    {records.length ? <Button type="button" size="sm" variant="link" disabled={disabled} onClick={onClear}>清空</Button> : null}{showLimit ? <span className="text-muted-foreground">最多 {max} 份</span> : null}
  </div>;
  const dates = records.map(v => selectedVisitDate(v.record, v)).filter(Boolean).sort();
  const hospitals = [...new Set(records.map(v => encounterLocationDisplay(v.record)).filter(Boolean))];
  const ran = records.filter(v => v.record.latest_skill_run).length;
  const firstDate = dates[0], lastDate = dates[dates.length - 1];
  const datesLabel = firstDate ? `就诊时间 ${firstDate === lastDate ? firstDate : `${firstDate} 至 ${lastDate}`}` : "";
  const summaryDetails = [datesLabel, hospitals.length ? `医院 / 数据来源 ${hospitals.join("、")}` : ""].filter(Boolean).join(" · ");
  return <div className="space-y-3">
    {records.length ? <div className="space-y-3 rounded-md border p-4"><div className="flex flex-wrap items-baseline justify-between gap-2"><p>已选 <strong className="text-xl">{records.length}</strong> 份病历</p>{summaryDetails ? <p className="text-sm text-muted-foreground">{summaryDetails}</p> : null}</div>
      <div className="flex flex-wrap items-center gap-2">{records.slice(0, 5).map(v => <span className="rounded-full bg-muted px-3 py-1 text-sm" key={v.encounter_id}>{patientRecordDisplay(v.record, false).title}</span>)}{records.length > 5 ? <span className="text-sm text-muted-foreground">等 {records.length} 份</span> : null}</div>
      {ran ? <p className="text-sm text-warning-fg">其中 {ran} 份这个能力已经跑过，会再跑一次</p> : null}</div> : null}
    <div className="flex flex-wrap items-center gap-3"><Button type="button" variant="outline" disabled={disabled} onClick={onEdit}>{records.length ? "查看和修改已选的病历" : "选择病历"}</Button>{records.length ? <Button variant="link" disabled={disabled} onClick={onClear}>清空</Button> : null}<span className="text-xs text-muted-foreground">{showLimit ? `一次最多 ${max} 份。` : ''}本次按您选定的版本运行。新选病历时，默认用该病历最新能运行的版本。</span></div>
  </div>;
}
