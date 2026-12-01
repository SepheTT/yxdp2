"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MedcaseCategorySelector } from "@/components/medcases/MedcaseCategoryTree";
import { MedcaseAutoReadStatus, useMedcaseAutoReads } from "@/components/medcases/MedcaseAutoRead";
import { Loader2, Plus, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { getMedcaseImportConfig, getMedcaseImportProfile } from "@/lib/hospital-api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import {
  useDocumentVisible,
  useMedImportPolling,
} from "@/hooks/useMedImportPolling";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import {
  TASK_STATUSES,
  STEP_LABELS,
  batchFinished,
  canCancelTask,
  canRetryTask,
  createMedcaseImportApi,
  MED_EXT_API,
  importStorageKey,
  isActiveTask,
  MedImportError,
  mergeImportBatch,
  normalizeImportCodes,
  restoreImportBatch,
  validateInpatientCodes,
  type ImportBatch,
  type ImportSummary,
  type ImportTask,
  type ImportTaskScope,
  type MedcaseImportApi,
  type TaskResult,
} from "@/lib/medcase-import";

const statusLabels: Record<string, string> = {
  pending: "等待中",
  running: "执行中",
  success: "成功",
  failed: "失败",
};
const errorText = (error: unknown) =>
  error instanceof Error ? error.message : "操作失败，请重试";
const taskDone = (task: ImportTask) => !isActiveTask(task.status);
function formatTime(value?: string | null) {
  if (!value) return "—";
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? value : time.toLocaleString("zh-CN");
}
// 出院接口的时间按返回的钟面时间展示，不转换 Z 或偏移量代表的时区。
function formatDischargedTime(value?: string | null) {
  if (!value) return "—";
  const parts =
    /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$/.exec(
      value,
    );
  if (!parts) return value;
  const [, year, month, day, hour, minute, second] = parts;
  return `${year}/${Number(month)}/${Number(day)} ${hour}:${minute}:${second}`;
}
function Status({ value }: { value: string | number }) {
  const good = value === "success" || value === 5;
  const bad = value === "failed" || value === 4;
  return (
    <Badge
      variant="outline"
      className={
        good
          ? "border-green-200 bg-green-50 text-green-700"
          : bad
            ? "border-red-200 bg-red-50 text-red-700"
            : "bg-muted"
      }
    >
      {typeof value === "number"
        ? TASK_STATUSES[value] || `未知状态 (${value})`
        : statusLabels[value] || value}
    </Badge>
  );
}
/** 导入服务尚未配置（后端 503）：上方已有提示，表格里不再另报“加载失败”。 */
function importServiceUnavailable(error: Error) {
  return error instanceof MedImportError && error.status === 503;
}

function Failure({
  message,
  retry,
}: {
  message?: string | null;
  retry?: () => void;
}) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="flex items-center justify-between gap-3 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive"
    >
      <span className="break-words">{message}</span>
      {retry && (
        <Button size="sm" variant="outline" onClick={retry}>
          重试
        </Button>
      )}
    </div>
  );
}
function Refresh({ onClick, busy }: { onClick: () => void; busy: boolean }) {
  return (
    <Button variant="outline" onClick={onClick} disabled={busy}>
      <RefreshCw className={`mr-2 h-4 w-4 ${busy ? "animate-spin" : ""}`} />
      刷新
    </Button>
  );
}

