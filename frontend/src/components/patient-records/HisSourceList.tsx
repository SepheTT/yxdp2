"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { listHisSourceRecords, readHisSourceRecord, type HisSourceRecord } from "@/lib/api";
import { patientRecordError, patientRecordReadTime, EMPTY_HIS_MESSAGE } from "@/lib/patient-records";

export function HisSourceList() {
  const router=useRouter();
  const [code,setCode]=useState(""); const [date,setDate]=useState("");
  const [filters,setFilters]=useState({code:"",date:"",offset:0,nonce:0});
  const [rows,setRows]=useState<HisSourceRecord[]>([]); const [total,setTotal]=useState(0);
  const [loading,setLoading]=useState(true); const [error,setError]=useState(""); const [busy,setBusy]=useState("");
  const keys=useRef(new Map<string,string>());
  useEffect(() => {
    let active=true; setLoading(true); setError("");
    void listHisSourceRecords(filters.code,filters.date,filters.offset).then(result => {
      if (active) {setRows(result.items);setTotal(result.total);setLoading(false);}
    }).catch(reason => {if (active) {setError(patientRecordError(reason));setLoading(false);}});
    return () => {active=false;};
  },[filters]);
  async function read(id:string) {
    setBusy(id);setError("");
    if (!keys.current.has(id)) keys.current.set(id,crypto.randomUUID());
    try {
      const result=await readHisSourceRecord(id,keys.current.get(id)!);
      keys.current.delete(id);
      router.push(`/patient-records/uploads/${encodeURIComponent(result.version.version_id)}`);
    } catch (reason) {setError(patientRecordError(reason));}
    finally {setBusy("");}
  }
  return <section aria-label="院内病案" className="rounded-lg border p-4 space-y-3">
    <h2 className="font-semibold">院内病案</h2>
    <form className="flex flex-wrap gap-3" onSubmit={event => {event.preventDefault();setFilters({code,date,offset:0,nonce:filters.nonce+1});}}>
      <label>病案号<Input value={code} maxLength={40} onChange={e=>setCode(e.target.value)} /></label>
      <label>就诊日期<Input type="date" value={date} onChange={e=>setDate(e.target.value)} /></label>
      <Button type="submit">筛选</Button>
    </form>
    {loading ? <p role="status">正在读取院内病案列表…</p> : null}
    {error ? <p role="alert">{error}<Button onClick={()=>setFilters(v=>({...v,nonce:v.nonce+1}))}>重试列表</Button></p> : null}
    {!loading && !error && !rows.length ? <p>没有符合条件的院内病案。</p> : null}
    {!loading && !error ? <table className="w-full text-sm"><thead><tr>
      <th>病案号</th><th>就诊类型</th><th>就诊日期</th><th>明细条数</th><th>最近读入时间</th><th>操作</th>
    </tr></thead><tbody>{rows.map(row=><tr key={row.source_record_id}>
      <td>{row.mc_code ?? "未提供"}</td><td>{row.visit_type===2 ? "住院" : row.visit_type===1 ? "门诊" : "未知"}</td>
      <td>{row.visit_date ?? "未提供"}</td><td>{row.detail_count}{row.detail_count === 0 ? <p>{EMPTY_HIS_MESSAGE}</p> : null}</td><td>{row.last_read_at ? patientRecordReadTime(row.last_read_at) : "尚未读入"}</td>
      <td><Button disabled={Boolean(busy)} onClick={()=>void read(row.source_record_id)}>{busy===row.source_record_id ? "正在读入…" : "读入"}</Button></td>
    </tr>)}</tbody></table> : null}
    <div className="flex items-center gap-2"><Button disabled={loading || filters.offset===0} onClick={()=>setFilters(v=>({...v,offset:Math.max(0,v.offset-50)}))}>上一页</Button>
      <span>共 {total} 条</span><Button disabled={loading || filters.offset+50>=total} onClick={()=>setFilters(v=>({...v,offset:v.offset+50}))}>下一页</Button></div>
  </section>;
}
