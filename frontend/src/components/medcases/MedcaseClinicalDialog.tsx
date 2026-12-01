"use client";

import { useEffect, useState, type RefObject } from "react";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  getMedcaseDetail,
  listMedcaseClinicalDetails,
  type MedcaseClinicalItem,
  type MedcaseClinicalPage,
  type MedcaseClinicalTab,
  type MedcaseRecord,
} from "@/lib/hospital-api";
import { groupOrdersByStartDate, ORDER_GROUP_PAGE_SIZE, orderTimeText } from "@/lib/medication-order-groups";
import { groupCourseItems } from "./course-groups";
import { medcaseCode } from "./medcase-format";

const PAGE_SIZE = 20;
const MODULES = {
  orders: { label: "医嘱", filters: { all: "全部", longterm: "长期医嘱", temporary: "临时医嘱" } },
  diagnosis: { label: "诊断", filters: { all: "全部", primary: "主要诊断", other: "其他诊断" } },
  labs: { label: "检验", filters: { all: "全部", abnormal: "仅异常" } },
  course: { label: "病程", filters: { all: "全部", progress: "病程记录", admission: "入院记录" } },
};
const TABS = Object.keys(MODULES) as MedcaseClinicalTab[];
const COLUMNS = {
  orders: [["name", "药品名称"], ["dose", "剂量"], ["route", "用法"], ["frequency", "频次"],
    ["order_type", "类型"], ["time", "起始 / 执行时间"]],
  diagnosis: [["name", "诊断"], ["category", "类别"], ["code", "编码"]],
  labs: [["name", "检验项目"], ["result", "结果"], ["unit", "单位"], ["reference_range", "参考范围"],
    ["abnormal_flag", "异常标记"], ["report_time", "报告时间"]],
};
const FLAG_LABEL: Record<string, string> = { high: "偏高", low: "偏低", abnormal: "异常", normal: "正常", negative: "阴性" };