function ImportSummaryCards({
  summary,
  discharged = false,
  scope = "all",
}: {
  summary?: ImportSummary;
  discharged?: boolean;
  scope?: ImportTaskScope;
}) {
  const title = scope === "mine" ? "我的任务统计" : "全部任务统计";
  const cards = [
    ["总数", summary?.total],
    ["成功", summary?.success],
    ["失败", summary?.failed],
    ["处理中", summary?.processing],
    ...(discharged ? [["已取消", summary?.cancelled]] : []),
  ];
  return (
    <section aria-label={title} className="space-y-2">
      <p className="text-sm text-muted-foreground">{title}</p>
      <div
        className={`grid grid-cols-2 gap-3 ${discharged ? "md:grid-cols-5" : "md:grid-cols-4"}`}
      >
        {cards.map(([label, count]) => (
          <div key={label} className="rounded-lg border bg-card p-4">
            <p className="text-sm text-muted-foreground">{label}</p>
            <p className="mt-1 text-2xl font-semibold tabular-nums">
              {count ?? "—"}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

export default function MedCaseImport() {
  const { user } = useAuth();
  const allowed = user?.access_profile === "standard" && ["member", "admin"].includes(user.role);
  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }, { label: "病案导入" }]} />
      <Main fixed className="max-w-none">
        <header className="shrink-0">
          <h1 className="text-2xl font-semibold">病案导入</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            批量创建病案导入任务，查看处理进度与结果
          </p>
        </header>
        {user && (allowed
          ? <Suspense fallback={null}><ImportIdentity key={user.user_id} userId={user.user_id} /></Suspense>
          : <Failure message="当前账号无权使用病案导入" />)}
      </Main>
    </>
  );
}
function ImportIdentity({ userId }: { userId: string }) {
  const [extId, setExtId] = useState("");
  const [autoReadEnabled, setAutoReadEnabled] = useState<boolean>();
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    document.title = "病案导入";
    const controller = new AbortController();
    if (!MED_EXT_API) {
      setError("未配置医疗外部系统地址，请联系管理员");
      return;
    }
    setError(null);
    void Promise.all([getMedcaseImportProfile(controller.signal), getMedcaseImportConfig(controller.signal).catch(() => undefined)])
      .then(([result, config]) => {
        if (controller.signal.aborted) return;
        setAutoReadEnabled(config?.auto_read_enabled);
        const id = result.med_ext_id?.trim();
        if (!id) setError("当前账号未配置医疗外部系统用户 ID，请联系管理员");
        else setExtId(id);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(errorText(cause));
      });
    return () => controller.abort();
  }, [revision]);
  const api = useMemo(() => createMedcaseImportApi(extId), [extId]);
  if (error)
    return (
      <Failure
        message={error}
        retry={() => setRevision((value) => value + 1)}
      />
    );
  if (!extId)
    return (
      <p
        role="status"
        className="flex shrink-0 items-center gap-2 text-sm text-muted-foreground"
      >
        <Loader2 className="h-4 w-4 animate-spin" />
        正在加载导入账号…
      </p>
    );
  return (
    <>
      <p className="shrink-0 text-sm text-muted-foreground">
        {autoReadEnabled === undefined ? "暂时无法读取自动读入设置。" : autoReadEnabled
          ? "自动读入已启用：导入成功后自动创建或更新病历，关闭页面后继续。"
          : "自动读入已关闭：导入成功后可在病历管理或院内病案中手动读入。"}
      </p>
      <ImportTabs key={extId} api={api} storageKey={importStorageKey(userId, extId)} />
    </>
  );
}
function ImportTabs({
  api,
  storageKey,
}: {
  api: MedcaseImportApi;
  storageKey: string;
}) {
  // 带 ?task_id= 直达任务详情时，默认落在出院批量导入页。
  const initialTaskId = useSearchParams().get("task_id");
  const [tab, setTab] = useState(initialTaskId ? "discharged" : "inpatient");
  const visible = useDocumentVisible();
  return (
    <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col">
      <TabsList className="shrink-0">
        <TabsTrigger value="inpatient">在院批量导入</TabsTrigger>
        <TabsTrigger value="discharged">出院批量导入</TabsTrigger>
      </TabsList>
      <TabsContent
        value="inpatient"
        forceMount
        className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden"
      >
        <InpatientImport
          api={api}
          storageKey={storageKey}
          active={visible && tab === "inpatient"}
        />
      </TabsContent>
      <TabsContent
        value="discharged"
        forceMount
        className="flex min-h-0 flex-1 flex-col data-[state=inactive]:hidden"
      >
        <DischargedImport api={api} active={visible && tab === "discharged"} />
      </TabsContent>
    </Tabs>
  );
}
function InpatientImport({
  api,
  storageKey,
  active,
}: {
  api: MedcaseImportApi;
  storageKey: string;
  active: boolean;
}) {
  const [batch, setBatch] = useState<ImportBatch | null>(() => {
    try {
      return restoreImportBatch(sessionStorage, storageKey);
    } catch {
      return null;
    }
  });
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [storageError, setStorageError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  const retryLock = useRef(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const loadHistory = useCallback(
    (signal: AbortSignal) => api.listInpatientTasks(page, pageSize, signal),
    [api, page, pageSize],
  );
  const history = useMedImportPolling(loadHistory, active, 3000);
  const historyItems = history.data?.items || [];
  const autoReads = useMedcaseAutoReads("inpatient", historyItems.map(item => item.task_id), active);
  const batchId = batch?.batch_id;
  const load = useCallback(
    (signal: AbortSignal) => api.getBatch(batchId!, signal),
    [api, batchId],
  );
  const poll = useMedImportPolling(
    load,
    active && !!batch && !batchFinished(batch),
    1500,
    batchFinished,
  );
  useEffect(() => {
    const current = poll.data;
    if (current)
      setBatch((previous) =>
        previous?.batch_id === current.batch_id
          ? mergeImportBatch(previous, current)
          : previous,
      );
  }, [poll.data]);
  useEffect(() => {
    if (!batch) return;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(batch));
      setStorageError(null);
    } catch {
      setStorageError(
        "浏览器无法保存当前批次，刷新后可能无法恢复进度。当前导入不受影响。",
      );
    }
  }, [batch, storageKey]);
  const finished = batch ? batchFinished(batch) : true;
  const items = batch?.items || [];
  const succeeded = items.filter((item) => item.status === "success").length;
  const failed = items.filter((item) => item.status === "failed").length;
  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-md border bg-card shadow-sm">
      <div className="shrink-0 space-y-3 border-b px-4 py-3">
        <Failure message={autoReads.error ? "自动读入状态查询失败" : null} retry={autoReads.refresh} />
        {autoReads.unresolved.map(job => <div key={job.job_id} className="rounded border p-3"><p className="text-sm">{job.mc_code}</p><MedcaseAutoReadStatus job={job} enabled={autoReads.enabled} refresh={autoReads.refresh} /></div>)}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground">
            在院导入任务 · 关闭页面后任务继续执行
          </p>
          <div className="flex gap-2">
            <Refresh
              onClick={() => {
                history.refresh();
                poll.refresh();
              }}
              busy={history.loading || poll.loading}
            />
            <Button onClick={() => setOpen(true)} disabled={!finished}>
              <Plus className="mr-2 h-4 w-4" />
              新建导入
            </Button>
          </div>
        </div>
        <ImportSummaryCards summary={history.data?.summary} />
        <Failure message={poll.error?.message} retry={poll.refresh} />
        <Failure message={storageError} />
        {items.filter((item) => !item.task_id).length > 0 && (
          <div className="space-y-2 rounded-lg border p-4">
            <h3 className="text-sm font-medium">本次提交未创建任务</h3>
            {items
              .filter((item) => !item.task_id)
              .map((item) => (
                <p key={item.mc_code} className="text-sm text-destructive">
                  {item.mc_code} · {item.message}
                </p>
              ))}
          </div>
        )}
        {batch && (
          <p className="text-xs text-muted-foreground">
            最近一次提交 · 已结束 {succeeded + failed}/{items.length}
            {finished ? " · 本批次处理结束，可新建下一批" : " · 自动更新进度"}
          </p>
        )}
        <h2 className="text-base font-medium">历史导入记录</h2>
        <Failure message={history.error?.message} retry={history.refresh} />
      </div>
      <TableFrame fill>
        <Table>
          <TableHeader className="sticky top-0 z-10 bg-card">
            <TableRow className="hover:bg-transparent">
              <TableHead className="px-3 py-2 text-xs">病案号</TableHead>
              <TableHead className="px-3 py-2 text-xs">任务 ID</TableHead>
              <TableHead className="px-3 py-2 text-xs">批次 ID</TableHead>
              <TableHead className="px-3 py-2 text-xs">创建时间</TableHead>
              <TableHead className="px-3 py-2 text-xs">完成时间</TableHead>
              <TableHead className="px-3 py-2 text-xs">状态</TableHead>
              <TableHead className="px-3 py-2 text-xs">结果消息</TableHead>
              <TableHead className="px-3 py-2 text-xs">自动读入</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {historyItems.map((item) => (
              <TableRow key={item.task_id}>
                <TableCell className="px-3 py-2 text-xs font-medium">{item.mc_code}</TableCell>
                <TableCell className="px-3 py-2 font-mono text-xs">
                  {item.task_id || "—"}
                </TableCell>
                <TableCell className="px-3 py-2 font-mono text-xs">
                  {item.batch_id}
                </TableCell>
                <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                  {formatTime(item.created_at)}
                </TableCell>
                <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                  {formatTime(item.completed_at)}
                </TableCell>
                <TableCell className="px-3 py-2 text-xs">
                  <Status value={item.status} />
                </TableCell>
                <TableCell className="max-w-xl whitespace-pre-wrap break-words px-3 py-2 text-xs">
                  {item.message}
                  {item.status === "failed" && item.task_id && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="ml-2"
                      disabled={!!retrying}
                      onClick={async () => {
                        if (retryLock.current) return;
                        retryLock.current = true;
                        setRetrying(item.task_id!);
                        try {
                          await api.retryBatchTask(item.task_id!);
                          setBatch(
                            (previous) =>
                              previous && {
                                ...previous,
                                items: previous.items.map((row) =>
                                  row.task_id === item.task_id
                                    ? {
                                        ...row,
                                        status: "pending",
                                        message: "等待重试",
                                      }
                                    : row,
                                ),
                              },
                          );
                          poll.refresh();
                          history.refresh();
                        } catch (cause) {
                          toast.error(errorText(cause));
                        } finally {
                          retryLock.current = false;
                          setRetrying(null);
                        }
                      }}
                    >
                      重试导入
                    </Button>
                  )}
                </TableCell>
                <TableCell className="px-3 py-2 text-xs"><MedcaseAutoReadStatus job={autoReads.byTask.get(item.task_id)} enabled={autoReads.enabled} refresh={autoReads.refresh} /></TableCell>
              </TableRow>
            ))}
            {!historyItems.length && (
              <TableRow>
                <TableCell
                  colSpan={8}
                  className="h-40 text-center text-sm text-muted-foreground"
                >
                  {history.error
                    ? importServiceUnavailable(history.error)
                      ? "导入服务开通后，这里会列出导入记录"
                      : "历史记录加载失败，请重试"
                    : !history.data
                      ? "正在加载历史记录…"
                      : "暂无导入任务，点击“新建导入”开始"}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableFrame>
      <div className="shrink-0 border-t px-4">
        <DataTablePagination
          page={page}
          pageSize={pageSize}
          total={history.data?.total || 0}
          onPageChange={setPage}
          pageSizeOptions={[10, 20, 50, 100]}
          onPageSizeChange={(size) => { setPageSize(size); setPage(1); }}
        />
      </div>
      <Dialog
        open={open}
        onOpenChange={(value) => {
          if (!creating) setOpen(value);
        }}
      >
        <DialogContent className="max-h-[90dvh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>在院病历批量导入</DialogTitle>
            <DialogDescription>
              每批最多 20 条，病案号格式为字母数字-数字。
            </DialogDescription>
          </DialogHeader>
          {open && (
            <CreateImportForm
              inpatient
              api={api}
              onBusyChange={setCreating}
              onBatch={(result) => {
                setBatch(result);
                setPage(1);
                history.refresh();
                setOpen(false);
              }}
            />
          )}
        </DialogContent>
      </Dialog>
    </section>
  );
}

