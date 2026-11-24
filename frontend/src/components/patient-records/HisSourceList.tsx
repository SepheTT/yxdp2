"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BATCH_OBJECT_MAX, listHisSourceRecords, readHisSourceRecord, type HisSourceRecord } from "@/lib/api";
import { patientRecordError, patientRecordReadTime } from "@/lib/patient-records";

const PAGE_SIZE = 50; // Existing query API's page size.
const NO_DETAILS = "院内病案没有明细，无法读入。";
const READ_CONCURRENCY = 3;

type ReadProgress = { state: "waiting" | "reading" | "done" | "failed"; reason?: string; versionId?: string };
const PROGRESS_LABEL: Record<ReadProgress["state"], string> = { waiting: "待读入", reading: "读入中…", done: "已读入", failed: "失败" };

type Props = { from: string; page: number; onPageChange: (page: number) => void };

function ReadStatus({ item }: { item?: ReadProgress }) {
  if (!item) return null;
  const tone = item.state === "failed" ? "text-destructive" : item.state === "waiting" ? "text-muted-foreground" : undefined;
  return <span className={tone}>{PROGRESS_LABEL[item.state]}{item.reason ? `：${item.reason}` : ""}</span>;
}

export function HisSourceList({ from, page, onPageChange }: Props) {
  const router = useRouter();
  const [code, setCode] = useState("");
  const [filters, setFilters] = useState({ code: "", date: "" });
  const [rows, setRows] = useState<HisSourceRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [readError, setReadError] = useState("");
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState("");
  // Selection survives paging and filtering; each record keeps one read key until it succeeds.
  const [selected, setSelected] = useState(new Map<string, HisSourceRecord>());
  const [progress, setProgress] = useState<Record<string, ReadProgress>>({});
  const [batchReading, setBatchReading] = useState(false);
  const [capNotice, setCapNotice] = useState("");
  const keys = useRef(new Map<string, string>());

  function applyCode() {
    onPageChange(1);
    setFilters((value) => ({ ...value, code: code.trim() }));
  }
  useEffect(() => {
    if (code.trim() === filters.code) return;
    const timer = window.setTimeout(() => {
      onPageChange(1);
      setFilters((value) => ({ ...value, code: code.trim() }));
    }, 400);
    return () => window.clearTimeout(timer);
  }, [code, filters.code, onPageChange]);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setListError("");
    void listHisSourceRecords(filters.code, filters.date, (page - 1) * PAGE_SIZE)
      .then((result) => {
        if (!active) return;
        const lastPage = Math.max(1, Math.ceil(result.total / PAGE_SIZE));
        if (page > lastPage) {
          onPageChange(lastPage);
          return;
        }
        setRows(result.items);
        setProgress(current => {
          const next = { ...current };
          for (const row of result.items) {
            const item = next[row.source_record_id];
            if (item?.state === "done" && row.last_version_id === item.versionId) delete next[row.source_record_id];
          }
          return next;
        });
        setTotal(result.total);
        setLoading(false);
      })
      .catch((reason) => {
        if (active) {
          setListError(patientRecordError(reason));
          setLoading(false);
        }
      });
    return () => { active = false; };
  }, [filters, page, revision]);

  async function read(id: string) {
    setBusy(id);
    setReadError("");
    if (!keys.current.has(id)) keys.current.set(id, crypto.randomUUID());
    try {
      const result = await readHisSourceRecord(id, keys.current.get(id)!);
      keys.current.delete(id);
      router.push(`/patient-records/uploads/${encodeURIComponent(result.version.version_id)}?from=${encodeURIComponent(from)}`);
    } catch (reason) {
      setReadError(patientRecordError(reason));
    } finally {
      setBusy("");
    }
  }

  function toggle(row: HisSourceRecord) {
    setCapNotice("");
    setSelected((value) => {
      const next = new Map(value);
      if (next.has(row.source_record_id)) next.delete(row.source_record_id);
      else if (next.size < BATCH_OBJECT_MAX) next.set(row.source_record_id, row);
      return next;
    });
  }

  // Readable rows of this page; selecting them stops at the batch limit.
  const pageRows = rows.filter((row) => row.detail_count > 0);
  const pageSelected = pageRows.length > 0 && pageRows.every((row) => selected.has(row.source_record_id));
  function togglePage() {
    const next = new Map(selected);
    let skipped = 0;
    for (const row of pageRows) {
      if (pageSelected) next.delete(row.source_record_id);
      else if (next.has(row.source_record_id)) continue;
      else if (next.size < BATCH_OBJECT_MAX) next.set(row.source_record_id, row);
      else skipped++;
    }
    setSelected(next);
    setCapNotice(skipped ? `最多选 ${BATCH_OBJECT_MAX} 份，本页还有 ${skipped} 份没有勾选。` : "");
  }

  async function readSelected() {
    const queue = [...selected.values()].filter((row) => row.detail_count > 0);
    if (!queue.length || batchReading) return;
    setBatchReading(true);
    setReadError("");
    setProgress((value) => ({ ...value, ...Object.fromEntries(queue.map((row) => [row.source_record_id, { state: "waiting" } as ReadProgress])) }));
    const finished: string[] = [];
    let next = 0;
    async function worker() {
      while (next < queue.length) {
        const id = queue[next++].source_record_id;
        if (!keys.current.has(id)) keys.current.set(id, crypto.randomUUID());
        setProgress((value) => ({ ...value, [id]: { state: "reading" } }));
        try {
          const result = await readHisSourceRecord(id, keys.current.get(id)!);
          keys.current.delete(id);
          finished.push(id);
          setProgress((value) => ({ ...value, [id]: { state: "done", versionId: result.version.version_id } }));
        } catch (reason) {
          setProgress((value) => ({ ...value, [id]: { state: "failed", reason: patientRecordError(reason) } }));
        }
      }
    }
    await Promise.all(Array.from({ length: Math.min(READ_CONCURRENCY, queue.length) }, worker));
    // Failed records stay selected, so reading the selection again retries only them.
    setSelected((value) => {
      const remaining = new Map(value);
      for (const id of finished) remaining.delete(id);
      return remaining;
    });
    setBatchReading(false);
    setRevision((value) => value + 1);
  }

  const states = Object.values(progress);
  const counted = (state: ReadProgress["state"]) => states.filter((item) => item.state === state).length;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const hasVisitDetails = rows.some(row => row.department || row.primary_diagnosis || row.diagnosis);
  return <section aria-label="院内病案列表" className="space-y-5">
    <p className="text-sm text-muted-foreground">读入后，你、同科室同事和管理员可按权限查看。没有设置科室时，只有你和管理员可查看。明细较多时，读入和后续检查可能较久。</p>
    <form className="flex flex-wrap gap-3 rounded-lg border border-border bg-card p-4"
      onSubmit={(event) => { event.preventDefault(); applyCode(); }}>
      <label className="min-w-56 flex-1 text-sm">
        病案号
        <Input className="mt-1" value={code} maxLength={40} placeholder="输入病案号"
          onChange={(event) => setCode(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              applyCode();
            }
          }} />
      </label>
      <label className="text-sm">
        就诊日期
        <Input className="mt-1" type="date" value={filters.date}
          onChange={(event) => {
            onPageChange(1);
            setFilters({ code: code.trim(), date: event.target.value });
          }} />
      </label>
    </form>
    {listError || readError ? <div role="alert" className="rounded-md border border-destructive p-4 text-sm">
      {listError || readError}{" "}
      {listError ? <Button variant="outline" onClick={() => setRevision((value) => value + 1)}>重试</Button> : null}
    </div> : null}
    {(!loading && rows.length > 0) || selected.size > 0 || states.length > 0 ? <div className="flex flex-wrap items-center gap-3 rounded-md border border-border p-3">
      {!loading && rows.length > 0 ? <Button variant="outline" disabled={batchReading || pageRows.length === 0} onClick={togglePage}>
        {pageSelected ? "取消本页" : "全选本页"}
      </Button> : null}
      <span className="text-sm">已选 {selected.size} / {BATCH_OBJECT_MAX} 份</span>
      <Button disabled={!selected.size || batchReading} onClick={() => void readSelected()}>
        {batchReading ? "正在读入所选…" : "读入所选"}
      </Button>
      <Button variant="outline" disabled={!selected.size || batchReading} onClick={() => { setSelected(new Map()); setCapNotice(""); }}>清空选择</Button>
      {capNotice ? <span role="status" className="text-sm text-muted-foreground">{capNotice}</span> : null}
      {states.length ? <span role="status" className="text-sm text-muted-foreground">
        已读入 {counted("done")} 份 · 失败 {counted("failed")} 份 · 未完成 {counted("waiting") + counted("reading")} 份
        {[...selected.keys()].some(id => progress[id]?.state === "failed") && !batchReading ? "；失败的仍在已选中，可再次读入" : ""}
      </span> : null}
    </div> : null}
    {loading ? <p role="status" className="text-sm text-muted-foreground">正在读取院内病案列表…</p> : null}
    {!loading && !listError && rows.length === 0 ?
      <div className="rounded-lg border border-dashed border-border p-12 text-center">
        <p>没有符合当前条件的院内病案。</p>
      </div> : null}
    {!loading && !listError && rows.length > 0 ? <>
      <Table>
        <TableHeader><TableRow>
          <TableHead className="w-12">选择</TableHead>
          <TableHead>病案号</TableHead><TableHead>就诊日期</TableHead>
          {hasVisitDetails && <TableHead>科室与诊断</TableHead>}
          <TableHead>明细</TableHead><TableHead>读入情况</TableHead>
          <TableHead className="w-32">操作</TableHead>
        </TableRow></TableHeader>
        <TableBody>{rows.map((row) => <TableRow key={row.source_record_id}>
          <TableCell><input type="checkbox" aria-label={`选择院内病案 ${row.mc_code ?? row.source_record_id}`}
            title={row.detail_count === 0 ? NO_DETAILS : undefined}
            checked={selected.has(row.source_record_id)}
            disabled={batchReading || row.detail_count === 0 || (!selected.has(row.source_record_id) && selected.size >= BATCH_OBJECT_MAX)}
            onChange={() => toggle(row)} /></TableCell>
          <TableCell className="font-medium">{row.mc_code ?? "未提供"}</TableCell>
          <TableCell>{row.visit_date ?? "未提供"}
            {row.visit_type === 2 || row.visit_type === 1 ? <div className="text-xs text-muted-foreground">{row.visit_type === 2 ? "住院" : "门诊"}</div> : null}
          </TableCell>
          {hasVisitDetails && <TableCell className="max-w-sm break-words">
            {row.department && <div>{row.department}</div>}
            {(row.primary_diagnosis || row.diagnosis) && <div className="text-muted-foreground">
              {row.primary_diagnosis ? `主要诊断 · ${row.primary_diagnosis}` : `诊断 · ${row.diagnosis}`}
            </div>}
          </TableCell>}
          <TableCell><div>约 {new Intl.NumberFormat('zh-CN').format(row.detail_count)} 条明细</div>{row.detail_count === 0 ?
            <div className="text-xs font-normal text-muted-foreground">无明细</div> : null}</TableCell>
          <TableCell>{progress[row.source_record_id] ? <ReadStatus item={progress[row.source_record_id]} />
            : row.read_state === "restricted" ? "同事已读入，你暂无权限查看" : row.last_version_id
            ? row.last_read_at ? `已读入 · ${patientRecordReadTime(row.last_read_at)}` : "已读入"
            : row.last_read_at ? "最近读入 · " + patientRecordReadTime(row.last_read_at) : "尚未读入"}</TableCell>
          <TableCell><div className="flex items-center gap-1">
            {row.last_version_id ? <>
              <Button variant="link" size="sm" asChild>
                <Link href={row.last_encounter_id
                  ? `/patient-records/${encodeURIComponent(row.last_encounter_id)}?version=${encodeURIComponent(row.last_version_id)}&from=${encodeURIComponent(from)}`
                  : `/patient-records/uploads/${encodeURIComponent(row.last_version_id)}?from=${encodeURIComponent(from)}`}>查看</Link>
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="outline" size="sm">{busy === row.source_record_id ? "正在读入…" : "更多"}</Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem disabled={Boolean(busy) || batchReading || row.detail_count === 0}
                    onSelect={() => void read(row.source_record_id)}>
                    重新读入
                  </DropdownMenuItem>
                  {row.detail_count === 0 ? <p className="max-w-56 px-3 py-2 text-xs text-muted-foreground">{NO_DETAILS}</p> : null}
                </DropdownMenuContent>
              </DropdownMenu>
            </> : <span title={row.detail_count === 0 ? NO_DETAILS : undefined}>
              <Button variant="link" size="sm" disabled={Boolean(busy) || batchReading || row.detail_count === 0}
                aria-label={row.detail_count === 0 ? `读入：${NO_DETAILS}` : undefined}
                onClick={() => void read(row.source_record_id)}>
                {busy === row.source_record_id ? "正在读入…" : row.read_state === "restricted" ? "按当前权限读入" : "读入"}
              </Button>
            </span>}
          </div></TableCell>
        </TableRow>)}</TableBody>
      </Table>
    </> : null}
    {!loading && !listError && total > 0 ? <div className="flex items-center justify-end gap-3 text-sm">
      <span>共 {total} 条 · 第 {page} / {pageCount} 页</span>
      <Button variant="outline" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>上一页</Button>
      <Button variant="outline" disabled={page >= pageCount} onClick={() => onPageChange(page + 1)}>下一页</Button>
    </div> : null}
  </section>;
}
