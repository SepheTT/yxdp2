"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import {
  getPatientRecordDirectory, getPatientRecordPageContent, listPatientRecordPages, retryPatientRecordPages,
  type PatientRecordDirectory, type PatientRecordDocument, type PatientRecordPage,
  type PatientRecordPageContent, type PatientRecordSearchHit, type PatientRecordUnit,
  type PatientRecordFactSource, type PatientRecordProgress,
} from "@/lib/api";
import { patientRecordError } from "@/lib/patient-records";
import type { PageFilter, ReadMode } from "@/lib/patient-record-reading";
import { RecordSnapshotReader } from "./RecordSnapshotReader";
import { RecordReader } from "./RecordReader";
import { RecordTranscript } from "./RecordTranscript";
import { RecordDirectory } from "./RecordDirectory";
import { RecordSearch } from "./RecordSearch";
import { RecordTableViewer } from "./RecordTableViewer";
import { RecordFacts } from "./RecordFacts";

const PAGE_BATCH = 200;
const FILTER_LABEL: Record<PageFilter, string> = {
  all: "全部页面", needs_review: "需核对", low_confidence: "低可信度",
  failed: "识别失败", suspected_blank: "疑似空白",
};

function pageLabel(page: PatientRecordPage): string | null {
  if (page.status === "failed") return "识别失败";
  if (page.status === "suspected_blank") return "疑似空白";
  if (page.quality_grade === "低可信度" || page.quality_grade === "需核对") return page.quality_grade;
  if (page.status === "pending" || page.status === "retry_pending") return "待处理";
  if (page.status === "running") return "识别中";
  return null;
}

function pageMatchesFilter(page: PatientRecordPage, filter: PageFilter): boolean {
  if (filter === "all") return true;
  if (filter === "needs_review") return pageLabel(page) === "需核对";
  if (filter === "low_confidence") return pageLabel(page) === "低可信度";
  if (filter === "failed") return pageLabel(page) === "识别失败";
  return pageLabel(page) === "疑似空白";
}