function CreateImportForm({
  inpatient = false,
  api,
  onBatch,
  onCreated,
  onBusyChange,
}: {
  inpatient?: boolean;
  api: MedcaseImportApi;
  onBatch?: (batch: ImportBatch) => void;
  onCreated?: () => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const [input, setInput] = useState("");
  const [categoryIds, setCategoryIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<TaskResult | null>(null);
  const codes = normalizeImportCodes(input);
  const validation = inpatient
    ? validateInpatientCodes(codes)
    : codes.length
      ? null
      : "请输入病案号";
  const submit = async () => {
    if (lock.current || validation) return;
    lock.current = true;
    setBusy(true);
    onBusyChange(true);
    setError(null);
    setResult(null);
    try {
      if (inpatient) onBatch?.(await api.createBatch(codes, categoryIds));
      else {
        const response = await api.createTasks(codes, categoryIds);
        onCreated?.();
        if (mounted.current) {
          setResult(response);
          setInput("");
        }
      }
    } catch (cause) {
      if (mounted.current) setError(errorText(cause));
    } finally {
      lock.current = false;
      onBusyChange(false);
      if (mounted.current) setBusy(false);
    }
  };
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <label className="block space-y-2">
        <span className="text-sm font-medium">
          病案号{inpatient ? ` (${codes.length}/20)` : ""}
        </span>
        <Textarea
          value={input}
          onChange={(event) => setInput(event.target.value)}
          disabled={busy}
          placeholder={
            inpatient ? "例如：0413205-2，A0413205-2" : "请输入病案号，每行一个"
          }
          className="min-h-36"
          onKeyDown={(event) => {
            if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
              event.preventDefault();
              void submit();
            }
          }}
        />
      </label>
      <p className="text-xs text-muted-foreground">
        支持换行、空格、中英文逗号分隔，自动去重。Ctrl / Cmd + Enter 快速提交。
      </p>
      <MedcaseCategorySelector
        values={categoryIds}
        onChange={setCategoryIds}
        disabled={busy}
      />
      <p className="text-xs text-muted-foreground">
        可选择多个个人分类；不选则不新增分类关联。
      </p>
      {input.trim() && validation && <Failure message={validation} />}
      <Failure message={error} />
      {result && (
        <div className="space-y-3">
          <p role="status" className="rounded-md bg-muted p-3 text-sm">
            {result.message}。任务创建结果如下，导入进度请查看任务列表。
          </p>
          {result.data?.results?.map((item, index) => (
            <div
              key={`${item.mc_code}-${index}`}
              className="rounded-md border p-3 text-sm"
            >
              <p className="font-medium">
                {item.mc_code} ·{" "}
                {item.status === "success" ? "任务创建成功" : "任务创建失败"}
              </p>
              <p className="mt-1 break-words text-muted-foreground">
                {item.message}
              </p>
            </div>
          ))}
        </div>
      )}
      <Button type="submit" disabled={busy || !!validation}>
        {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
        {busy ? "创建任务中…" : inpatient ? "开始导入" : "创建任务"}
      </Button>
      {busy && (
        <p className="text-xs text-muted-foreground">
          请求正在提交，请勿重复创建；任务创建后即可关闭弹窗。
        </p>
      )}
    </form>
  );
}

function DischargedImport({
  api,
  active,
}: {
  api: MedcaseImportApi;
  active: boolean;
}) {
  const [status, setStatus] = useState("all");
  const [scope, setScope] = useState<ImportTaskScope>("all");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // 支持 ?task_id= 直接打开该任务详情；点「详情」也把 id 写回地址栏。
  const requestedTaskId = searchParams.get("task_id") ?? "";
  const openedTaskFor = useRef("");
  const [selected, setSelected] = useState<ImportTask | null>(null);
  const [actionId, setActionId] = useState<string | null>(null);
  const actionLock = useRef(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [detailRevision, setDetailRevision] = useState(0);
  const load = useCallback(
    (signal: AbortSignal) => api.listTasks(status, page, pageSize, signal, scope),
    [api, status, page, pageSize, scope],
  );
  const poll = useMedImportPolling(load, active, 3000);
  const tasks = poll.data?.tasks || [];
  const autoReads = useMedcaseAutoReads("discharged", tasks.map(task => task.id), active);
  const openTask = useCallback((task: ImportTask) => {
    openedTaskFor.current = task.id;
    setSelected(task);
    if (task.id !== requestedTaskId) {
      router.replace(`${pathname}?task_id=${encodeURIComponent(task.id)}`);
    }
  }, [pathname, requestedTaskId, router]);
  const closeTask = useCallback(() => {
    setSelected(null);
    if (requestedTaskId) router.replace(pathname);
  }, [pathname, requestedTaskId, router]);
  useEffect(() => {
    if (!requestedTaskId || openedTaskFor.current === requestedTaskId) return;
    const controller = new AbortController();
    api.getTask(requestedTaskId, controller.signal)
      .then((task) => {
        if (controller.signal.aborted) return;
        openedTaskFor.current = requestedTaskId;
        setSelected(task);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) toast.error(errorText(cause));
      });
    return () => controller.abort();
  }, [api, requestedTaskId]);
  const act = async (task: ImportTask, action: "cancel" | "retry") => {
    if (actionLock.current) return;
    actionLock.current = true;
    setActionId(task.id);
    setActionError(null);
    try {
      const result = await api.taskAction(task.id, action);
      toast.success(result.message);
      poll.refresh();
      setDetailRevision((value) => value + 1);
    } catch (cause) {
      setActionError(errorText(cause));
    } finally {
      actionLock.current = false;
      setActionId(null);
    }
  };
  return (
    <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-md border bg-card shadow-sm">
      <div className="shrink-0 space-y-3 border-b px-4 py-3">
        <Failure message={autoReads.error ? "自动读入状态查询失败" : null} retry={autoReads.refresh} />
        {autoReads.unresolved.map(job => <div key={job.job_id} className="rounded border p-3"><p className="text-sm">{job.mc_code}</p><MedcaseAutoReadStatus job={job} enabled={autoReads.enabled} refresh={autoReads.refresh} /></div>)}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex gap-2">
            <Select
              value={status}
              onValueChange={(value) => {
                setStatus(value);
                setPage(1);
              }}
            >
              <SelectTrigger className="w-40" aria-label="任务状态">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部状态</SelectItem>
                {Object.entries(TASK_STATUSES).map(([value, label]) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select
              value={scope}
              onValueChange={(value: ImportTaskScope) => {
                setScope(value);
                setPage(1);
              }}
            >
              <SelectTrigger className="w-32" aria-label="任务归属">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">全部</SelectItem>
                <SelectItem value="mine">我的</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="flex gap-2">
            <Refresh onClick={poll.refresh} busy={poll.loading} />
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="mr-2 h-4 w-4" />
              创建任务
            </Button>
          </div>
        </div>
        <Failure message={poll.error?.message} retry={poll.refresh} />
        <Failure message={actionError} />
        <ImportSummaryCards
          discharged
          scope={scope}
          summary={
            poll.data?.stats && {
              total: poll.data.stats.total,
              success: poll.data.stats.completed,
              failed: poll.data.stats.failed,
              processing:
                poll.data.stats.pending +
                poll.data.stats.running +
                poll.data.stats.retry,
              cancelled: poll.data.stats.cancelled,
            }
          }
        />
        <p className="text-xs text-muted-foreground">
          自动更新任务状态 · 创建成功表示已提交后台处理，最终结果以任务状态为准
        </p>
      </div>
      <TableFrame fill>
        <Table>
          <TableHeader className="sticky top-0 z-10 bg-card">
            <TableRow className="hover:bg-transparent">
              {[
                "病案号",
                "任务 ID",
                "状态",
                "自动读入",
                "当前步骤",
                "创建时间",
                "完成时间",
                "错误摘要",
                "操作",
              ].map((label) => (
                <TableHead key={label} className="whitespace-nowrap px-3 py-2 text-xs">
                  {label}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {tasks.map((task) => (
              <TableRow key={task.id}>
                <TableCell className="whitespace-nowrap px-3 py-2 text-xs font-medium">
                  {String(
                    task.task_data?.mc_code || task.task_entity_key || "—",
                  )}
                </TableCell>
                <TableCell className="px-3 py-2 font-mono text-xs">{task.id}</TableCell>
                <TableCell className="px-3 py-2 text-xs">
                  <Status value={task.status} />
                </TableCell>
                <TableCell className="px-3 py-2 text-xs"><MedcaseAutoReadStatus job={autoReads.byTask.get(task.id)} enabled={autoReads.enabled} refresh={autoReads.refresh} /></TableCell>
                <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                  {STEP_LABELS[task.current_step] || task.current_step || "—"}
                </TableCell>
                <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                  {formatDischargedTime(task.created_at)}
                </TableCell>
                <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                  {formatDischargedTime(task.completed_at)}
                </TableCell>
                <TableCell className="max-w-60 px-3 py-2 text-xs">
                  <p
                    className="line-clamp-2 break-words"
                    title={task.error_message}
                  >
                    {task.error_message || "—"}
                  </p>
                </TableCell>
                <TableCell className="px-3 py-2 text-xs">
                  <div className="flex gap-1">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => openTask(task)}
                    >
                      详情
                    </Button>
                    <TaskActions
                      task={task}
                      busy={actionId !== null}
                      act={act}
                    />
                  </div>
                </TableCell>
              </TableRow>
            ))}
            {!tasks.length && (
              <TableRow>
                <TableCell
                  colSpan={9}
                  className="h-40 text-center text-sm text-muted-foreground"
                >
                  {poll.loading
                    ? "正在加载任务…"
                    : poll.error
                      ? "任务加载失败，请重试"
                      : "暂无符合条件的任务"}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableFrame>
      <div className="shrink-0 border-t px-4">
        <DataTablePagination
          page={page}
          pageSize={pageSize}
          total={poll.data?.total || 0}
          onPageChange={setPage}
          pageSizeOptions={[10, 20, 50, 100]}
          onPageSizeChange={(size) => { setPageSize(size); setPage(1); }}
        />
      </div>
      <Sheet
        open={createOpen}
        onOpenChange={(value) => {
          if (!creating) setCreateOpen(value);
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader className="mb-6">
            <SheetTitle>出院病案批量导入</SheetTitle>
            <SheetDescription>
              创建后台任务，自动抓取图片、OCR 识别并导入数据。
            </SheetDescription>
          </SheetHeader>
          {createOpen && (
            <CreateImportForm
              api={api}
              onBusyChange={setCreating}
              onCreated={() => {
                setPage(1);
                poll.refresh();
              }}
            />
          )}
        </SheetContent>
      </Sheet>
      <Sheet
        open={!!selected}
        onOpenChange={(open) => {
          if (!open) closeTask();
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader className="mb-6">
            <SheetTitle>任务详情</SheetTitle>
            <SheetDescription>
              查看执行步骤、时间、结果和最近 50 条日志
            </SheetDescription>
          </SheetHeader>
          {selected && (
            <TaskDetails
              key={selected.id}
              task={selected}
              api={api}
              active={active}
              revision={detailRevision}
              actionError={actionError}
              busy={actionId !== null}
              act={act}
            />
          )}
        </SheetContent>
      </Sheet>
    </section>
  );
}
function TaskActions({
  task,
  busy,
  act,
}: {
  task: ImportTask;
  busy: boolean;
  act: (task: ImportTask, action: "cancel" | "retry") => void;
}) {
  return (
    <>
      {canCancelTask(task.status) && (
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => act(task, "cancel")}
        >
          取消任务
        </Button>
      )}
      {canRetryTask(task.status) && (
        <Button
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => act(task, "retry")}
        >
          重试任务
        </Button>
      )}
    </>
  );
}
function TaskDetails({
  task,
  api,
  active,
  revision,
  actionError,
  busy,
  act,
}: {
  task: ImportTask;
  api: MedcaseImportApi;
  active: boolean;
  revision: number;
  actionError: string | null;
  busy: boolean;
  act: (task: ImportTask, action: "cancel" | "retry") => void;
}) {
  const load = useCallback(
    (signal: AbortSignal) => api.getTask(task.id, signal),
    [api, task.id],
  );
  const detail = useMedImportPolling(load, active, 3000, taskDone);
  const shown = detail.data || task;
  const loadLogs = useCallback(
    (signal: AbortSignal) => api.getLogs(task.id, signal),
    [api, task.id],
  );
  const stopLogs = useCallback(
    () => !isActiveTask(shown.status),
    [shown.status],
  );
  const logs = useMedImportPolling(loadLogs, active, 3000, stopLogs);
  const refreshDetail = detail.refresh;
  const refreshLogs = logs.refresh;
  useEffect(() => {
    if (revision) {
      refreshDetail();
      refreshLogs();
    }
  }, [revision, refreshDetail, refreshLogs]);
  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <Status value={shown.status} />
        <Refresh
          busy={detail.loading || logs.loading}
          onClick={() => {
            detail.refresh();
            logs.refresh();
          }}
        />
      </div>
      <Failure message={detail.error?.message} retry={detail.refresh} />
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-3 text-sm">
        {[
          [
            "病案号",
            String(shown.task_data?.mc_code || shown.task_entity_key || "—"),
          ],
          ["任务 ID", shown.id],
          ["任务类型", shown.task_type],
          ["优先级", shown.priority],
          [
            "当前步骤",
            STEP_LABELS[shown.current_step] || shown.current_step || "—",
          ],
          ["创建时间", formatDischargedTime(shown.created_at)],
          ["开始时间", formatDischargedTime(shown.started_at)],
          ["完成时间", formatDischargedTime(shown.completed_at)],
        ].map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="break-all">{value}</dd>
          </div>
        ))}
      </dl>
      <Failure message={shown.error_message} />
      <Failure message={actionError} />
      <div className="flex gap-2">
        <TaskActions task={shown} busy={busy} act={act} />
      </div>
      {shown.task_data && (
        <JsonDetail title="任务数据" value={shown.task_data} />
      )}
      {shown.result && <JsonDetail title="执行结果" value={shown.result} />}
      <div className="space-y-3">
        <h3 className="text-sm font-medium">任务日志</h3>
        <Failure message={logs.error?.message} retry={logs.refresh} />
        {logs.data?.logs.map((log) => (
          <div key={log.id} className="rounded-md border p-3 text-sm">
            <div className="mb-2 flex justify-between gap-2 text-xs text-muted-foreground">
              <span>{log.log_type}</span>
              <span>{formatTime(log.created_at)}</span>
            </div>
            <p className="whitespace-pre-wrap break-words">{log.log_content}</p>
          </div>
        ))}
        {!logs.data?.logs.length && !logs.error && (
          <p className="text-sm text-muted-foreground">
            {logs.loading ? "正在加载日志…" : "暂无日志"}
          </p>
        )}
      </div>
    </div>
  );
}
function JsonDetail({
  title,
  value,
}: {
  title: string;
  value: Record<string, unknown>;
}) {
  return (
    <details className="rounded-md border p-3">
      <summary className="cursor-pointer text-sm font-medium">{title}</summary>
      <pre className="mt-3 max-h-64 overflow-auto whitespace-pre-wrap break-words text-xs">
        {JSON.stringify(value, null, 2)}
      </pre>
    </details>
  );
}
