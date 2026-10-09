"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { listHisSourceRecords, readHisSourceRecord, type HisSourceRecord } from "@/lib/api";
import { patientRecordError, patientRecordReadTime } from "@/lib/patient-records";

const PAGE_SIZE = 50; // Existing query API's page size.
const NO_DETAILS = "院内病案没有明细，无法读入。";

type Props = { from: string; page: number; onPageChange: (page: number) => void };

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

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  return <section aria-label="院内病案列表" className="space-y-5">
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
    {loading ? <p role="status" className="text-sm text-muted-foreground">正在读取院内病案列表…</p> : null}
    {!loading && !listError && rows.length === 0 ?
      <div className="rounded-lg border border-dashed border-border p-12 text-center">
        <p>没有符合当前条件的院内病案。</p>
      </div> : null}
    {!loading && !listError && rows.length > 0 ? <>
      <Table>
        <TableHeader><TableRow>
          <TableHead>病案号</TableHead><TableHead>就诊类型</TableHead><TableHead>就诊日期</TableHead>
          <TableHead>明细条数</TableHead><TableHead>最近读入时间</TableHead><TableHead className="w-32">操作</TableHead>
        </TableRow></TableHeader>
        <TableBody>{rows.map((row) => <TableRow key={row.source_record_id}>
          <TableCell className="font-medium">{row.mc_code ?? "未提供"}</TableCell>
          <TableCell>{row.visit_type === 2 ? "住院" : row.visit_type === 1 ? "门诊" : "未知"}</TableCell>
          <TableCell>{row.visit_date ?? "未提供"}</TableCell>
          <TableCell><div>{row.detail_count}</div>{row.detail_count === 0 ?
            <div className="text-xs font-normal text-muted-foreground">无明细</div> : null}</TableCell>
          <TableCell>{row.last_read_at ? patientRecordReadTime(row.last_read_at) : "尚未读入"}</TableCell>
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
                  <DropdownMenuItem disabled={Boolean(busy) || row.detail_count === 0}
                    onSelect={() => void read(row.source_record_id)}>
                    重新读入
                  </DropdownMenuItem>
                  {row.detail_count === 0 ? <p className="max-w-56 px-3 py-2 text-xs text-muted-foreground">{NO_DETAILS}</p> : null}
                </DropdownMenuContent>
              </DropdownMenu>
            </> : <span title={row.detail_count === 0 ? NO_DETAILS : undefined}>
              <Button variant="link" size="sm" disabled={Boolean(busy) || row.detail_count === 0}
                aria-label={row.detail_count === 0 ? `读入：${NO_DETAILS}` : undefined}
                onClick={() => void read(row.source_record_id)}>
                {busy === row.source_record_id ? "正在读入…" : "读入"}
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