export function MedcaseClinicalDialog({ record, onClose, trigger }: {
  record: MedcaseRecord | null; onClose: () => void; trigger: RefObject<HTMLButtonElement>;
}) {
  return <Dialog open={record !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
    <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-5xl"
      onCloseAutoFocus={(event) => {
        if (trigger.current?.isConnected) {
          event.preventDefault();
          trigger.current.focus({ preventScroll: true });
        }
      }}>
      <DialogHeader>
        <DialogTitle>病历详情{record ? ` · ${record.patient_name || "未填写姓名"} · ${medcaseCode(record) || "未填写病案编码"}` : ""}</DialogTitle>
        <DialogDescription className="sr-only">查看医嘱、诊断、检验和病程资料。</DialogDescription>
      </DialogHeader>
      {record && <ClinicalTabs key={record.id} caseId={record.id} />}
    </DialogContent>
  </Dialog>;
}

function ClinicalTabs({ caseId }: { caseId: string }) {
  const [tab, setTab] = useState<MedcaseClinicalTab>("orders");
  return <Tabs value={tab} onValueChange={(value) => setTab(value as MedcaseClinicalTab)}>
    <TabsList aria-label="病历详情" className="w-fit">
      {TABS.map((key) => <TabsTrigger key={key} value={key}>{MODULES[key].label}</TabsTrigger>)}
    </TabsList>
    <TabsContent key={tab} value={tab}>
      <ClinicalPanel caseId={caseId} tab={tab} />
    </TabsContent>
  </Tabs>;
}

type PageState = { data: MedcaseClinicalPage } | { error: true };

function ClinicalPanel({ caseId, tab }: { caseId: string; tab: MedcaseClinicalTab }) {
  const [filter, setFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState<PageState | null>(null);
  const [sourceId, setSourceId] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void listMedcaseClinicalDetails(caseId, tab, filter, page, controller.signal, tab === "orders" ? "start_date" : undefined).then((data) => {
      if (!controller.signal.aborted) setState({ data });
    }).catch(() => {
      if (!controller.signal.aborted) setState({ error: true });
    });
    return () => controller.abort();
  }, [caseId, tab, filter, page, retry]);

  const changePage = (next: number) => {
    setState(null);
    setSourceId(null);
    setPage(next);
  };
  const data = state && "data" in state ? state.data : null;
  const pageCount = Math.max(1, Math.ceil(tab === "orders"
    ? (data?.total_groups ?? 0) / (data?.page_size ?? ORDER_GROUP_PAGE_SIZE)
    : (data?.total ?? 0) / PAGE_SIZE));
  const toggleSource = (id: string) => setSourceId((current) => current === id ? null : id);

  return <div className="min-w-0 space-y-3">
    <div role="group" aria-label={`${MODULES[tab].label}筛选`} className="flex flex-wrap gap-2">
      {Object.entries(MODULES[tab].filters).map(([key, label]) =>
        <Button key={key} size="sm" variant={key === filter ? "secondary" : "ghost"} aria-pressed={key === filter}
          onClick={() => {
            if (key === filter) return;
            changePage(1);
            setFilter(key);
          }}>{label}</Button>)}
    </div>
    {!state && <p role="status" className="py-6 text-center text-sm text-muted-foreground">正在加载…</p>}
    {state && "error" in state && <div role="alert" className="flex items-center justify-center gap-2 py-6 text-sm">
      加载资料失败
      <Button size="sm" variant="outline" onClick={() => { setState(null); setRetry(retry + 1); }}>重试</Button>
    </div>}
    {data && !data.items.length && <p className="py-6 text-center text-sm text-muted-foreground">
      {tab === "labs" && data.unresolved_total
        ? `另有 ${data.unresolved_total} 条未整理出结果，请看原文`
        : "暂无符合条件的资料"}</p>}
    {data && data.items.length > 0 && (tab === "orders"
      ? <div className="space-y-4">
        {groupOrdersByStartDate(data.items, (item) => item.fields).map((group) =>
          <section key={group.key} className="space-y-2" aria-label={group.label}>
            <h4 className="text-sm font-semibold">{group.label}</h4>
            <ClinicalTable items={group.items} tab="orders" sourceId={sourceId} toggleSource={toggleSource} />
            {sourceId && group.items.some((item) => item.detail_id === sourceId) &&
              <ClinicalSource key={sourceId} caseId={caseId} detailId={sourceId} />}
          </section>)}
      </div>
      : tab === "course"
      ? <div className="space-y-4">{groupCourseItems(data.items).map((group) =>
        <section key={group.key} className="space-y-2" aria-label={group.label}>
          <div className="flex flex-wrap items-baseline gap-2">
            <h4 className="text-sm font-semibold">{group.label}</h4>
            {filter === "all" && group.sourceLabel !== group.label &&
              <span className="text-xs text-muted-foreground">{group.sourceLabel}</span>}
            {group.date && <span className="text-xs text-muted-foreground">{group.date}</span>}
            {group.items.length === 1 && <span className="ml-auto">
              <SourceButton open={sourceId === group.items[0].detail_id}
                onClick={() => toggleSource(group.items[0].detail_id)} />
            </span>}
          </div>
          {group.items.map((item) => <article key={item.detail_id} className="space-y-2 rounded-md border p-3">
            {group.items.length > 1 && <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted-foreground">{item.visit_date || "-"}</span>
              <span className="ml-auto">
                <SourceButton open={sourceId === item.detail_id} onClick={() => toggleSource(item.detail_id)} />
              </span>
            </div>}
            <p className="line-clamp-3 whitespace-pre-wrap break-words text-sm">{item.fields.preview || "-"}</p>
            {sourceId === item.detail_id && <ClinicalSource key={item.detail_id} caseId={caseId} detailId={item.detail_id} />}
          </article>)}
        </section>)}</div>
      : <div className="min-w-0 space-y-3">
        <ClinicalTable items={data.items} tab={tab} sourceId={sourceId} toggleSource={toggleSource} />
        {sourceId && data.items.some((item) => item.detail_id === sourceId) &&
          <ClinicalSource key={sourceId} caseId={caseId} detailId={sourceId} />}
      </div>)}
    {tab === "labs" && data?.unresolved_items?.length
      ? <UnresolvedLabs caseId={caseId} items={data.unresolved_items} sourceId={sourceId} toggleSource={toggleSource} />
      : null}
    {data && (pageCount > 1 || page > 1) && <nav aria-label="资料分页" className="flex items-center justify-end gap-2 text-sm">
      <span>第 {page} / {pageCount} 页 · 共 {data.total} 条{tab === "orders" ? ` · ${data.total_groups ?? 0} 个日期组` : ""}</span>
      <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => changePage(page - 1)}>上一页</Button>
      <Button size="sm" variant="outline" disabled={page >= pageCount} onClick={() => changePage(page + 1)}>下一页</Button>
    </nav>}
  </div>;
}

