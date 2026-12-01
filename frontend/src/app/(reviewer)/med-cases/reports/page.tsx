'use client';

/**
 * 智能体报告：病案批量任务产生的单项智能体结果与患者综合报告统一浏览。
 * 页面逻辑照 chocwell-yaozhiyun-platform 的 MedCaseReports.tsx；两类报告都只读
 * mda_medcase_result（report_kind 区分综合/单项），按任务创建人隔离。
 * 药师审核：AI 原文（content）始终保留，药师改过的正文存 reviewed_content，
 * status 0=草稿、1=已审核（发布后变为已审核）。
 * 支持 ?report_id=&report_kind= 直接打开报告，?job_id=&job_item_id= 限定范围。
 * 点「查看」也把报告 id 和类型写回地址栏，关闭时只清掉这两个参数。
 */
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import {
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Check,
  ChevronDown,
  ChevronUp,
  ClipboardCheck,
  Download,
  Eye,
  FileText,
  Loader2,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import { toast } from 'sonner';

import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';
import {
  ReportMarkdown,
} from '@/components/medcases/ReportCitationCards';
import { formatBeijing } from '@/components/medcases/my-skills';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { CopyableId } from '@/components/ui/CopyableId';
import { DataTablePagination } from '@/components/ui/data-table-pagination';
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { TableFrame } from '@/components/ui/table-frame';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';
import {
  deleteMedcaseReport,
  getMedcaseReport,
  listMedcaseReports,
  reviewMedcaseReport,
  updateMedcaseReportRemark,
  type MedcaseReportDetail,
  type MedcaseReportRecord,
} from "@/lib/hospital-api";
import {
  downloadBlob,
  markdownToWordHtml,
  wrapWordHtml,
} from '@/lib/artifact-export';
import { cn } from '@/lib/utils';
import './report.css';

type SortDir = 'asc' | 'desc';
type ReportKind = 'word' | 'markdown';
type ViewTab = 'draft' | 'reviewed';

const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];

/* 左起宽度累加：# 3.5rem、类型 6.5rem、状态 5rem、病案号 9rem，姓名从 24rem 起。
   宽度锁死，sticky 的 left 才能和列对齐。序号列一并固定，避免滚到类型列下面。 */
const PIN_INDEX = 'report-pin left-0 w-14 min-w-14 max-w-14';
const PIN_KIND = 'report-pin left-14 w-[6.5rem] min-w-[6.5rem] max-w-[6.5rem]';
const PIN_STATUS = 'report-pin left-40 w-20 min-w-20 max-w-20';
const PIN_CODE = 'report-pin left-60 w-36 min-w-36 max-w-36';
const PIN_NAME =
  'report-pin report-pin-left left-96 w-28 min-w-28 max-w-28';
const PIN_ACTIONS =
  'report-pin report-pin-right right-0 w-[12.5rem] min-w-[12.5rem] max-w-[12.5rem]';

const EMPTY_FILTERS = {
  mine: false,
  mcid: '',
  title: '',
  remark: '',
  agent_name: '',
  created_from: '',
  created_to: '',
};
type Filters = typeof EMPTY_FILTERS;

const errorMessage = (error: unknown, fallback: string) =>
  (error instanceof Error && error.message) || fallback;

const reportCode = (row: Pick<MedcaseReportRecord, 'mc_code' | 'mcid'>) =>
  (row.mc_code || row.mcid || '').trim();

const reportRowKey = (row: Pick<MedcaseReportRecord, 'id' | 'report_kind'>) =>
  `${row.report_kind}-${row.id}`;

/** 审核状态：1=已审核，其余一律当草稿。 */
const isReviewed = (row: Pick<MedcaseReportRecord, 'status'>) =>
  row.status === 1;

/** 对外下载/展示优先用药师审核过的正文，没有就退回 AI 原文。 */
const effectiveContent = (
  detail: Pick<MedcaseReportDetail, 'content' | 'reviewed_content'> | null,
) => (detail?.reviewed_content || detail?.content || '').trim();

