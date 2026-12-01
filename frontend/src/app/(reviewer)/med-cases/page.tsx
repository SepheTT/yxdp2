'use client';

/**
 * 病历管理：mda_medcase_info 的列表 / 筛选 / 排序 / 删除。
 * 页面逻辑照 chocwell-yaozhiyun-platform 的 MedCaseInfo.tsx；
 * 勾选病案可提交智能体 / 智能体组批量任务（BatchJobSubmitDialog）。
 * 本账号读入并整理完成后，才开放智能体任务和病案问答。
 */
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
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
  Bot,
  ChevronDown,
  ChevronUp,
  Loader2,
  MoreHorizontal,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Tag,
  Trash2,
  Users,
} from 'lucide-react';
import { toast } from 'sonner';

import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';
import { BatchJobSubmitDialog } from '@/components/medcases/BatchJobSubmitDialog';
import { MedcaseClinicalDialog } from '@/components/medcases/MedcaseClinicalDialog';
import { MedcaseCategoryTree } from '@/components/medcases/MedcaseCategoryTree';
import { MedcaseReadStatus, medcaseReadError, medcaseReadFailure } from '@/components/medcases/MedcaseAutoRead';
import { MEDCASE_ACTIVE_READ_LABELS, hasUsableMedcaseVersion, isMedcaseReadActive } from '@/components/medcases/medcase-format';
import { useMedcaseCategories } from '@/hooks/useMedcaseCategories';
import {
  assignMedcaseCategories,
  categoryPath,
  MEDCASE_DND_MIME,
} from '@/lib/medcase-categories';
import { Checkbox } from '@/components/ui/checkbox';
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
import { DataTablePagination } from '@/components/ui/data-table-pagination';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { TableFrame } from '@/components/ui/table-frame';
import { BATCH_OBJECT_MAX } from "@/lib/api";
import {
  deleteMedcase,
  getMedcaseWorkspace,
  listMedcases,
  readMedcase,
  readMedcaseBatch,
  type MedcaseAutoRead,
  type MedcaseBatchReadItem,
  type MedcaseRecord,
} from "@/lib/hospital-api";
import { cn } from '@/lib/utils';
import { useAuth } from '@/lib/auth-context';

type SortDir = 'asc' | 'desc';
type CategoryMode = 'replace' | 'add' | 'remove' | 'move';

const OUTPATIENT = 1;
const INPATIENT = 2;
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];
const COLUMN_COUNT = 16;
const TIMESTAMP_COLUMN = 'w-52';
const PIN_CHECKBOX = 'sticky left-0 z-10 w-10';
const PIN_CODE = 'sticky left-10 z-10 w-20 sm:w-32';
const PIN_NAME =
  'sticky left-[7.5rem] z-10 w-16 border-r sm:left-[10.5rem] sm:w-28';
const PIN_ACTIONS = 'sticky right-0 z-10 w-44 border-l sm:w-[23rem]';
const PIN_BODY =
  'bg-card group-hover:bg-surface-hover group-data-[state=selected]:bg-accent';

const EMPTY_FILTERS = {
  mc_code: '',
  patient_name: '',
  created_from: '',
  created_to: '',
  visit_type: '',
  visit_number: '',
  visit_from: '',
  visit_to: '',
  gender: '',
  age_min: '',
  age_max: '',
  department: '',
  diagnosis: '',
  read_status: '',
};
type Filters = typeof EMPTY_FILTERS;

const medcaseCode = (row: MedcaseRecord) =>
  row.mc_code || row.patient_code || '';
const visitTypeLabel = (value: number) =>
  value === INPATIENT ? '住院' : value === OUTPATIENT ? '门诊' : '-';