function PageList({ pages, allPages, total, filter, page, offset, onPage, onMore, onPrevious, onFilter }: {
  pages: PatientRecordPage[]; allPages: PatientRecordPage[]; total: number;
  filter: PageFilter; page: number; offset: number;
  onPage: (page: number) => void; onMore: () => void; onPrevious: () => void;
  onFilter: (filter: PageFilter) => void;
}) {
  return (
    <nav aria-label="页面列表" className="max-h-[75vh] overflow-auto rounded-lg border border-border bg-card p-3">
      <h2 className="mb-3 font-semibold">页面</h2>
      <div className="mb-3 flex flex-wrap gap-x-2 gap-y-1 text-xs" aria-label="页面质量汇总">
        {(["needs_review", "low_confidence", "failed", "suspected_blank"] as PageFilter[]).map((value) => {
          const count = allPages.filter((item) => pageMatchesFilter(item, value)).length;
          return count ? (
            <button key={value} type="button" aria-pressed={filter === value}
              className="rounded px-1 py-0.5 text-left text-primary hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
              onClick={() => onFilter(value)}>{FILTER_LABEL[value]} {count} 页</button>
          ) : null;
        })}
      </div>
      <label className="block text-sm">
        查看范围
        <select aria-label="筛选页面" value={filter} onChange={(event) => onFilter(event.target.value as PageFilter)}
          className="mt-1 h-9 w-full rounded border border-input bg-background px-2">
          {Object.entries(FILTER_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <p className="my-2 text-xs text-muted-foreground">共 {total} 页符合条件</p>
      <ol className="space-y-1">
        {pages.map((item) => (
          <li key={item.page_no}>
            <button type="button" aria-current={page === item.page_no ? "page" : undefined}
              onClick={() => onPage(item.page_no)}
              className={`w-full rounded px-2 py-2 text-left text-sm hover:bg-muted ${page === item.page_no ? "bg-muted font-medium" : ""}`}>
              第 {item.page_no} 页{pageLabel(item) ? ` · ${pageLabel(item)}` : ""}
            </button>
          </li>
        ))}
      </ol>
      {pages.length === 0 ? <p className="text-sm text-muted-foreground">没有符合条件的页面。</p> : null}
      <div className="mt-3 flex gap-2">
        {offset > 0 ? <Button variant="outline" size="sm" onClick={onPrevious}>上一组页面</Button> : null}
        {offset + pages.length < total ? <Button variant="outline" size="sm" onClick={onMore}>下一组页面</Button> : null}
      </div>
    </nav>
  );
}

function PdfRecordWorkspace({ versionId, page, pageCount, filter, onFilter, onPage, canRetry, refreshKey = 0,
  originalRequest = 0, initialUnitId, onLocateUnit, onRetry }: {
  versionId: string; page: number; pageCount: number; filter: PageFilter;
  onFilter: (filter: PageFilter) => void; onPage: (page: number) => void;
  initialUnitId?: string | null; onLocateUnit?: (page: number, unitId: string) => void;
  canRetry: boolean; refreshKey?: string | number; originalRequest?: number; onRetry?: () => void;
}) {
  const [mode, setMode] = useState<ReadMode>("compare");
  const [listOpen, setListOpen] = useState(false);
  const [sidebar, setSidebar] = useState<"documents" | "pages">("documents");
  const [directory, setDirectory] = useState<PatientRecordDirectory | null>(null);
  const [directoryLoading, setDirectoryLoading] = useState(true);
  const [directoryError, setDirectoryError] = useState("");
  const [allPages, setAllPages] = useState<PatientRecordPage[]>([]);
  const [offset, setOffset] = useState(0);
  const [listError, setListError] = useState("");
  const [content, setContent] = useState<PatientRecordPageContent | null>(null);
  const [contentError, setContentError] = useState("");
  const [selected, setSelected] = useState<PatientRecordUnit | null>(null);
  const [target, setTarget] = useState<{ page: number; unitId: string } | null>(null);
  const [table, setTable] = useState<PatientRecordUnit | null>(null);
  const tableTrigger = useRef<HTMLElement | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => { setOffset(0); }, [versionId, filter]);
  useEffect(() => { if (filter !== "all") { setSidebar("pages"); setListOpen(true); } }, [filter]);
  useEffect(() => { if (originalRequest > 0) setMode("original"); }, [originalRequest]);
  useEffect(() => {
    if (initialUnitId) setTarget({ page, unitId: initialUnitId });
  }, [versionId, page, initialUnitId]);
  useEffect(() => {
    if (filter === "all") setOffset(Math.floor((page - 1) / PAGE_BATCH) * PAGE_BATCH);
  }, [filter, page, versionId]);
  useEffect(() => {
    let active = true;
    setDirectoryLoading(true);
    void getPatientRecordDirectory(versionId)
      .then((value) => { if (active) { setDirectory(value); setDirectoryError(""); } })
      .catch((reason) => { if (active) setDirectoryError(patientRecordError(reason)); })
      .finally(() => { if (active) setDirectoryLoading(false); });
    return () => { active = false; };
  }, [versionId, refreshKey]);
  useEffect(() => {
    let active = true;
    setAllPages([]);
    async function loadPages() {
      const result: PatientRecordPage[] = [];
      for (let next = 0; ; next += 500) {
        const batch = await listPatientRecordPages(versionId, "all", 500, next);
        result.push(...batch.items);
        if (batch.total === null || result.length >= batch.total || batch.items.length === 0) return result;
      }
    }
    void loadPages()
      .then((result) => { if (active) { setAllPages(result); setListError(""); } })
      .catch((reason) => { if (active) setListError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, refreshKey, reload]);
  useEffect(() => {
    let active = true;
    setContent(null);
    setContentError("");
    setSelected(null);
    void getPatientRecordPageContent(versionId, page)
      .then((value) => { if (active) setContent(value); })
      .catch((reason) => { if (active) setContentError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, page, reload]);
  useEffect(() => {
    if (!target || target.page !== page || !content || content.page.page_no !== page) return;
    const unit = [...content.units, ...(content.other_text ?? [])].find((item) => item.unit_id === target.unitId);
    setSelected(unit ?? null);
  }, [target, page, content]);
  useEffect(() => {
    if (!content || content.page.status === "success" || content.page.status === "low_confidence" ||
        content.page.status === "suspected_blank" || content.page.status === "failed") return;
    let active = true;
    void getPatientRecordPageContent(versionId, page)
      .then((value) => { if (active) { setContent(value); setContentError(""); } })
      .catch((reason) => { if (active) setContentError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, page, refreshKey, content?.page.status]);

  async function retryPage() {
    setRetrying(true);
    setRetryError("");
    try {
      await retryPatientRecordPages(versionId, [page]);
      setReload((value) => value + 1);
      onRetry?.();
    } catch (reason) {
      setRetryError(`重试未提交：${patientRecordError(reason)}`);
    } finally {
      setRetrying(false);
    }
  }

  function locate(pageNo: number, unitId: string, keepList = false) {
    setTarget({ page: pageNo, unitId });
    // 从目录定位时保持目录打开，便于逐份往下读；搜索定位时收起以腾出对照空间。
    if (!keepList) setListOpen(false);
    setMode("compare");
    if (onLocateUnit) onLocateUnit(pageNo, unitId);
    else if (pageNo !== page) onPage(pageNo);
    else {
      const unit = [...(content?.units ?? []), ...(content?.other_text ?? [])].find((item) => item.unit_id === unitId);
      setSelected(unit ?? null);
    }
  }
  function locateDocument(document: PatientRecordDocument) {
    if (document.source_kind === "mda_medcase") return;
    locate(document.start_page, document.start_unit_id, true);
  }
  function locateHit(hit: PatientRecordSearchHit) {
    if (hit.source_kind === "mda_medcase") return;
    locate(hit.page_no, hit.unit_id);
  }
  function changePage(next: number) {
    setTarget(null); setSelected(null); onPage(next);
  }

  const currentContent = content?.version_id === versionId && content.page.page_no === page ? content : null;
  const currentSelected = selected?.page_no === page ? selected : null;
  const matchingPages = allPages.filter((item) => pageMatchesFilter(item, filter));
  const pages = matchingPages.slice(offset, offset + PAGE_BATCH);
  const total = matchingPages.length;
  return (
    <section className="min-w-0 space-y-3" aria-label="病历阅读区">
      <RecordSearch versionId={versionId} onLocate={locateHit} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button variant="outline" size="sm" aria-expanded={listOpen} onClick={() => setListOpen((value) => !value)}>
          {listOpen ? "收起目录" : "展开目录"}
        </Button>
        <div role="group" aria-label="阅读方式" className="flex flex-wrap gap-1">
          {(["original", "transcript", "compare"] as const).map((choice) => (
            <Button key={choice} size="sm" variant={mode === choice ? "default" : "outline"}
              aria-pressed={mode === choice} onClick={() => {
                if (choice === "compare" && mode !== "compare") setListOpen(false);
                setMode(choice);
              }}>
              {{ original: "原件", transcript: "转录", compare: "对照" }[choice]}
            </Button>
          ))}
        </div>
      </div>
      {listError ? (
        <p role="alert" className="text-sm text-destructive">
          页面列表暂时无法更新：{listError}
          <Button variant="outline" size="sm" onClick={() => setReload((value) => value + 1)}>重试</Button>
        </p>
      ) : null}
      <div className={listOpen ? "grid min-w-0 gap-3 xl:grid-cols-[220px_minmax(0,1fr)]" : "min-w-0"}>
        {listOpen ? (
          <div className="min-w-0 space-y-2">
            <div role="tablist" aria-label="目录视图" className="flex gap-1">
              <Button size="sm" variant={sidebar === "documents" ? "default" : "outline"}
                role="tab" aria-selected={sidebar === "documents"} onClick={() => setSidebar("documents")}>文书目录</Button>
              <Button size="sm" variant={sidebar === "pages" ? "default" : "outline"}
                role="tab" aria-selected={sidebar === "pages"} onClick={() => setSidebar("pages")}>页面</Button>
            </div>
            {sidebar === "documents" ? (
              <RecordDirectory directory={directory} loading={directoryLoading} error={directoryError} onLocate={locateDocument} />
            ) : (
              <PageList pages={pages} allPages={allPages} total={total} filter={filter} page={page} offset={offset}
                onPage={changePage} onFilter={onFilter}
                onMore={() => setOffset((value) => value + PAGE_BATCH)}
                onPrevious={() => setOffset((value) => Math.max(0, value - PAGE_BATCH))} />
            )}
          </div>
        ) : null}
        <div aria-label={mode === "compare" ? "原件与转录对照" : undefined}
          className={mode === "compare" ? "grid min-w-0 items-start gap-3 xl:grid-cols-2" : "min-w-0"}>
          {mode !== "transcript" ? (
            <RecordReader versionId={versionId} page={page} pageCount={pageCount}
              onPage={changePage} selectedUnit={currentSelected} pageQuality={currentContent?.page} />
          ) : null}
          {mode !== "original" ? (
            <div className="min-w-0">
              {contentError ? (
                <div role="alert" className="rounded-lg border border-border p-4 text-sm">
                  转录暂时无法读取：{contentError}
                  <Button variant="outline" size="sm" onClick={() => setReload((value) => value + 1)}>重试</Button>
                </div>
              ) : currentContent ? (
                <RecordTranscript content={currentContent} selectedId={currentSelected?.unit_id ?? null}
                  onSelect={(unit) => {
                    setTarget({ page, unitId: unit.unit_id });
                    setSelected(unit);
                    if (mode === "transcript") { setListOpen(false); setMode("compare"); }
                  }}
                  onTable={(unit) => { tableTrigger.current = document.activeElement as HTMLElement; setTable(unit); }}
                  onOriginal={() => setMode("original")}
                  onRetry={() => void retryPage()} retrying={retrying} canRetry={canRetry} />
              ) : <p role="status" className="rounded-lg border border-border p-4 text-sm">正在读取第 {page} 页转录…</p>}
              {retryError ? <p role="alert" className="mt-2 text-sm text-destructive">{retryError}</p> : null}
            </div>
          ) : null}
        </div>
      </div>
      {table ? <RecordTableViewer versionId={versionId} unit={table} onClose={() => {
        setTable(null); window.setTimeout(() => tableTrigger.current?.focus(), 0);
      }} /> : null}
    </section>
  );
}


type WorkspaceProps = React.ComponentProps<typeof PdfRecordWorkspace> & {
  sourceKind?: "pdf" | "mda_medcase"; detailId?: string | null; parseRunId?: string; highlightStart?: number; highlightEnd?: number;
  showEmptySourceMessage?: boolean; canReadRaw?: boolean;
  hasPublished?: boolean; progress?: PatientRecordProgress | null; explicitPage?: boolean;
  onSnapshotLocation?: (detailId: string, unitId?: string, start?: number, end?: number) => void;
};

function PdfRecordOverview(props: WorkspaceProps) {
  const [open, setOpen] = useState(Boolean(props.initialUnitId || props.explicitPage || props.filter !== "all"));
  const [source, setSource] = useState<PatientRecordFactSource | null>(null);
  const trigger = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (props.initialUnitId || props.explicitPage || props.filter !== "all" || props.originalRequest) setOpen(true);
  }, [props.initialUnitId, props.explicitPage, props.filter, props.originalRequest]);
  useEffect(() => { setSource(null); }, [props.progress?.facts?.status, props.progress?.updated_at]);
  return <div className="space-y-3">
    <RecordFacts versionId={props.versionId} hasPublished={props.hasPublished} progress={props.progress} onOrganized={props.onRetry}
      onPage={page => { setOpen(true); props.onPage(page); }}
      onLocate={item => {
        if (item.version_id !== props.versionId || !item.page_no) return;
        trigger.current = document.activeElement as HTMLElement;
        setSource(item);
      }} />
    <details className="space-y-3 rounded-lg border border-border bg-card p-3" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer text-primary">文书原文</summary>
      {open ? <PdfRecordWorkspace {...props} /> : null}
    </details>
    <Dialog open={Boolean(source)} onOpenChange={value => { if (!value) setSource(null); }}>
      {source?.page_no ? <DialogContent aria-describedby={undefined} className="max-h-[85vh] overflow-auto lg:max-w-6xl" onCloseAutoFocus={event => {
        event.preventDefault();
        trigger.current?.focus();
      }}>
        <DialogTitle>{source.document_type || "来源原文"} · 第 {source.page_no} 页</DialogTitle>
        <PdfFactSource props={props} source={source} />
      </DialogContent> : null}
    </Dialog>
  </div>;
}

function PdfFactSource({ props, source }: { props: WorkspaceProps; source: PatientRecordFactSource }) {
  const [page, setPage] = useState(source.page_no!);
  return <PdfRecordWorkspace {...props} page={page} onPage={setPage} onLocateUnit={undefined}
    originalRequest={0} initialUnitId={page === source.page_no && source.can_highlight ? source.unit_id : null} />;
}

export function RecordWorkspace(props: WorkspaceProps) {
  return props.sourceKind === "mda_medcase" ? <RecordSnapshotReader versionId={props.versionId}
    parseRunId={props.parseRunId}
    detailId={props.detailId} unitId={props.initialUnitId} highlightStart={props.highlightStart} highlightEnd={props.highlightEnd}
    hasPublished={props.hasPublished} progress={props.progress} onOrganized={props.onRetry} canReadRaw={props.canReadRaw} refreshKey={props.refreshKey}
    showEmptySourceMessage={props.showEmptySourceMessage} onLocation={props.onSnapshotLocation} /> : <PdfRecordOverview {...props} />;
}