function ClinicalTable({ items, tab, sourceId, toggleSource }: {
  items: MedcaseClinicalItem[]; tab: keyof typeof COLUMNS; sourceId: string | null; toggleSource: (id: string) => void;
}) {
  return <TableFrame><Table className="min-w-[35rem]">
    <TableHeader><TableRow>
      {COLUMNS[tab].map(([key, label]) => <TableHead key={key} className="whitespace-nowrap">{label}</TableHead>)}
      <TableHead className="whitespace-nowrap">原文</TableHead>
    </TableRow></TableHeader>
    <TableBody>{items.map((item, index) => <TableRow key={`${item.detail_id}:${index}`}>
      {COLUMNS[tab].map(([key]) => <TableCell key={key} className="break-words">{cellText(item, key)}</TableCell>)}
      <TableCell><SourceButton open={sourceId === item.detail_id} onClick={() => toggleSource(item.detail_id)} /></TableCell>
    </TableRow>)}</TableBody>
  </Table></TableFrame>;
}

function cellText(item: MedcaseClinicalItem, key: string) {
  const fields = item.fields;
  if (key === "time") return orderTimeText(fields);
  if (key === "abnormal_flag" && fields.abnormal_flag) {
    return FLAG_LABEL[fields.abnormal_flag.toLowerCase()] || fields.abnormal_flag;
  }
  return fields[key] || "-";
}

/** 整理不出项目和结果的检验行：默认折叠，逐条可看原文；不参与主表与“仅异常”。 */
function UnresolvedLabs({ caseId, items, sourceId, toggleSource }: {
  caseId: string; items: MedcaseClinicalItem[]; sourceId: string | null; toggleSource: (id: string) => void;
}) {
  return <Collapsible className="rounded-md border">
    <CollapsibleTrigger asChild>
      <Button variant="ghost" size="sm" className="w-full justify-start text-muted-foreground">
        另有 {items.length} 条未整理出项目和结果（点开看原文）
      </Button>
    </CollapsibleTrigger>
    <CollapsibleContent>
      <ul className="divide-y border-t">{items.map((item) => <li key={item.detail_id} className="space-y-2 p-3 text-sm">
        <div className="flex flex-wrap items-start gap-2">
          <span className="text-muted-foreground">{item.visit_date || "-"}</span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{item.preview || "（该条没有文字内容）"}</span>
          <SourceButton open={sourceId === item.detail_id} onClick={() => toggleSource(item.detail_id)} />
        </div>
        {sourceId === item.detail_id && <ClinicalSource key={item.detail_id} caseId={caseId} detailId={item.detail_id} />}
      </li>)}</ul>
    </CollapsibleContent>
  </Collapsible>;
}

function SourceButton({ open, onClick }: { open: boolean; onClick: () => void }) {
  return <Button size="sm" variant="ghost" className="whitespace-nowrap text-primary" aria-expanded={open}
    onClick={onClick}>{open ? "收起原文" : "查看原文"}</Button>;
}

function ClinicalSource({ caseId, detailId }: { caseId: string; detailId: string }) {
  const [body, setBody] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    void getMedcaseDetail(caseId, detailId, controller.signal).then((detail) => {
      if (!controller.signal.aborted) setBody(detail.data_content);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [caseId, detailId, retry]);

  return <div className="rounded-md border bg-card p-3 text-sm">
    {failed ? <div role="alert">加载原文失败 <Button variant="outline" size="sm"
      onClick={() => { setFailed(false); setRetry(retry + 1); }}>重试</Button></div>
      : body === null ? <p role="status">正在加载原文…</p>
      : <div className="whitespace-pre-wrap break-words">{body || "暂无原文"}</div>}
  </div>;
}