const formatTime = (value: string | null, withTime = true) => {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, '0');
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  return withTime
    ? `${day} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
    : day;
};
const errorMessage = (error: unknown, fallback: string) =>
  (error instanceof Error && error.message) || fallback;

export default function MedCasesPage() {
  // useSearchParams 在静态预渲染时需要 Suspense 边界。
  return (
    <Suspense fallback={null}>
      <MedCasesPageContent />
    </Suspense>
  );
}

function MedCasesPageContent() {
  const router = useRouter();
  const splitRef = useRef<HTMLDivElement>(null);
  const resizeDrag = useRef<{ pointerId: number; x: number; width: number } | null>(null);
  const [categoryWidth, setCategoryWidth] = useState(264);
  const [resizing, setResizing] = useState(false);
  const categoryMaxWidth = () => Math.max(180, Math.min(420, (splitRef.current?.clientWidth ?? 1068) - 488));
  const resizeCategory = (width: number) => setCategoryWidth(Math.max(180, Math.min(width, categoryMaxWidth())));
  // 支持 ?id=<病案id>：打开后直接展开该病案的详情。
  const requestedId = useSearchParams().get('id') ?? '';
  const { user } = useAuth();
  const userId = user?.user_id;
  const currentUser = useRef(userId);
  currentUser.current = userId;
  const loadVersion = useRef(0);
  const [draftFilters, setDraftFilters] = useState<Filters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<Filters>(EMPTY_FILTERS);
  const [filtersCollapsed, setFiltersCollapsed] = useState(true);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [orderBy, setOrderBy] = useState('created_at');
  const [orderDir, setOrderDir] = useState<SortDir>('desc');
  const [rows, setRows] = useState<MedcaseRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [reading, setReading] = useState<Set<string>>(new Set());
  const [submittingBatch, setSubmittingBatch] = useState(false);
  const [batchResult, setBatchResult] = useState<{
    items: MedcaseBatchReadItem[];
    labels: Map<string, string>;
  } | null>(null);
  const [deleting, setDeleting] = useState<MedcaseRecord | null>(null);
  const [detail, setDetail] = useState<MedcaseRecord | null>(null);
  const detailTrigger = useRef<HTMLButtonElement | null>(null);
  // 已经展开的病案 id：点击详情时列表行可直接用，不必再拉一次。
  const detailOpenedFor = useRef('');
  const [selected, setSelected] = useState<Map<string, MedcaseRecord>>(
    new Map(),
  );
  const [job, setJob] = useState<{
    mode: 'agent' | 'group';
    records: MedcaseRecord[];
  } | null>(null);
  const categories = useMedcaseCategories();
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [assignment, setAssignment] = useState<{
    ids: string[];
    mode: CategoryMode;
    scope?: { id: string; path: string; skipped: number };
    single?: boolean;
  } | null>(null);
  const [assignmentCategories, setAssignmentCategories] = useState<string[]>(
    [],
  );
  const [assigning, setAssigning] = useState(false);
  const assignmentLock = useRef(false);

  const load = useCallback(async (quiet = false) => {
    if (!userId) return;
    const version = ++loadVersion.current;
    if (!quiet) setLoading(true);
    try {
      const res = await listMedcases({
        ...appliedFilters,
        category_id: categoryFilter,
        page,
        page_size: pageSize,
        order_by: orderBy,
        order_dir: orderDir,
      });
      if (version !== loadVersion.current || currentUser.current !== userId) return;
      const nextRows = res.items || [];
      const nextTotal = Number(res.total || 0);
      setRows(nextRows);
      setTotal(nextTotal);
      setSelected((previous) => {
        const refreshed = nextRows.filter((row) => previous.has(row.id));
        if (!refreshed.length) return previous;
        const next = new Map(previous);
        refreshed.forEach((row) => next.set(row.id, row));
        return next;
      });
      const lastPage = Math.max(1, Math.ceil(nextTotal / pageSize));
      if (page > lastPage) setPage(lastPage);
    } catch (error) {
      if (!quiet && version === loadVersion.current && currentUser.current === userId) {
        toast.error(errorMessage(error, '加载病案失败'));
      }
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  }, [appliedFilters, categoryFilter, page, pageSize, orderBy, orderDir, userId]);

  useEffect(() => {
    setRows([]);
    setSelected(new Map());
    setReading(new Set());
    setSubmittingBatch(false);
    setBatchResult(null);
    setJob(null);
    setDetail(null);
    setDeleting(null);
  }, [userId]);

  useEffect(() => {
    void load();
    return () => {
      loadVersion.current += 1;
    };
  }, [load]);

  useEffect(() => {
    if (!userId || !requestedId || detailOpenedFor.current === requestedId) return;
    let cancelled = false;
    getMedcaseWorkspace(requestedId)
      .then((workspace) => {
        if (cancelled) return;
        detailOpenedFor.current = workspace.medcase.id;
        setDetail(workspace.medcase);
      })
      .catch((error) => {
        if (!cancelled) {
          toast.error(errorMessage(error, '病案不存在或无权查看'));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [requestedId, userId]);

  const openDetail = useCallback(
    (row: MedcaseRecord) => {
      detailOpenedFor.current = row.id;
      setDetail(row);
      router.replace(`/med-cases?id=${encodeURIComponent(row.id)}`);
    },
    [router],
  );

  const closeDetail = useCallback(() => {
    setDetail(null);
    if (requestedId) router.replace('/med-cases');
  }, [requestedId, router]);

  const hasActiveRead = rows.some(isMedcaseReadActive);
  useEffect(() => {
    if (!hasActiveRead) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      await load(true);
      if (!cancelled) timer = setTimeout(() => void poll(), 5000);
    };
    timer = setTimeout(() => void poll(), 5000);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [hasActiveRead, load]);

  function applyReadJobs(jobs: Map<string, MedcaseAutoRead>) {
    const update = (current: MedcaseRecord): MedcaseRecord => {
      const job = jobs.get(current.id);
      if (!job) return current;
      // Only the refreshed server projection can confirm a live lease.
      const status = job.status === 'running' ? 'queued' :
        job.status === 'processing' ? 'waiting_processing' : job.status;
      return {
        ...current,
        read_state: {
          detail_count: current.read_state?.detail_count ?? 0,
          version_id: current.read_state?.version_id ?? null,
          encounter_id: current.read_state?.encounter_id ?? null,
          has_version: current.read_state?.has_version ?? false,
          using_previous: hasUsableMedcaseVersion(current),
          status,
          job,
        },
      };
    };
    setRows((previous) => previous.map(update));
    setSelected((previous) => new Map([...previous].map(([id, row]) => [id, update(row)])));
  }

  const startRead = async (row: MedcaseRecord) => {
    if (reading.has(row.id) || isMedcaseReadActive(row)) return;
    const actor = userId;
    setReading((previous) => new Set(previous).add(row.id));
    try {
      const nextJob = await readMedcase(row.id);
      if (currentUser.current !== actor) return;
      applyReadJobs(new Map([[row.id, nextJob]]));
      toast.success('已提交读入，可继续处理其他病案');
      await load(true);
    } catch (error) {
      if (currentUser.current === actor) toast.error(medcaseReadError(error));
    } finally {
      if (currentUser.current === actor) setReading((previous) => {
        const next = new Set(previous); next.delete(row.id); return next;
      });
    }
  };

  const startBatchRead = async () => {
    if (!selected.size || submittingBatch) return;
    if (selected.size > BATCH_OBJECT_MAX) {
      toast.warning(`一次最多读入 ${BATCH_OBJECT_MAX} 份病案，请减少勾选数量`);
      return;
    }
    const actor = userId;
    const labels = new Map([...selected].map(([id, row]) => [id, medcaseCode(row) || '病案']));
    setSubmittingBatch(true);
    try {
      const { items } = await readMedcaseBatch([...labels.keys()]);
      if (currentUser.current !== actor) return;
      const jobs = new Map<string, MedcaseAutoRead>();
      for (const item of items) {
        if (item.job) jobs.set(item.medcase_id, item.job);
      }
      applyReadJobs(jobs);
      setBatchResult({ items, labels });
      await load(true);
    } catch (error) {
      if (currentUser.current === actor) toast.error(medcaseReadError(error));
    } finally {
      if (currentUser.current === actor) setSubmittingBatch(false);
    }
  };

  const applySearch = () => {
    if (
      draftFilters.age_min !== '' &&
      draftFilters.age_max !== '' &&
      Number(draftFilters.age_min) > Number(draftFilters.age_max)
    ) {
      toast.warning('年龄下限不能大于上限');
      return;
    }
    // 换搜索条件不清勾选：可以分几次搜索凑齐要一起提交的病案（“已选 N 个病案”旁可清空）。
    setPage(1);
    setAppliedFilters({ ...draftFilters });
  };

  const resetSearch = () => {
    setDraftFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
    setPage(1);
  };

  const selectCategory = (id: string) => {
    setCategoryFilter(id);
    setPage(1);
  };

  const currentCategory = categories.categories.find(({ id }) => id === categoryFilter);
  const directlySelected = currentCategory
    ? [...selected.values()].filter((row) => row.category_ids?.includes(currentCategory.id))
    : [];

  const openAssignment = (row?: MedcaseRecord) => {
    const ids = row ? [row.id] : [...selected.keys()];
    if (!ids.length) {
      toast.warning('请先勾选病案');
      return;
    }
    setAssignmentCategories(row?.category_ids ?? []);
    setAssignment({ ids, mode: row ? 'replace' : 'add', single: Boolean(row) });
  };

  const openScopedAssignment = (mode: 'remove' | 'move') => {
    if (!currentCategory || !directlySelected.length) return;
    setAssignmentCategories([]);
    setAssignment({
      ids: directlySelected.map(({ id }) => id),
      mode,
      scope: {
        id: currentCategory.id,
        path: categoryPath(categories.categories, currentCategory.id),
        skipped: selected.size - directlySelected.length,
      },
    });
  };

  const saveAssignment = async () => {
    if (!assignment || assignmentLock.current) return;
    assignmentLock.current = true;
    setAssigning(true);
    try {
      const { mode, scope } = assignment;
      await assignMedcaseCategories(
        assignment.ids,
        scope && mode === 'remove' ? [scope.id] : assignmentCategories,
        mode,
        mode === 'move' ? scope?.id : undefined,
      );
      toast.success(
        mode === 'move' ? '已变更病案分类' :
        mode === 'remove' ? '已移出病案分类' : '已更新病案分类',
      );
      if (scope) setSelected(new Map());
      setAssignment(null);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, '设置分类失败'));
    } finally {
      assignmentLock.current = false;
      setAssigning(false);
    }
  };

  const allVisibleSelected =
    rows.length > 0 && rows.every((row) => selected.has(row.id));
  const toggleSelectAll = (checked: boolean) =>
    setSelected((prev) => {
      const next = new Map(prev);
      rows.forEach((row) =>
        checked ? next.set(row.id, row) : next.delete(row.id),
      );
      return next;
    });
  const toggleSelect = (row: MedcaseRecord, checked: boolean) =>
    setSelected((prev) => {
      const next = new Map(prev);
      if (checked) next.set(row.id, row);
      else next.delete(row.id);
      return next;
    });
  const openJob = (mode: 'agent' | 'group', records: MedcaseRecord[]) => {
    if (!records.length) {
      toast.warning('请先勾选病案');
      return;
    }
    const unread = records.filter((row) => !hasUsableMedcaseVersion(row)).length;
    if (unread) {
      toast.warning(`所选病案中有 ${unread} 份尚未完成读入，请先读入后再提交整批任务`);
      return;
    }
    setJob({ mode, records });
  };
  const selectedUnread = [...selected.values()].filter((row) => !hasUsableMedcaseVersion(row)).length;

  const toggleSort = (column: string) => {
    if (orderBy === column) {
      setOrderDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setOrderBy(column);
      setOrderDir('desc');
    }
    setPage(1);
  };

  const confirmDelete = async () => {
    if (!deleting) return;
    try {
      await deleteMedcase(deleting.id);
      toast.success('已删除');
      setDeleting(null);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, '删除失败'));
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
  const sortable = (label: string, column: string, className?: string) => (
    <SortableHead
      label={label}
      column={column}
      onSort={toggleSort}
      icon={<SortIcon column={column} />}
      className={className}
    />
  );
  const setDraft = (key: keyof Filters, value: string) =>
    setDraftFilters((prev) => ({ ...prev, [key]: value }));

  return (
    <>
      <Header breadcrumbs={[{ label: '工作台' }, { label: '病历管理' }]} />
      <Main fixed className="max-w-none bg-white p-0">
        <div ref={splitRef} className={cn("flex min-h-0 flex-1", resizing && "select-none cursor-col-resize")}>
          <aside
            aria-label="病案分类"
            className="min-h-0 min-w-[180px] shrink-0 self-stretch overflow-y-auto border-r border-[#dce0e6] bg-white"
            style={{ width: categoryWidth, maxWidth: 'min(420px, max(180px, calc(100% - 488px)))' }}
          >
            <MedcaseCategoryTree
              {...categories}
              selected={categoryFilter}
              onSelect={selectCategory}
              onDrop={async (id, categoryId) => {
                await assignMedcaseCategories([id], [categoryId], 'add');
                toast.success('已添加病案分类');
              }}
              onMutated={() => void load()}
            />
          </aside>
          <div
            role="separator" aria-orientation="vertical" aria-label="调整病案分类宽度"
            aria-valuemin={180} aria-valuemax={420} aria-valuenow={categoryWidth}
            tabIndex={0} title="拖动或使用左右方向键调整宽度"
            data-dragging={resizing || undefined}
            className="group relative z-[1] -mx-1 w-2 shrink-0 cursor-col-resize touch-none select-none hover:bg-[#edf3ff] focus-visible:bg-[#edf3ff] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[#1558ce] data-[dragging]:bg-[#edf3ff]"
            onPointerDown={(event) => {
              if (event.button !== 0) return;
              event.preventDefault();
              event.currentTarget.focus();
              event.currentTarget.setPointerCapture(event.pointerId);
              resizeDrag.current = { pointerId: event.pointerId, x: event.clientX,
                width: event.currentTarget.previousElementSibling!.getBoundingClientRect().width };
              setResizing(true);
            }}
            onPointerMove={(event) => {
              const drag = resizeDrag.current;
              if (drag?.pointerId === event.pointerId) resizeCategory(drag.width + event.clientX - drag.x);
            }}
            onPointerUp={(event) => {
              resizeDrag.current = null;
              setResizing(false);
              if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
            }}
            onPointerCancel={() => { resizeDrag.current = null; setResizing(false); }}
            onLostPointerCapture={() => { resizeDrag.current = null; setResizing(false); }}
            onKeyDown={(event) => {
              if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
              event.preventDefault();
              const width = event.currentTarget.previousElementSibling!.getBoundingClientRect().width;
              resizeCategory(width + (event.key === 'ArrowRight' ? 16 : -16));
            }}
          >
            <span className="absolute left-[3px] top-1/2 h-8 -translate-y-1/2 w-0.5 rounded-[1px] bg-[#dce0e6] group-hover:bg-[#1558ce] group-focus-visible:bg-[#1558ce] group-data-[dragging]:bg-[#1558ce]" />
          </div>
          <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-white">
            <form
              className="shrink-0 border-b px-4 py-3"
              onSubmit={(e) => {
                e.preventDefault();
                applySearch();
              }}
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                <FilterField label="病案编码">
                  <Input
                    value={draftFilters.mc_code}
                    onChange={(e) => setDraft('mc_code', e.target.value)}
                    placeholder="请输入病案编码"
                    className="h-8 text-xs"
                  />
                </FilterField>
                <FilterField label="患者姓名">
                  <Input
                    value={draftFilters.patient_name}
                    onChange={(e) => setDraft('patient_name', e.target.value)}
                    placeholder="请输入患者姓名"
                    className="h-8 text-xs"
                  />
                </FilterField>
                <FilterField label="创建时间">
                  <DateRange
                    from={draftFilters.created_from}
                    to={draftFilters.created_to}
                    onFrom={(v) => setDraft('created_from', v)}
                    onTo={(v) => setDraft('created_to', v)}
                  />
                </FilterField>
                <FilterField label="读入状态">
                  <Select value={draftFilters.read_status || 'all'}
                    onValueChange={(value) => setDraft('read_status', value === 'all' ? '' : value)}>
                    <SelectTrigger aria-label="读入状态" className="h-8 text-xs">
                      <SelectValue placeholder="全部" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">全部</SelectItem>
                      <SelectItem value="read">已读入</SelectItem>
                      <SelectItem value="unread">未读入</SelectItem>
                      <SelectItem value="active">读入中</SelectItem>
                      <SelectItem value="needs_manual">待人工处理</SelectItem>
                      <SelectItem value="failed">读入失败</SelectItem>
                    </SelectContent>
                  </Select>
                </FilterField>
              </div>

              {!filtersCollapsed && (
                <div id="medcase-extra-filters" className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                  <FilterField label="就诊类型">
                    <Select
                      value={draftFilters.visit_type || 'all'}
                      onValueChange={(value) =>
                        setDraft('visit_type', value === 'all' ? '' : value)
                      }
                    >
                      <SelectTrigger className="h-8 text-xs">
                        <SelectValue placeholder="全部" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">全部</SelectItem>
                        <SelectItem value={String(OUTPATIENT)}>门诊</SelectItem>
                        <SelectItem value={String(INPATIENT)}>住院</SelectItem>
                      </SelectContent>
                    </Select>
                  </FilterField>
                  <FilterField label="就诊号">
                    <Input
                      value={draftFilters.visit_number}
                      onChange={(e) => setDraft('visit_number', e.target.value)}
                      placeholder="门诊号或住院号"
                      className="h-8 text-xs"
                    />
                  </FilterField>
                  <FilterField label="就诊日期">
                    <DateRange
                      from={draftFilters.visit_from}
                      to={draftFilters.visit_to}
                      onFrom={(v) => setDraft('visit_from', v)}
                      onTo={(v) => setDraft('visit_to', v)}
                    />
                  </FilterField>
                  <FilterField label="性别">
                    <Select
                      value={draftFilters.gender || 'all'}
                      onValueChange={(value) => setDraft('gender', value === 'all' ? '' : value)}
                    >
                      <SelectTrigger aria-label="性别" className="h-8 text-xs">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">全部</SelectItem>
                        <SelectItem value="男">男</SelectItem>
                        <SelectItem value="女">女</SelectItem>
                        <SelectItem value="无">无</SelectItem>
                      </SelectContent>
                    </Select>
                  </FilterField>
                  <FilterField label="年龄">
                    <div className="flex items-center gap-2">
                      <Input type="number" min={0} step={1} aria-label="年龄下限" placeholder="最小年龄"
                        value={draftFilters.age_min} onChange={(e) => setDraft('age_min', e.target.value)}
                        className="h-8 min-w-0 text-xs" />
                      <span className="text-xs text-muted-foreground">至</span>
                      <Input type="number" min={0} step={1} aria-label="年龄上限" placeholder="最大年龄"
                        value={draftFilters.age_max} onChange={(e) => setDraft('age_max', e.target.value)}
                        className="h-8 min-w-0 text-xs" />
                    </div>
                  </FilterField>
                  <FilterField label="科室">
                    <Input aria-label="科室" placeholder="输入科室关键词" value={draftFilters.department}
                      onChange={(e) => setDraft('department', e.target.value)} className="h-8 text-xs" />
                  </FilterField>
                  <FilterField label="临床诊断">
                    <Input aria-label="临床诊断" placeholder="输入临床诊断关键词" value={draftFilters.diagnosis}
                      onChange={(e) => setDraft('diagnosis', e.target.value)} className="h-8 text-xs" />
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
                  aria-expanded={!filtersCollapsed}
                  aria-controls={filtersCollapsed ? undefined : 'medcase-extra-filters'}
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
              </div>
            </form>

            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2.5">
              <Button size="sm" variant="outline" className="h-8"
                disabled={!selected.size || submittingBatch} onClick={() => void startBatchRead()}>
                {submittingBatch ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                {submittingBatch ? '提交中' : '批量读入'}
              </Button>
              <Button
                size="sm"
                className="h-8"
                disabled={selectedUnread > 0}
                onClick={() => openJob('agent', [...selected.values()])}
              >
                <Bot className="h-3.5 w-3.5" />
                智能体任务
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="h-8"
                disabled={selectedUnread > 0}
                onClick={() => openJob('group', [...selected.values()])}
              >
                <Users className="h-3.5 w-3.5" />
                智能体组任务
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="h-8"
                disabled={!selected.size}
                onClick={() => openAssignment()}
              >
                <Tag className="h-3.5 w-3.5" />
                批量追加分类
              </Button>
              {currentCategory && (
                <>
                  <Button size="sm" variant="outline" className="h-8"
                    disabled={!directlySelected.length}
                    onClick={() => openScopedAssignment('remove')}
                  >
                    批量移出分类
                  </Button>
                  <Button size="sm" variant="outline" className="h-8"
                    disabled={!directlySelected.length}
                    onClick={() => openScopedAssignment('move')}
                  >
                    批量变更分类
                  </Button>
                  {selected.size > 0 && !directlySelected.length && (
                    <span className="text-xs text-muted-foreground">所选病案未直接归入当前分类</span>
                  )}
                </>
              )}
              {selected.size > 0 && (
                <span className="text-xs text-muted-foreground">
                  已选 {selected.size} 个病案
                  <button
                    type="button"
                    className="ml-2 text-primary"
                    onClick={() => setSelected(new Map())}
                  >
                    清空
                  </button>
                </span>
              )}
              {selectedUnread > 0 ? <span role="status" className="text-xs text-muted-foreground">所选 {selectedUnread} 份病案尚未完成读入，请先读入后再运行整批任务；仍可设置分类。</span> : null}
              <div className="ml-auto flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8"
                  onClick={() => void load()}
                  disabled={loading}
                >
                  {loading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  刷新
                </Button>
              </div>
            </div>

            <TableFrame fill contentClassName="min-h-0 min-w-0">
              <Table className="min-w-[160rem] table-fixed border-separate border-spacing-0 [&_td]:truncate [&_td]:border-b [&_td]:border-r [&_td]:border-border [&_th]:truncate [&_th]:border-b [&_th]:border-r [&_th]:border-border">
                <TableHeader className="sticky top-0 z-10 bg-card">
                  <TableRow className="hover:bg-transparent">
                    <TableHead
                      className={cn('bg-card px-3 py-2', PIN_CHECKBOX)}
                    >
                      <Checkbox
                        aria-label="全选当前页"
                        checked={allVisibleSelected}
                        onCheckedChange={(checked) =>
                          toggleSelectAll(checked === true)
                        }
                      />
                    </TableHead>
                    {sortable('病案编码', 'mc_code', cn(PIN_CODE, 'bg-card'))}
                    {sortable('姓名', 'patient_name', cn(PIN_NAME, 'bg-card'))}
                    {sortable('就诊类型', 'visit_type')}
                    <TableHead className="w-14 px-3 py-2 text-xs">
                      性别
                    </TableHead>
                    <TableHead className="w-14 px-3 py-2 text-xs">
                      年龄
                    </TableHead>
                    <TableHead className="px-3 py-2 text-xs">科室</TableHead>
                    <TableHead className="w-52 px-3 py-2 text-xs">
                      临床诊断
                    </TableHead>
                    <TableHead className="px-3 py-2 text-xs">分类</TableHead>
                    {sortable('就诊日期', 'visit_date')}
                    {sortable('备注', 'note')}
                    {sortable('创建时间', 'created_at', TIMESTAMP_COLUMN)}
                    <TableHead className="px-3 py-2 text-xs">创建人</TableHead>
                    {sortable('更新时间', 'updated_at', TIMESTAMP_COLUMN)}
                    <TableHead className="w-52 px-3 py-2 text-xs">读入状态</TableHead>
                    <TableHead
                      className={cn('bg-card px-3 py-2 text-xs', PIN_ACTIONS)}
                    >
                      操作
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading && rows.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={COLUMN_COUNT}
                        className="h-40 text-center text-muted-foreground"
                      >
                        <Loader2 className="mx-auto h-5 w-5 animate-spin" />
                      </TableCell>
                    </TableRow>
                  ) : rows.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={COLUMN_COUNT}
                        className="h-40 text-center text-sm text-muted-foreground"
                      >
                        暂无病案，可调整筛选条件
                      </TableCell>
                    </TableRow>
                  ) : (
                    rows.map((row) => (
                      <TableRow
                        key={row.id}
                        data-medcase-id={row.id}
                        className="group"
                        data-state={
                          selected.has(row.id) ? 'selected' : undefined
                        }
                        draggable
                        onDragStart={(event) => {
                          event.dataTransfer.setData(MEDCASE_DND_MIME, row.id);
                          event.dataTransfer.effectAllowed = 'copy';
                        }}
                      >
                        <TableCell
                          className={cn('px-3 py-2', PIN_CHECKBOX, PIN_BODY)}
                        >
                          <Checkbox
                            aria-label={`选择病案 ${medcaseCode(row) || row.id}`}
                            checked={selected.has(row.id)}
                            onCheckedChange={(checked) =>
                              toggleSelect(row, checked === true)
                            }
                          />
                        </TableCell>
                        <TableCell
                          className={cn(
                            'px-3 py-2 font-mono text-xs',
                            PIN_CODE,
                            PIN_BODY,
                          )}
                          title={medcaseCode(row)}
                        >
                          {medcaseCode(row) || '-'}
                        </TableCell>
                        <TableCell
                          className={cn(
                            'px-3 py-2 text-sm',
                            PIN_NAME,
                            PIN_BODY,
                          )}
                          title={row.patient_name ?? undefined}
                        >
                          {row.patient_name || '-'}
                        </TableCell>
                        <TableCell className="px-3 py-2">
                          <Badge
                            variant="secondary"
                            className={cn(
                              'font-normal',
                              row.visit_type === INPATIENT
                                ? 'bg-sky-50 text-sky-700'
                                : 'bg-emerald-50 text-emerald-700',
                            )}
                          >
                            {visitTypeLabel(row.visit_type)}
                          </Badge>
                        </TableCell>
                        <TableCell className="px-3 py-2 text-xs">
                          {row.gender || '-'}
                        </TableCell>
                        <TableCell className="px-3 py-2 text-xs">
                          {row.age ?? '-'}
                        </TableCell>
                        <TableCell
                          className="px-3 py-2 text-xs"
                          title={row.department ?? undefined}
                        >
                          {row.department || '-'}
                        </TableCell>
                        <TableCell
                          className="px-3 py-2 text-xs"
                          title={row.diagnosis ?? undefined}
                        >
                          {row.diagnosis || '-'}
                        </TableCell>
                        <TableCell className="px-3 py-2">
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-auto min-h-7 max-w-full whitespace-normal px-2 py-1 text-left [overflow-wrap:anywhere]"
                            onClick={() => openAssignment(row)}
                          >
                            {(row.category_ids ?? [])
                              .map((id) =>
                                categoryPath(categories.categories, id),
                              )
                              .filter(Boolean)
                              .join('、') || '设置分类'}
                          </Button>
                        </TableCell>
                        <DateCell value={row.visit_date} withTime={false} />
                        <TableCell
                          className="px-3 py-2 text-xs"
                          title={row.note || ''}
                        >
                          {row.note || '-'}
                        </TableCell>
                        <DateCell value={row.created_at} />
                        <TableCell
                          className="px-3 py-2 font-mono text-xs"
                          title={row.userid ?? undefined}
                        >
                          {row.userid || '-'}
                        </TableCell>
                        <DateCell value={row.updated_at} />
                        <TableCell className="whitespace-normal px-3 py-2 [overflow-wrap:anywhere]">
                          <MedcaseReadStatus state={row.read_state} />
                        </TableCell>
                        <TableCell
                          className={cn(
                            'px-1.5 py-2 sm:px-3',
                            PIN_ACTIONS,
                            PIN_BODY,
                          )}
                        >
                          <div className="flex flex-nowrap items-center gap-0 sm:gap-1">
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-7 px-2 text-primary"
                              onClick={(event) => {
                                detailTrigger.current = event.currentTarget;
                                openDetail(row);
                              }}
                            >
                              详情
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              className="h-7 px-2 text-primary"
                              disabled={!hasUsableMedcaseVersion(row)}
                              title={!hasUsableMedcaseVersion(row) ? '请先读入病案，待整理完成后再运行' : undefined}
                              onClick={() => openJob('agent', [row])}
                            >
                              <Play className="h-3.5 w-3.5" />
                              <span className="sr-only sm:not-sr-only">
                                运行智能体
                              </span>
                            </Button>
                            {hasUsableMedcaseVersion(row) ? <Button
                              size="sm"
                              variant="ghost"
                              className="h-7 px-2 text-primary"
                              asChild
                            >
                              <Link
                                href={`/med-cases/${encodeURIComponent(row.id)}`}
                              >
                                <Bot className="h-3.5 w-3.5" />
                                <span className="sr-only sm:not-sr-only">
                                  智能问答
                                </span>
                              </Link>
                            </Button> : <Button size="sm" variant="ghost" className="h-7 px-2 text-primary" disabled title="请先读入病案，待整理完成后再提问">
                              <Bot className="h-3.5 w-3.5" /><span className="sr-only sm:not-sr-only">智能问答</span>
                            </Button>}
                            <DropdownMenu>
                              <DropdownMenuTrigger asChild>
                                <Button size="icon" variant="ghost" className="h-7 w-7" aria-label={`病案 ${medcaseCode(row) || row.id} 的更多操作`}>
                                  <MoreHorizontal className="h-4 w-4" />
                                </Button>
                              </DropdownMenuTrigger>
                              <DropdownMenuContent align="end">
                                <DropdownMenuItem disabled={reading.has(row.id) || isMedcaseReadActive(row) || row.read_state?.detail_count === 0}
                                  onSelect={() => void startRead(row)}>
                                  {reading.has(row.id) || isMedcaseReadActive(row) ? <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="mr-2 h-3.5 w-3.5" />}
                                  {reading.has(row.id) ? '提交中' :
                                    MEDCASE_ACTIVE_READ_LABELS[row.read_state?.status ?? ''] ??
                                    (row.read_state?.has_version ? '重新读入' : '读入')}
                                </DropdownMenuItem>
                                {row.can_delete ? <>
                                  <DropdownMenuSeparator />
                                  <DropdownMenuItem className="text-destructive focus:text-destructive" onSelect={() => setDeleting(row)}>
                                    <Trash2 className="mr-2 h-3.5 w-3.5" />删除
                                  </DropdownMenuItem>
                                </> : null}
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
            <MedcaseClinicalDialog
              record={detail}
              onClose={closeDetail}
              trigger={detailTrigger}
            />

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
        </div>
      </Main>

      <Dialog
        open={!!assignment}
        onOpenChange={(open) => !open && !assigning && setAssignment(null)}
      >
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {assignment?.scope
                ? assignment.mode === 'move' ? '批量变更分类' : '批量移出分类'
                : assignment?.single ? '设置病案分类' : '批量追加分类'}
            </DialogTitle>
            <DialogDescription>
              {assignment?.scope ? (
                <>
                  从「{assignment.scope.path}」移出 {assignment.ids.length} 份病案。
                  {assignment.scope.skipped > 0 &&
                    `另有 ${assignment.scope.skipped} 份病案未直接归入当前分类，将跳过。`}
                </>
              ) : (
                <>已选 {assignment?.ids.length ?? 0} 个病案，分类归当前账号。</>
              )}
            </DialogDescription>
          </DialogHeader>
          {assignment?.single && (
            <Select
              value={assignment.mode}
              disabled={assigning}
              onValueChange={(mode) => {
                if (mode === 'add' || mode === 'remove' || mode === 'replace')
                  setAssignment((current) => current && { ...current, mode });
              }}
            >
              <SelectTrigger aria-label="分类操作">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="z-[400]">
                <SelectItem value="add">追加分类</SelectItem>
                <SelectItem value="remove">移除分类</SelectItem>
                <SelectItem value="replace">替换分类</SelectItem>
              </SelectContent>
            </Select>
          )}
          {assignment?.mode === 'move' && assignment.scope ? (
            <MedcaseCategoryTree
              {...categories}
              singleSelection={{
                value: assignmentCategories[0],
                excludedId: assignment.scope.id,
                onChange: (id) => setAssignmentCategories([id]),
              }}
              disabled={assigning}
            />
          ) : !assignment?.scope && (
            <MedcaseCategoryTree
              {...categories}
              values={assignmentCategories}
              onChange={setAssignmentCategories}
              disabled={assigning}
              onMutated={() => void load()}
            />
          )}
          <DialogFooter>
            <Button
              variant="outline"
              disabled={assigning}
              onClick={() => setAssignment(null)}
            >
              取消
            </Button>
            <Button
              disabled={
                assigning ||
                (assignment?.mode !== 'replace' &&
                  !(assignment?.scope && assignment.mode === 'remove') &&
                  !assignmentCategories.length)
              }
              onClick={() => void saveAssignment()}
            >
              {assignment?.scope
                ? assignment.mode === 'move' ? '确认变更' : '确认移出'
                : '保存分类'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <BatchJobSubmitDialog
        open={!!job}
        onOpenChange={(open) => !open && setJob(null)}
        records={job?.records || []}
        mode={job?.mode || 'agent'}
        onRemove={(ids) => setSelected((previous) => {
          const next = new Map(previous);
          ids.forEach((id) => next.delete(id));
          return next;
        })}
      />

      <Dialog open={!!batchResult} onOpenChange={(open) => !open && setBatchResult(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>批量读入提交结果</DialogTitle>
            <DialogDescription>
              新受理 {batchResult?.items.filter((item) => item.status === 'accepted').length ?? 0} 份，
              复用进行中任务 {batchResult?.items.filter((item) => item.status === 'reused').length ?? 0} 份，
              未受理 {batchResult?.items.filter((item) => item.status === 'failed').length ?? 0} 份。
            </DialogDescription>
          </DialogHeader>
          {batchResult?.items.some((item) => item.status === 'failed') ? (
            <ul className="max-h-64 space-y-2 overflow-auto text-sm">
              {batchResult.items.filter((item) => item.status === 'failed').map((item) => (
                <li key={item.medcase_id}>
                  <span className="font-medium">{batchResult.labels.get(item.medcase_id)}</span>
                  <span className="ml-2 text-muted-foreground">{medcaseReadFailure(item.error_code)}</span>
                </li>
              ))}
            </ul>
          ) : null}
          <DialogFooter><Button onClick={() => setBatchResult(null)}>关闭</Button></DialogFooter>
        </DialogContent>
      </Dialog>
      <AlertDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除病案</AlertDialogTitle>
            <AlertDialogDescription>
              确认删除
              {deleting?.patient_name ? `「${deleting.patient_name}」` : '该'}
              病案？此操作不可撤销。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={confirmDelete}>删除</AlertDialogAction>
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
        onChange={(e) => onFrom(e.target.value)}
        className="h-8 text-xs"
        aria-label="开始日期"
      />
      <span className="text-xs text-muted-foreground">至</span>
      <Input
        type="date"
        value={to}
        onChange={(e) => onTo(e.target.value)}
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

function DateCell({
  value,
  withTime = true,
}: {
  value: string | null;
  withTime?: boolean;
}) {
  const display = formatTime(value, withTime);
  return (
    <TableCell className="px-3 py-2 text-xs tabular-nums" title={display}>
      {display}
    </TableCell>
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
    <TableHead className={cn('px-3 py-2 text-xs', className)}>
      <button
        type="button"
        className="inline-flex max-w-full items-center hover:text-foreground [&_svg]:shrink-0"
        onClick={() => onSort(column)}
      >
        <span className="truncate">{label}</span>
        {icon}
      </button>
    </TableHead>
  );
}
