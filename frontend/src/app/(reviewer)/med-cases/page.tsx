"use client";

/**
 * 病历管理：mda_medcase_info 的列表 / 筛选 / 排序 / 新建 / 编辑 / 删除。
 * 页面逻辑照 chocwell-yaozhiyun-platform 的 MedCaseInfo.tsx；
 * 勾选病案可提交智能体 / 智能体组批量任务（BatchJobSubmitDialog）；个人分类、明细详情未移植。
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowDown, ArrowUp, ArrowUpDown, Bot, ChevronDown, ChevronUp, Loader2, Pencil, Play, Plus, RefreshCw, RotateCcw, Search,
  Trash2, Users,
} from "lucide-react";
import { toast } from "sonner";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { BatchJobSubmitDialog } from "@/components/medcases/BatchJobSubmitDialog";
import { Checkbox } from "@/components/ui/checkbox";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import {
  createMedcase, deleteMedcase, listMedcases, updateMedcase, type MedcaseRecord,
} from "@/lib/api";
import { cn } from "@/lib/utils";

type SortDir = "asc" | "desc";

const OUTPATIENT = 1;
const INPATIENT = 2;
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];

const EMPTY_FILTERS = {
  mc_code: "", patient_name: "", created_from: "", created_to: "",
  visit_type: "", visit_number: "", visit_from: "", visit_to: "",
};
type Filters = typeof EMPTY_FILTERS;

const emptyForm = () => ({
  patient_code: "", patient_name: "", visit_type: String(OUTPATIENT),
  visit_number: "", visit_date: "", mc_code: "", note: "",
});

const medcaseCode = (row: MedcaseRecord) => row.mc_code || row.patient_code || "";
const visitTypeLabel = (value: number) => (value === INPATIENT ? "住院" : value === OUTPATIENT ? "门诊" : "-");
const formatTime = (value: string | null, withTime = true) => {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  return withTime ? `${day} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}` : day;
};
const errorMessage = (error: unknown, fallback: string) => (error instanceof Error && error.message) || fallback;

export default function MedCasesPage() {
  const loadVersion = useRef(0);
  const [draftFilters, setDraftFilters] = useState<Filters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<Filters>(EMPTY_FILTERS);
  const [filtersCollapsed, setFiltersCollapsed] = useState(true);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [orderBy, setOrderBy] = useState("created_at");
  const [orderDir, setOrderDir] = useState<SortDir>("desc");
  const [rows, setRows] = useState<MedcaseRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<MedcaseRecord | null>(null);
  const [form, setForm] = useState(emptyForm);
  const [deleting, setDeleting] = useState<MedcaseRecord | null>(null);
  const [selected, setSelected] = useState<Map<string, MedcaseRecord>>(new Map());
  const [job, setJob] = useState<{ mode: "agent" | "group"; records: MedcaseRecord[] } | null>(null);

  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    setLoading(true);
    try {
      const res = await listMedcases({
        ...appliedFilters, page, page_size: pageSize, order_by: orderBy, order_dir: orderDir,
      });
      if (version !== loadVersion.current) return;
      setRows(res.items || []);
      setTotal(Number(res.total || 0));
    } catch (error) {
      toast.error(errorMessage(error, "加载病案失败"));
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  }, [appliedFilters, page, pageSize, orderBy, orderDir]);

  useEffect(() => {
    void load();
    return () => { loadVersion.current += 1; };
  }, [load]);

  const applySearch = () => {
    setPage(1);
    setAppliedFilters({ ...draftFilters });
    setSelected(new Map());
  };

  const resetSearch = () => {
    setDraftFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
    setPage(1);
    setSelected(new Map());
  };

  const allVisibleSelected = rows.length > 0 && rows.every((row) => selected.has(row.id));
  const toggleSelectAll = (checked: boolean) => setSelected((prev) => {
    const next = new Map(prev);
    rows.forEach((row) => (checked ? next.set(row.id, row) : next.delete(row.id)));
    return next;
  });
  const toggleSelect = (row: MedcaseRecord, checked: boolean) => setSelected((prev) => {
    const next = new Map(prev);
    if (checked) next.set(row.id, row); else next.delete(row.id);
    return next;
  });
  const openJob = (mode: "agent" | "group", records: MedcaseRecord[]) => {
    if (!records.length) {
      toast.warning("请先勾选病案");
      return;
    }
    setJob({ mode, records });
  };

  const toggleSort = (column: string) => {
    if (orderBy === column) {
      setOrderDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setOrderBy(column);
      setOrderDir("desc");
    }
    setPage(1);
  };

  const openCreate = () => {
    setEditing(null);
    setForm(emptyForm());
    setFormOpen(true);
  };

  const openEdit = (row: MedcaseRecord) => {
    setEditing(row);
    setForm({
      patient_code: row.patient_code || "",
      patient_name: row.patient_name || "",
      visit_type: String(row.visit_type || OUTPATIENT),
      visit_number: row.visit_number || "",
      visit_date: (row.visit_date || "").slice(0, 10),
      mc_code: medcaseCode(row),
      note: row.note || "",
    });
    setFormOpen(true);
  };

  const saveForm = async () => {
    if (!form.mc_code.trim() && !form.patient_name.trim()) {
      toast.warning("请填写病案编码或患者姓名");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        patient_code: form.patient_code.trim() || null,
        patient_name: form.patient_name.trim() || null,
        visit_type: (Number(form.visit_type) === INPATIENT ? INPATIENT : OUTPATIENT) as 1 | 2,
        visit_number: form.visit_number.trim() || null,
        visit_date: form.visit_date ? form.visit_date.slice(0, 10) : null,
        mc_code: form.mc_code.trim() || null,
        note: form.note.trim() || null,
      };
      if (editing) {
        await updateMedcase(editing.id, payload);
        toast.success("已保存");
      } else {
        await createMedcase(payload);
        toast.success("已新建");
      }
      setFormOpen(false);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  const confirmDelete = async () => {
    if (!deleting) return;
    try {
      await deleteMedcase(deleting.id);
      toast.success("已删除");
      setDeleting(null);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, "删除失败"));
    }
  };

  const SortIcon = ({ column }: { column: string }) => {
    if (orderBy !== column) return <ArrowUpDown className="ml-1 inline h-3 w-3 opacity-40" />;
    return orderDir === "asc"
      ? <ArrowUp className="ml-1 inline h-3 w-3 text-primary" />
      : <ArrowDown className="ml-1 inline h-3 w-3 text-primary" />;
  };
  const sortable = (label: string, column: string) => (
    <SortableHead label={label} column={column} onSort={toggleSort} icon={<SortIcon column={column} />} />
  );
  const setDraft = (key: keyof Filters, value: string) => setDraftFilters((prev) => ({ ...prev, [key]: value }));
  const setField = (key: keyof ReturnType<typeof emptyForm>, value: string) => setForm((prev) => ({ ...prev, [key]: value }));

  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }, { label: "病历管理" }]} />
      <Main className="max-w-none">
        <div className="flex min-h-0 flex-col overflow-hidden rounded-md border bg-card shadow-sm">
          <form
            className="shrink-0 border-b px-4 py-3"
            onSubmit={(e) => {
              e.preventDefault();
              applySearch();
            }}
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              <FilterField label="病案编码">
                <Input value={draftFilters.mc_code} onChange={(e) => setDraft("mc_code", e.target.value)}
                  placeholder="请输入病案编码" className="h-8 text-xs" />
              </FilterField>
              <FilterField label="患者姓名">
                <Input value={draftFilters.patient_name} onChange={(e) => setDraft("patient_name", e.target.value)}
                  placeholder="请输入患者姓名" className="h-8 text-xs" />
              </FilterField>
              <FilterField label="创建时间">
                <DateRange from={draftFilters.created_from} to={draftFilters.created_to}
                  onFrom={(v) => setDraft("created_from", v)} onTo={(v) => setDraft("created_to", v)} />
              </FilterField>
            </div>

            {!filtersCollapsed && (
              <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                <FilterField label="就诊类型">
                  <Select value={draftFilters.visit_type || "all"}
                    onValueChange={(value) => setDraft("visit_type", value === "all" ? "" : value)}>
                    <SelectTrigger className="h-8 text-xs"><SelectValue placeholder="全部" /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">全部</SelectItem>
                      <SelectItem value={String(OUTPATIENT)}>门诊</SelectItem>
                      <SelectItem value={String(INPATIENT)}>住院</SelectItem>
                    </SelectContent>
                  </Select>
                </FilterField>
                <FilterField label="就诊号">
                  <Input value={draftFilters.visit_number} onChange={(e) => setDraft("visit_number", e.target.value)}
                    placeholder="门诊号或住院号" className="h-8 text-xs" />
                </FilterField>
                <FilterField label="就诊日期">
                  <DateRange from={draftFilters.visit_from} to={draftFilters.visit_to}
                    onFrom={(v) => setDraft("visit_from", v)} onTo={(v) => setDraft("visit_to", v)} />
                </FilterField>
              </div>
            )}
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button type="submit" size="sm" className="h-8">
                <Search className="h-3.5 w-3.5" />
                查询
              </Button>
              <Button type="button" size="sm" variant="outline" className="h-8" onClick={resetSearch}>
                <RotateCcw className="h-3.5 w-3.5" />
                重置
              </Button>
              <button type="button" className="inline-flex items-center gap-1 text-sm text-primary"
                onClick={() => setFiltersCollapsed((prev) => !prev)}>
                {filtersCollapsed ? "展开" : "收起"}
                {filtersCollapsed ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
              </button>
            </div>
          </form>

          <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2.5">
            <Button size="sm" className="h-8" onClick={() => openJob("agent", [...selected.values()])}>
              <Bot className="h-3.5 w-3.5" />
              智能体任务
            </Button>
            <Button size="sm" variant="outline" className="h-8" onClick={() => openJob("group", [...selected.values()])}>
              <Users className="h-3.5 w-3.5" />
              智能体组任务
            </Button>
            {selected.size > 0 && (
              <span className="text-xs text-muted-foreground">
                已选 {selected.size} 个病案
                <button type="button" className="ml-2 text-primary" onClick={() => setSelected(new Map())}>清空</button>
              </span>
            )}
            <div className="ml-auto flex items-center gap-2">
              <Button size="sm" variant="outline" className="h-8" onClick={() => void load()} disabled={loading}>
                {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                刷新
              </Button>
              <Button size="sm" className="h-8" onClick={openCreate}>
                <Plus className="h-3.5 w-3.5" />
                新建
              </Button>
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-auto">
            <Table>
              <TableHeader className="sticky top-0 z-10 bg-card">
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-10 px-3 py-2">
                    <Checkbox aria-label="全选当前页" checked={allVisibleSelected}
                      onCheckedChange={(checked) => toggleSelectAll(checked === true)} />
                  </TableHead>
                  {sortable("病案编码", "mc_code")}
                  {sortable("姓名", "patient_name")}
                  {sortable("就诊类型", "visit_type")}
                  {sortable("就诊号", "visit_number")}
                  {sortable("就诊日期", "visit_date")}
                  <TableHead className="px-3 py-2 text-xs">创建人</TableHead>
                  {sortable("备注", "note")}
                  {sortable("创建时间", "created_at")}
                  {sortable("更新时间", "updated_at")}
                  <TableHead className="px-3 py-2 text-xs">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading && rows.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={11} className="h-40 text-center text-muted-foreground">
                      <Loader2 className="mx-auto h-5 w-5 animate-spin" />
                    </TableCell>
                  </TableRow>
                ) : rows.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={11} className="h-40 text-center text-sm text-muted-foreground">
                      暂无病案，可调整筛选条件，或新建一条病案
                    </TableCell>
                  </TableRow>
                ) : (
                  rows.map((row) => (
                    <TableRow key={row.id} data-state={selected.has(row.id) ? "selected" : undefined}>
                      <TableCell className="px-3 py-2">
                        <Checkbox aria-label={`选择病案 ${medcaseCode(row) || row.id}`} checked={selected.has(row.id)}
                          onCheckedChange={(checked) => toggleSelect(row, checked === true)} />
                      </TableCell>
                      <TableCell className="px-3 py-2 font-mono text-xs">{medcaseCode(row) || "-"}</TableCell>
                      <TableCell className="px-3 py-2 text-sm">{row.patient_name || "-"}</TableCell>
                      <TableCell className="px-3 py-2">
                        <Badge variant="secondary" className={cn("font-normal",
                          row.visit_type === INPATIENT ? "bg-sky-50 text-sky-700" : "bg-emerald-50 text-emerald-700")}>
                          {visitTypeLabel(row.visit_type)}
                        </Badge>
                      </TableCell>
                      <TableCell className="px-3 py-2 font-mono text-xs">{row.visit_number || "-"}</TableCell>
                      <TableCell className="px-3 py-2 text-xs">{formatTime(row.visit_date, false)}</TableCell>
                      <TableCell className="px-3 py-2 font-mono text-xs">{row.userid || "-"}</TableCell>
                      <TableCell className="max-w-[160px] truncate px-3 py-2 text-xs" title={row.note || ""}>
                        {row.note || "-"}
                      </TableCell>
                      <TableCell className="px-3 py-2 text-xs">{formatTime(row.created_at)}</TableCell>
                      <TableCell className="px-3 py-2 text-xs">{formatTime(row.updated_at)}</TableCell>
                      <TableCell className="px-3 py-2">
                        <div className="flex items-center gap-1">
                          <Button size="sm" variant="ghost" className="h-7 px-2 text-primary" onClick={() => openJob("agent", [row])}>
                            <Play className="h-3.5 w-3.5" />
                            运行智能体
                          </Button>
                          {row.can_edit && (
                            <Button size="sm" variant="ghost" className="h-7 px-2" onClick={() => openEdit(row)}>
                              <Pencil className="h-3.5 w-3.5" />
                              编辑
                            </Button>
                          )}
                          {row.can_delete && (
                            <Button size="sm" variant="ghost" className="h-7 px-2 text-destructive" onClick={() => setDeleting(row)}>
                              <Trash2 className="h-3.5 w-3.5" />
                              删除
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))
                )}
              </TableBody>
            </Table>
          </div>

          <div className="shrink-0 border-t px-4">
            <DataTablePagination
              page={page}
              pageSize={pageSize}
              total={total}
              onPageChange={setPage}
              onPageSizeChange={(size) => { setPageSize(size); setPage(1); }}
              pageSizeOptions={PAGE_SIZE_OPTIONS}
            />
          </div>
        </div>
      </Main>

      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{editing ? "编辑病案" : "新建病案"}</DialogTitle>
            <DialogDescription>维护病案信息。</DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label="病案编码">
              <Input value={form.mc_code} maxLength={40} onChange={(e) => setField("mc_code", e.target.value)} />
            </Field>
            <Field label="患者姓名">
              <Input value={form.patient_name} maxLength={100} onChange={(e) => setField("patient_name", e.target.value)} />
            </Field>
            <Field label="就诊类型">
              <Select value={form.visit_type} onValueChange={(value) => setField("visit_type", value)}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={String(OUTPATIENT)}>门诊</SelectItem>
                  <SelectItem value={String(INPATIENT)}>住院</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            <Field label="就诊号">
              <Input value={form.visit_number} maxLength={100} onChange={(e) => setField("visit_number", e.target.value)} />
            </Field>
            <Field label="就诊日期">
              <Input type="date" value={form.visit_date} onChange={(e) => setField("visit_date", e.target.value)} aria-label="就诊日期" />
            </Field>
            <div className="sm:col-span-2">
              <Field label="备注">
                <Textarea value={form.note} onChange={(e) => setField("note", e.target.value)} maxLength={100} />
              </Field>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setFormOpen(false)}>取消</Button>
            <Button onClick={saveForm} disabled={saving}>
              {saving && <Loader2 className="h-4 w-4 animate-spin" />}
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <BatchJobSubmitDialog open={!!job} onOpenChange={(open) => !open && setJob(null)}
        records={job?.records || []} mode={job?.mode || "agent"} />

      <AlertDialog open={!!deleting} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除病案</AlertDialogTitle>
            <AlertDialogDescription>
              确认删除{deleting?.patient_name ? `「${deleting.patient_name}」` : "该"}病案？此操作不可撤销。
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

function DateRange({ from, to, onFrom, onTo }: {
  from: string; to: string; onFrom: (value: string) => void; onTo: (value: string) => void;
}) {
  return (
    <div className="flex items-center gap-1">
      <Input type="date" value={from} onChange={(e) => onFrom(e.target.value)} className="h-8 text-xs" aria-label="开始日期" />
      <span className="text-xs text-muted-foreground">至</span>
      <Input type="date" value={to} onChange={(e) => onTo(e.target.value)} className="h-8 text-xs" aria-label="结束日期" />
    </div>
  );
}

function FilterField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <Label className="w-[4.5rem] shrink-0 whitespace-nowrap text-right text-xs text-muted-foreground">{label}</Label>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <Label className="text-xs text-muted-foreground">{label}</Label>
      {children}
    </div>
  );
}

function SortableHead({ label, column, onSort, icon }: {
  label: string; column: string; onSort: (column: string) => void; icon: ReactNode;
}) {
  return (
    <TableHead className="px-3 py-2 text-xs">
      <button type="button" className="inline-flex items-center hover:text-foreground" onClick={() => onSort(column)}>
        {label}
        {icon}
      </button>
    </TableHead>
  );
}