function reportFileTitle(title?: string | null) {
  return (
    (title || '智能体报告')
      .replace(/[\\/:*?"<>|]/g, '_')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 80) || '智能体报告'
  );
}

function downloadMarkdown(content: string, title?: string | null) {
  const text = String(content || '').trim();
  if (!text) throw new Error('暂无报告内容');
  downloadBlob(
    new Blob([text], { type: 'text/markdown;charset=utf-8' }),
    `${reportFileTitle(title)}_${new Date().toISOString().split('T')[0]}.md`,
  );
}

function downloadWord(content: string, title?: string | null) {
  const text = String(content || '').trim();
  if (!text) throw new Error('暂无报告内容');
  const html = wrapWordHtml(markdownToWordHtml(text), reportFileTitle(title));
  downloadBlob(
    new Blob(['\ufeff' + html], { type: 'application/msword' }),
    `${reportFileTitle(title)}.doc`,
  );
}

function StatusBadge({ row }: { row: Pick<MedcaseReportRecord, 'status'> }) {
  return isReviewed(row) ? (
    <Badge variant="success">已审核</Badge>
  ) : (
    <Badge variant="warning">草稿</Badge>
  );
}

function ReportsPageContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // 支持 ?id=xxx（简洁）/ ?report_id=xxx（兼容旧链接）。报告 id 即主键，
  // 不给 report_kind 时后端按主键直接命中，无需调用方知道类型。
  const requestedReport =
    searchParams.get('id') || searchParams.get('report_id') || '';
  const requestedKind =
    searchParams.get('report_kind') === 'item'
      ? 'item'
      : searchParams.get('report_kind') === 'summary'
        ? 'summary'
        : undefined;
  const jobId = searchParams.get('job_id') || '';
  const jobItemId = searchParams.get('job_item_id') || '';

  const [draftFilters, setDraftFilters] = useState<Filters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<Filters>(EMPTY_FILTERS);
  const [filtersCollapsed, setFiltersCollapsed] = useState(true);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [orderBy, setOrderBy] = useState('created_at');
  const [orderDir, setOrderDir] = useState<SortDir>('desc');
  const [rows, setRows] = useState<MedcaseReportRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [viewing, setViewing] = useState<MedcaseReportDetail | null>(null);
  const [viewLoading, setViewLoading] = useState(false);
  const [viewTab, setViewTab] = useState<ViewTab>('draft');
  const [downloading, setDownloading] = useState<{
    id: string;
    kind: ReportKind;
  } | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewRow, setReviewRow] = useState<MedcaseReportRecord | null>(null);
  const [reviewDetail, setReviewDetail] = useState<MedcaseReportDetail | null>(
    null,
  );
  const [reviewText, setReviewText] = useState('');
  const [reviewPreview, setReviewPreview] = useState(false);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewSaving, setReviewSaving] = useState<'draft' | 'publish' | null>(
    null,
  );
  const [deletingReport, setDeletingReport] =
    useState<MedcaseReportRecord | null>(null);
  const [deleteSaving, setDeleteSaving] = useState(false);
  const [remarkEditing, setRemarkEditing] = useState<string | null>(null);
  const [remarkDraft, setRemarkDraft] = useState('');
  const [remarkSaving, setRemarkSaving] = useState(false);
  const loadVersion = useRef(0);
  // 已经展开的报告 id：点「查看」时列表行可直接用，不必再拉一次。
  const viewOpenedFor = useRef('');

  useEffect(() => {
    document.title = '智能体报告';
  }, []);

  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    setLoading(true);
    try {
      const res = await listMedcaseReports({
        ...appliedFilters,
        job_id: jobId,
        job_item_id: jobItemId,
        page,
        page_size: pageSize,
        order_by: orderBy,
        order_dir: orderDir,
      });
      if (version !== loadVersion.current) return;
      setRows(res.items || []);
      setTotal(Number(res.total || 0));
    } catch (error) {
      if (version === loadVersion.current)
        toast.error(errorMessage(error, '加载报告失败'));
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  }, [appliedFilters, jobId, jobItemId, page, pageSize, orderBy, orderDir]);

  useEffect(() => {
    void load();
    return () => {
      loadVersion.current += 1;
    };
  }, [load]);

  useEffect(() => {
    if (!requestedReport || viewOpenedFor.current === requestedReport) return;
    let cancelled = false;
    setViewLoading(true);
    getMedcaseReport(requestedReport, requestedKind)
      .then((detail) => {
        if (cancelled) return;
        viewOpenedFor.current = requestedReport;
        setViewing(detail);
        setViewTab(detail.reviewed_content ? 'reviewed' : 'draft');
      })
      .catch((error) => {
        if (!cancelled) toast.error(errorMessage(error, '加载报告详情失败'));
      })
      .finally(() => {
        if (!cancelled) setViewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [requestedReport, requestedKind]);

  const applySearch = () => {
    setPage(1);
    setAppliedFilters({ ...draftFilters });
  };

  const resetSearch = () => {
    setDraftFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
    setPage(1);
  };

  const toggleSort = (column: string) => {
    if (orderBy === column) {
      setOrderDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setOrderBy(column);
      setOrderDir('desc');
    }
    setPage(1);
  };

  // 地址栏只带当前打开的报告，job_id / job_item_id 等其他参数原样保留。
  const reportUrl = (id?: string, kind?: 'item' | 'summary') => {
    const next = new URLSearchParams(searchParams.toString());
    next.delete('report_id');
    if (id) {
      next.set('id', id);
      if (kind) next.set('report_kind', kind);
      else next.delete('report_kind');
    } else {
      next.delete('id');
      next.delete('report_kind');
    }
    const query = next.toString();
    return query ? `${pathname}?${query}` : pathname;
  };

  const openView = async (row: MedcaseReportRecord) => {
    viewOpenedFor.current = row.id;
    setViewing({ ...row, content: null, reviewed_content: null });
    setViewTab('draft');
    setViewLoading(true);
    router.replace(reportUrl(row.id, row.report_kind));
    try {
      const detail = await getMedcaseReport(row.id, row.report_kind);
      setViewing(detail || { ...row, content: null, reviewed_content: null });
      setViewTab(detail?.reviewed_content ? 'reviewed' : 'draft');
    } catch (error) {
      toast.error(errorMessage(error, '加载报告详情失败'));
      setViewing(null);
      router.replace(reportUrl());
    } finally {
      setViewLoading(false);
    }
  };

  const closeView = () => {
    setViewing(null);
    if (requestedReport) router.replace(reportUrl());
  };

  const openReview = async (row: MedcaseReportRecord) => {
    setReviewRow(row);
    setReviewDetail(null);
    setReviewText('');
    setReviewPreview(false);
    setReviewOpen(true);
    setReviewLoading(true);
    try {
      const detail = await getMedcaseReport(row.id, row.report_kind);
      setReviewDetail(detail);
      setReviewText(detail.reviewed_content || detail.content || '');
    } catch (error) {
      toast.error(errorMessage(error, '加载报告内容失败'));
      setReviewOpen(false);
    } finally {
      setReviewLoading(false);
    }
  };

  const saveReview = async (publish: boolean) => {
    const detail = reviewDetail;
    if (!detail) return;
    const text = reviewText.trim();
    if (!text) {
      toast.error('审核内容不能为空');
      return;
    }
    setReviewSaving(publish ? 'publish' : 'draft');
    try {
      const updated = await reviewMedcaseReport(
        detail.id,
        { content: text, publish },
        detail.report_kind,
      );
      setReviewDetail(updated);
      setReviewText(updated.reviewed_content || text);
      setRows((prev) =>
        prev.map((row) =>
          row.id === detail.id && row.report_kind === detail.report_kind
            ? { ...row, status: publish ? 1 : 0 }
            : row,
        ),
      );
      setViewing((prev) =>
        prev && prev.id === detail.id && prev.report_kind === detail.report_kind
          ? {
              ...prev,
              status: publish ? 1 : 0,
              reviewed_content: updated.reviewed_content,
            }
          : prev,
      );
      if (publish) {
        setReviewOpen(false);
        toast.success('已发布，状态改为已审核');
      } else {
        toast.success('已保存，状态仍是草稿');
      }
    } catch (error) {
      toast.error(errorMessage(error, publish ? '发布失败' : '保存失败'));
    } finally {
      setReviewSaving(null);
    }
  };

  const startRemarkEdit = (row: MedcaseReportRecord) => {
    setRemarkEditing(reportRowKey(row));
    setRemarkDraft(row.remark || '');
  };

  const cancelRemarkEdit = () => {
    setRemarkEditing(null);
    setRemarkDraft('');
  };

  const saveRemark = async (row: MedcaseReportRecord) => {
    if (remarkSaving) return;
    setRemarkSaving(true);
    try {
      const updated = await updateMedcaseReportRemark(
        row.id,
        { remark: remarkDraft },
        row.report_kind,
      );
      setRows((prev) =>
        prev.map((item) =>
          reportRowKey(item) === reportRowKey(row)
            ? { ...item, remark: updated.remark }
            : item,
        ),
      );
      setViewing((prev) =>
        prev && reportRowKey(prev) === reportRowKey(row)
          ? { ...prev, remark: updated.remark }
          : prev,
      );
      setRemarkEditing(null);
      toast.success('备注已保存');
    } catch (error) {
      toast.error(errorMessage(error, '保存备注失败'));
    } finally {
      setRemarkSaving(false);
    }
  };

  const deleteReport = async () => {
    const row = deletingReport;
    if (!row) return;
    setDeleteSaving(true);
    try {
      await deleteMedcaseReport(row.id, row.report_kind);
      setViewing((prev) =>
        prev && prev.id === row.id && prev.report_kind === row.report_kind
          ? null
          : prev,
      );
      setDeletingReport(null);
      toast.success('报告已删除');
      // 删的是本页最后一条时退回上一页，否则原地刷新。
      if (rows.length === 1 && page > 1) setPage(page - 1);
      else await load();
    } catch (error) {
      toast.error(errorMessage(error, '删除报告失败'));
    } finally {
      setDeleteSaving(false);
    }
  };

  const downloadReport = async (row: MedcaseReportRecord, kind: ReportKind) => {
    setDownloading({ id: row.id, kind });
    try {
      const cached = viewing?.id === row.id && viewing.content ? viewing : null;
      const detail =
        cached || (await getMedcaseReport(row.id, row.report_kind));
      const text = effectiveContent(detail);
      if (!text) throw new Error('暂无报告内容');
      if (kind === 'word') downloadWord(text, detail.title || row.title);
      else downloadMarkdown(text, detail.title || row.title);
    } catch (error) {
      toast.error(
        errorMessage(
          error,
          kind === 'word' ? '下载 Word 失败' : '下载 Markdown 失败',
        ),
      );
    } finally {
      setDownloading(null);
    }
  };

  const SortIcon = ({ column }: { column: string }) => {
    if (orderBy !== column)
      return <ArrowUpDown className="ml-1 inline h-3 w-3 opacity-40" />;
    return orderDir === 'asc' ? (
      <ArrowUp className="ml-1 inline h-3 w-3 text-primary" />
    ) : (
      <ArrowDown className="ml-1 inline h-3 w-3 text-primary" />
    );
  };

  return (
    <>
      <Header breadcrumbs={[{ label: '工作台' }, { label: '智能体报告' }]} />
      <Main fixed className="max-w-none">
        {(jobId || jobItemId) && (
          <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
            当前仅显示
            {jobId ? (
              <span className="font-mono text-foreground">任务 {jobId}</span>
            ) : null}
            {jobItemId ? (
              <span className="font-mono text-foreground">
                明细 {jobItemId}
              </span>
            ) : null}
            产生的报告
            <Link
              href="/med-cases/reports"
              className="ml-auto text-primary hover:underline"
            >
              查看全部报告
            </Link>
          </div>
        )}

        <div className="flex min-h-0 flex-col overflow-hidden rounded-md border bg-card shadow-sm">
          <form
            className="shrink-0 border-b px-4 py-3"
            onSubmit={(event) => {
              event.preventDefault();
              applySearch();
            }}
          >
            <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-2 xl:grid-cols-3">
              <FilterField label="我的">
                <div className="flex h-8 items-center gap-2">
                  <Switch
                    checked={draftFilters.mine}
                    aria-label="仅看我的报告"
                    onCheckedChange={(checked) =>
                      setDraftFilters((prev) => ({ ...prev, mine: checked }))
                    }
                  />
                  <span className="text-xs text-muted-foreground">
                    仅看我的报告
                  </span>
                </div>
              </FilterField>
              <FilterField label="病案号">
                <Input
                  value={draftFilters.mcid}
                  placeholder="请输入病案号"
                  className="h-8 text-xs"
                  onChange={(event) =>
                    setDraftFilters((prev) => ({
                      ...prev,
                      mcid: event.target.value,
                    }))
                  }
                />
              </FilterField>
              <FilterField label="报告标题">
                <Input
                  value={draftFilters.title}
                  placeholder="请输入报告标题"
                  className="h-8 text-xs"
                  onChange={(event) =>
                    setDraftFilters((prev) => ({
                      ...prev,
                      title: event.target.value,
                    }))
                  }
                />
              </FilterField>
              <FilterField label="备注">
                <Input
                  value={draftFilters.remark}
                  placeholder="请输入备注"
                  className="h-8 text-xs"
                  onChange={(event) =>
                    setDraftFilters((prev) => ({
                      ...prev,
                      remark: event.target.value,
                    }))
                  }
                />
              </FilterField>
            </div>

            {!filtersCollapsed && (
              <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                <FilterField label="智能体名称">
                  <Input
                    value={draftFilters.agent_name}
                    placeholder="请输入智能体名称"
                    className="h-8 text-xs"
                    onChange={(event) =>
                      setDraftFilters((prev) => ({
                        ...prev,
                        agent_name: event.target.value,
                      }))
                    }
                  />
                </FilterField>
                <FilterField label="创建时间">
                  <DateRange
                    from={draftFilters.created_from}
                    to={draftFilters.created_to}
                    onFrom={(value) =>
                      setDraftFilters((prev) => ({
                        ...prev,
                        created_from: value,
                      }))
                    }
                    onTo={(value) =>
                      setDraftFilters((prev) => ({
                        ...prev,
                        created_to: value,
                      }))
                    }
                  />
                </FilterField>
              </div>
            )}

            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button type="submit" size="sm" className="h-8">
                <Search className="h-3.5 w-3.5" />
                查询
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-8"
                onClick={resetSearch}
              >
                <RotateCcw className="h-3.5 w-3.5" />
                重置
              </Button>
              <button
                type="button"
                className="inline-flex items-center gap-1 text-sm text-primary"
                onClick={() => setFiltersCollapsed((prev) => !prev)}
              >
                {filtersCollapsed ? '展开' : '收起'}
                {filtersCollapsed ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronUp className="h-4 w-4" />
                )}
              </button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="ml-auto h-8"
                disabled={loading}
                onClick={() => void load()}
              >
                {loading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                刷新
              </Button>
            </div>
          </form>

          <TableFrame fill className="report-list">
            <Table className="w-max min-w-full border-separate border-spacing-0 [&_td]:border-b [&_td]:border-faint [&_th]:border-b [&_th]:border-faint [&_tr]:border-0">
              <TableHeader className="bg-card">
                <TableRow className="hover:bg-transparent">
                  <TableHead className={cn('px-2 py-2 text-xs', PIN_INDEX)}>
                    #
                  </TableHead>
                  <TableHead className={cn('px-2 py-2 text-xs', PIN_KIND)}>
                    类型
                  </TableHead>
                  <TableHead className={cn('px-2 py-2 text-xs', PIN_STATUS)}>
                    状态
                  </TableHead>
                  <SortableHead
                    label="病案号"
                    column="mc_code"
                    onSort={toggleSort}
                    icon={<SortIcon column="mc_code" />}
                    className={PIN_CODE}
                  />
                  <SortableHead
                    label="病案姓名"
                    column="patient_name"
                    onSort={toggleSort}
                    icon={<SortIcon column="patient_name" />}
                    className={PIN_NAME}
                  />
                  <SortableHead
                    label="报告标题"
                    column="title"
                    onSort={toggleSort}
                    icon={<SortIcon column="title" />}
                  />
                  <SortableHead
                    label="创建时间"
                    column="created_at"
                    onSort={toggleSort}
                    icon={<SortIcon column="created_at" />}
                  />
                  <SortableHead
                    label="创建人"
                    column="created_by_name"
                    onSort={toggleSort}
                    icon={<SortIcon column="created_by_name" />}
                  />
                  <SortableHead
                    label="智能体"
                    column="agent_name"
                    onSort={toggleSort}
                    icon={<SortIcon column="agent_name" />}
                  />
                  <TableHead className="whitespace-nowrap px-3 py-2 text-xs">
                    ID
                  </TableHead>
                  <TableHead className="w-[220px] min-w-[220px] max-w-[220px] px-3 py-2 text-xs">
                    备注
                  </TableHead>
                  <TableHead className={cn('px-2 py-2 text-xs', PIN_ACTIONS)}>
                    操作
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading && rows.length === 0 ? (
                  <TableRow>
                    <TableCell
                      colSpan={12}
                      className="h-40 text-center text-muted-foreground"
                    >
                      <Loader2 className="mx-auto h-5 w-5 animate-spin" />
                    </TableCell>
                  </TableRow>
                ) : rows.length === 0 ? (
                  <TableRow>
                    <TableCell
                      colSpan={12}
                      className="h-40 text-center text-sm text-muted-foreground"
                    >
                      暂无报告，可调整筛选条件后再查询
                    </TableCell>
                  </TableRow>
                ) : (
                  rows.map((row, index) => (
                    <TableRow key={reportRowKey(row)}>
                      <TableCell
                        className={cn(
                          'px-2 py-2 text-xs text-muted-foreground',
                          PIN_INDEX,
                        )}
                      >
                        {(page - 1) * pageSize + index + 1}
                      </TableCell>
                      <TableCell className={cn('px-2 py-2', PIN_KIND)}>
                        <Badge
                          variant="secondary"
                          className={cn(
                            'font-normal',
                            row.report_kind === 'summary'
                              ? 'bg-violet-50 text-violet-700'
                              : 'bg-sky-50 text-sky-700',
                          )}
                        >
                          {row.report_kind === 'summary'
                            ? '综合报告'
                            : '单项报告'}
                        </Badge>
                      </TableCell>
                      <TableCell className={cn('px-2 py-2', PIN_STATUS)}>
                        <StatusBadge row={row} />
                      </TableCell>
                      <TableCell
                        className={cn(
                          'truncate px-2 py-2 font-mono text-xs',
                          PIN_CODE,
                        )}
                        title={reportCode(row)}
                      >
                        {reportCode(row) || '-'}
                      </TableCell>
                      <TableCell
                        className={cn('truncate px-2 py-2 text-sm', PIN_NAME)}
                        title={row.patient_name || ''}
                      >
                        {row.patient_name || '-'}
                      </TableCell>
                      <TableCell
                        className="whitespace-nowrap px-3 py-2 text-sm"
                        title={row.title || ''}
                      >
                        {row.title || '-'}
                      </TableCell>
                      <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                        {formatBeijing(row.created_at)}
                      </TableCell>
                      <TableCell className="whitespace-nowrap px-3 py-2 font-mono text-xs">
                        {row.created_by_name || row.created_by || '-'}
                      </TableCell>
                      <TableCell
                        className="whitespace-nowrap px-3 py-2 text-sm"
                        title={row.agent_name || row.agent_id || ''}
                      >
                        {row.agent_name || row.agent_id || '-'}
                      </TableCell>
                      <TableCell className="whitespace-nowrap px-3 py-2">
                        <CopyableId value={row.id} />
                      </TableCell>
                      <TableCell className="w-[220px] min-w-[220px] max-w-[220px] px-3 py-2 text-xs">
                        {remarkEditing === reportRowKey(row) ? (
                          <div className="flex items-center gap-1">
                            <Input
                              autoFocus
                              value={remarkDraft}
                              maxLength={2000}
                              placeholder="请输入备注"
                              className="h-7 min-w-[120px] flex-1 text-xs"
                              disabled={remarkSaving}
                              onChange={(event) =>
                                setRemarkDraft(event.target.value)
                              }
                              onKeyDown={(event) => {
                                if (event.key === 'Enter') {
                                  event.preventDefault();
                                  void saveRemark(row);
                                }
                                if (event.key === 'Escape' && !remarkSaving)
                                  cancelRemarkEdit();
                              }}
                            />
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-7 w-7 shrink-0 p-0"
                              aria-label="保存备注"
                              title="保存"
                              disabled={remarkSaving}
                              onClick={() => void saveRemark(row)}
                            >
                              {remarkSaving ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Check className="h-3.5 w-3.5" />
                              )}
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-7 w-7 shrink-0 p-0"
                              aria-label="取消编辑备注"
                              title="取消"
                              disabled={remarkSaving}
                              onClick={cancelRemarkEdit}
                            >
                              <X className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="group flex w-full items-center gap-1 text-left text-xs hover:text-primary"
                            title={row.remark || '点击添加备注'}
                            onClick={() => startRemarkEdit(row)}
                          >
                            <span className="min-w-0 flex-1 truncate">
                              {row.remark || (
                                <span className="text-muted-foreground">—</span>
                              )}
                            </span>
                            <Pencil className="h-3 w-3 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100" />
                          </button>
                        )}
                      </TableCell>
                      <TableCell className={cn('px-2 py-2', PIN_ACTIONS)}>
                        <div className="flex items-center justify-end gap-1 whitespace-nowrap">
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-7 px-2 text-primary"
                            onClick={() => void openView(row)}
                          >
                            <Eye className="h-3.5 w-3.5" />
                            查看
                          </Button>
                          <Button
                            size="sm"
                            variant={isReviewed(row) ? 'outline' : 'default'}
                            className="h-7 px-2"
                            onClick={() => void openReview(row)}
                          >
                            <ClipboardCheck className="h-3.5 w-3.5" />
                            {isReviewed(row) ? '复审' : '审核'}
                          </Button>
                          <DropdownMenu modal={false}>
                            <DropdownMenuTrigger asChild>
                              <Button
                                size="sm"
                                variant="ghost"
                                className="h-7 w-7 p-0"
                                aria-label={`更多操作：${row.title || row.id}`}
                                disabled={downloading !== null}
                              >
                                {downloading?.id === row.id ? (
                                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                ) : (
                                  <MoreHorizontal className="h-4 w-4" />
                                )}
                              </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end" className="w-40">
                              <DropdownMenuItem
                                onSelect={() =>
                                  void downloadReport(row, 'markdown')
                                }
                              >
                                <FileText className="h-4 w-4" />
                                下载 Markdown
                              </DropdownMenuItem>
                              <DropdownMenuItem
                                onSelect={() =>
                                  void downloadReport(row, 'word')
                                }
                              >
                                <Download className="h-4 w-4" />
                                下载 Word
                              </DropdownMenuItem>
                              {row.result_id ? (
                                <DropdownMenuItem
                                  onSelect={() =>
                                    window.open(
                                      `/skill-runs/${encodeURIComponent(row.result_id || '')}`,
                                      '_blank',
                                      'noopener',
                                    )
                                  }
                                >
                                  <ClipboardCheck className="h-4 w-4" />
                                  运行详情
                                </DropdownMenuItem>
                              ) : null}
                              <DropdownMenuItem
                                className="text-destructive focus:text-destructive"
                                onSelect={() => setDeletingReport(row)}
                              >
                                <Trash2 className="h-4 w-4" />
                                删除报告
                              </DropdownMenuItem>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </TableFrame>

          <div className="shrink-0 border-t px-4">
            <DataTablePagination
              page={page}
              pageSize={pageSize}
              total={total}
              onPageChange={setPage}
              onPageSizeChange={(size) => {
                setPageSize(size);
                setPage(1);
              }}
              pageSizeOptions={PAGE_SIZE_OPTIONS}
            />
          </div>
        </div>
      </Main>

      <Dialog
        open={!!viewing || viewLoading}
        onOpenChange={(open) => !open && closeView()}
      >
        <DialogContent className="flex max-h-[92vh] flex-col sm:max-w-[1200px]">
          <DialogHeader className="shrink-0 text-left">
            <DialogTitle className="break-words pr-6">
              {viewing?.title || '智能体报告'}
            </DialogTitle>
            {viewing ? (
              <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                <StatusBadge row={viewing} />
                <span>{reportCode(viewing) || '-'}</span>
                <span>{viewing.patient_name || '-'}</span>
                <span>{formatBeijing(viewing.created_at)}</span>
              </div>
            ) : null}
          </DialogHeader>
          <div className="min-h-0 flex-1 overflow-auto">
            {viewLoading ? (
              <div className="flex h-40 items-center justify-center text-muted-foreground">
                <Loader2 className="h-5 w-5 animate-spin" />
              </div>
            ) : (
              <>
                <Tabs
                  value={viewTab}
                  onValueChange={(value) => setViewTab(value as ViewTab)}
                  className="min-h-0"
                >
                  <TabsList className="mb-2">
                    <TabsTrigger value="reviewed">药师审核内容</TabsTrigger>
                    <TabsTrigger value="draft">AI 草稿</TabsTrigger>
                  </TabsList>
                  <TabsContent value="reviewed">
                    {viewing?.reviewed_content ? (
                      <ReportMarkdown
                        content={viewing.reviewed_content}
                        sources={viewing.sources_json}
                        className="rounded-lg border bg-card px-5 py-4"
                      />
                    ) : (
                      <div className="rounded-md border bg-muted/40 p-6 text-center text-sm text-muted-foreground">
                        药师还没有审核这份报告，可以直接点下方「去审核」开始
                      </div>
                    )}
                  </TabsContent>
                  <TabsContent value="draft">
                    {viewing?.content ? (
                      <ReportMarkdown
                        content={viewing.content}
                        sources={viewing.sources_json}
                        className="rounded-lg border bg-card px-5 py-4"
                      />
                    ) : (
                      <div className="rounded-md border bg-muted/40 p-6 text-center text-sm text-muted-foreground">
                        暂无报告内容
                      </div>
                    )}
                  </TabsContent>
                </Tabs>
              </>
            )}
          </div>
          <DialogFooter className="shrink-0">
            <Button
              variant="outline"
              disabled={
                downloading !== null ||
                viewLoading ||
                !effectiveContent(viewing)
              }
              onClick={() =>
                viewing && void downloadReport(viewing, 'markdown')
              }
            >
              <FileText className="h-4 w-4" />
              {downloading?.kind === 'markdown' ? '生成中…' : '下载 Markdown'}
            </Button>
            <Button
              disabled={
                downloading !== null ||
                viewLoading ||
                !effectiveContent(viewing)
              }
              onClick={() => viewing && void downloadReport(viewing, 'word')}
            >
              <Download className="h-4 w-4" />
              {downloading?.kind === 'word' ? '生成中…' : '下载 Word'}
            </Button>
            {viewing ? (
              <Button
                variant="outline"
                onClick={() => {
                  closeView();
                  void openReview(viewing);
                }}
              >
                <ClipboardCheck className="h-4 w-4" />
                去审核
              </Button>
            ) : null}
            <Button variant="outline" onClick={closeView}>
              关闭
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={reviewOpen}
        onOpenChange={(open) => {
          if (!open && !reviewSaving) setReviewOpen(false);
        }}
      >
        <DialogContent className="flex h-[86vh] flex-col sm:max-w-[1200px]">
          <DialogHeader className="shrink-0 text-left">
            <DialogTitle className="break-words pr-6">
              药师审核 ·{' '}
              {reviewDetail?.title || reviewRow?.title || '智能体报告'}
            </DialogTitle>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              {reviewDetail ? <StatusBadge row={reviewDetail} /> : null}
              <span>
                {reviewDetail
                  ? reportCode(reviewDetail)
                  : reportCode(reviewRow || { mc_code: null, mcid: null }) ||
                    '-'}
              </span>
              <span>
                {reviewDetail?.patient_name || reviewRow?.patient_name || '-'}
              </span>
              <span className="ml-auto">
                左边是 AI 原文，右边改好后点「发布」，状态就变成已审核
              </span>
            </div>
          </DialogHeader>

          {reviewLoading ? (
            <div className="flex min-h-0 flex-1 items-center justify-center text-muted-foreground">
              <Loader2 className="h-5 w-5 animate-spin" />
            </div>
          ) : (
            <div className="grid min-h-0 flex-1 grid-cols-2 gap-3">
              <section className="flex min-h-0 flex-col overflow-hidden rounded-md border bg-muted/20">
                <div className="shrink-0 border-b px-3 py-2 text-xs font-medium text-muted-foreground">
                  AI 草稿（只读）
                </div>
                <div className="min-h-0 flex-1 overflow-auto p-4">
                  <ReportMarkdown
                    content={reviewDetail?.content || ''}
                    sources={reviewDetail?.sources_json}
                  />
                </div>
              </section>

              <section className="flex min-h-0 flex-col overflow-hidden rounded-md border">
                <div className="flex shrink-0 items-center gap-2 border-b px-3 py-2">
                  <span className="text-xs font-medium">药师审核内容</span>
                  <span className="ml-auto text-xs text-muted-foreground">
                    {reviewText.length} 字
                  </span>
                  <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                    预览
                    <Switch
                      checked={reviewPreview}
                      aria-label="预览审核内容"
                      onCheckedChange={setReviewPreview}
                    />
                  </span>
                </div>
                {reviewPreview ? (
                  <div className="min-h-0 flex-1 overflow-auto p-4">
                    <ReportMarkdown
                      content={reviewText || '（还没有内容）'}
                      sources={reviewDetail?.sources_json}
                    />
                  </div>
                ) : (
                  <Textarea
                    value={reviewText}
                    onChange={(event) => setReviewText(event.target.value)}
                    placeholder="在这里修改给医生看的报告内容，可以直接在 AI 原文上改"
                    className="h-full min-h-0 flex-1 resize-none rounded-none border-0 font-mono text-xs leading-6 shadow-none focus-visible:ring-0"
                  />
                )}
              </section>
            </div>
          )}

          <DialogFooter className="shrink-0">
            <span className="mr-auto text-xs text-muted-foreground">
              保存后仍是草稿；发布后状态变为已审核。
            </span>
            <Button
              variant="outline"
              disabled={reviewSaving !== null}
              onClick={() => setReviewOpen(false)}
            >
              关闭
            </Button>
            <Button
              variant="outline"
              disabled={reviewSaving !== null || reviewLoading}
              onClick={() => void saveReview(false)}
            >
              {reviewSaving === 'draft' ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : null}
              保存草稿
            </Button>
            <Button
              disabled={reviewSaving !== null || reviewLoading}
              onClick={() => void saveReview(true)}
            >
              {reviewSaving === 'publish' ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : null}
              发布
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={!!deletingReport}
        onOpenChange={(open) => {
          if (!open && !deleteSaving) setDeletingReport(null);
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除报告</AlertDialogTitle>
            <AlertDialogDescription>
              确认删除
              {deletingReport?.title ? `「${deletingReport.title}」` : '该报告'}
              ？AI 原文和药师审核内容会一起删除，不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={deleteSaving}>取消</AlertDialogCancel>
            <AlertDialogAction
              disabled={deleteSaving}
              onClick={(event) => {
                event.preventDefault();
                void deleteReport();
              }}
            >
              {deleteSaving ? '删除中…' : '删除'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

function DateRange({
  from,
  to,
  onFrom,
  onTo,
}: {
  from: string;
  to: string;
  onFrom: (value: string) => void;
  onTo: (value: string) => void;
}) {
  return (
    <div className="flex items-center gap-1">
      <Input
        type="date"
        value={from}
        onChange={(event) => onFrom(event.target.value)}
        className="h-8 text-xs"
        aria-label="开始日期"
      />
      <span className="text-xs text-muted-foreground">至</span>
      <Input
        type="date"
        value={to}
        onChange={(event) => onTo(event.target.value)}
        className="h-8 text-xs"
        aria-label="结束日期"
      />
    </div>
  );
}

function FilterField({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="flex items-center gap-2">
      <Label className="w-[4.5rem] shrink-0 whitespace-nowrap text-right text-xs text-muted-foreground">
        {label}
      </Label>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

function SortableHead({
  label,
  column,
  onSort,
  icon,
  className,
}: {
  label: string;
  column: string;
  onSort: (column: string) => void;
  icon: ReactNode;
  className?: string;
}) {
  return (
    <TableHead className={cn('whitespace-nowrap px-3 py-2 text-xs', className)}>
      <button
        type="button"
        className="inline-flex items-center hover:text-foreground"
        onClick={() => onSort(column)}
      >
        {label}
        {icon}
      </button>
    </TableHead>
  );
}

export default function MedCaseReportsPage() {
  return (
    <Suspense fallback={null}>
      <ReportsPageContent />
    </Suspense>
  );
}
