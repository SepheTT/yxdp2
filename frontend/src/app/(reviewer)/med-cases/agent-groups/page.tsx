"use client";

/**
 * 智能体组：本人智能体组的列表 / 筛选 / 新建 / 编辑 / 启停 / 删除，组内成员有序。
 * 组之间也有展示顺序（sort_order），列表的「排序」列可上移/下移，其他引用处按同一顺序展示。
 * 页面逻辑照 chocwell-yaozhiyun-platform 的 AgentGroups.tsx；可添加的智能体与
 * “我的智能体”页（/my-skills?kind=skill）同一份列表。批量任务提交与监控未移植。
 * 支持 ?id=<组id> 直接打开该组的编辑弹窗；点「编辑」也把 id 写回地址栏。
 */
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowDown, ArrowUp, Loader2, Plus, RefreshCw, RotateCcw, Search } from "lucide-react";
import { toast } from "sonner";

import { Main } from "@/components/layout/main";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import { Textarea } from "@/components/ui/textarea";
import { duplicateNameDetail, loadMySkills, type SkillOption } from "@/components/medcases/my-skills";
import {
  deleteAgentGroup,
  getAgentGroup,
  listAgentGroups,
  moveAgentGroup,
  saveAgentGroup,
  type AgentGroup,
  type AgentGroupInput,
} from "@/lib/hospital-api";
import { cn } from "@/lib/utils";

const ENABLED = 1;
const DISABLED = 2;
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];
const EMPTY_FILTERS = { name: "", status: "" };

const emptyForm = (): AgentGroupInput => ({ name: "", description: "", status: ENABLED, agent_ids: [] });
const formatTime = (value: string | null) => {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
};
const errorMessage = (error: unknown, fallback: string) => (error instanceof Error && error.message) || fallback;
const toInput = (group: AgentGroup, status = group.status): AgentGroupInput => ({
  name: group.name,
  description: group.description,
  status: status === ENABLED ? ENABLED : DISABLED,
  agent_ids: (group.members || []).map((m) => m.agent_id),
});

export default function AgentGroupsPage() {
  // useSearchParams 在静态预渲染时需要 Suspense 边界。
  return <Suspense fallback={null}><AgentGroupsPageContent /></Suspense>;
}

function AgentGroupsPageContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const requestedId = searchParams.get("id") ?? "";
  // 已经展开的组 id：点「编辑」时列表行可直接用，不必再拉一次。
  const formOpenedFor = useRef("");
  const loadVersion = useRef(0);
  const [draftFilters, setDraftFilters] = useState(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState(EMPTY_FILTERS);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [rows, setRows] = useState<AgentGroup[]>([]);
  const [total, setTotal] = useState(0);
  const [lastSortOrder, setLastSortOrder] = useState(0);
  const [loading, setLoading] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<AgentGroupInput>(emptyForm);
  const [memberNames, setMemberNames] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<AgentGroup | null>(null);
  const [movingId, setMovingId] = useState("");
  const [skills, setSkills] = useState<SkillOption[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillsError, setSkillsError] = useState("");
  const [search, setSearch] = useState("");

  const load = useCallback(async () => {
    const version = ++loadVersion.current;
    setLoading(true);
    try {
      const res = await listAgentGroups({ ...appliedFilters, page, page_size: pageSize });
      if (version !== loadVersion.current) return;
      setRows(res.items || []);
      setTotal(Number(res.total || 0));
      setLastSortOrder(Number(res.last_sort_order || 0));
    } catch (error) {
      toast.error(errorMessage(error, "加载智能体组失败"));
    } finally {
      if (version === loadVersion.current) setLoading(false);
    }
  }, [appliedFilters, page, pageSize]);

  useEffect(() => {
    void load();
    return () => { loadVersion.current += 1; };
  }, [load]);

  useEffect(() => {
    if (!formOpen) return;
    let cancelled = false;
    setSkillsLoading(true);
    setSkillsError("");
    // 只列已发布、当前能运行的技能；草稿和不能运行的不出现。
    loadMySkills({ runnableOnly: true })
      .then((items) => { if (!cancelled) setSkills(items); })
      .catch((error) => { if (!cancelled) setSkillsError(errorMessage(error, "加载智能体失败")); })
      .finally(() => { if (!cancelled) setSkillsLoading(false); });
    return () => { cancelled = true; };
  }, [formOpen]);

  const nameOf = useMemo(() => {
    const names = new Map(skills.map((s) => [s.skill_id, s.skill_name]));
    return (id: string) => names.get(id) || memberNames[id] || id;
  }, [skills, memberNames]);
  const detailOf = useMemo(() => duplicateNameDetail(skills), [skills]);
  const candidates = skills.filter((s) => !form.agent_ids.includes(s.skill_id)
    && s.skill_name.toLowerCase().includes(search.trim().toLowerCase()));

  const openForm = useCallback(async (id?: string) => {
    formOpenedFor.current = id || "";
    try {
      const group = id ? await getAgentGroup(id) : null;
      setForm(group ? toInput(group) : emptyForm());
      setMemberNames(Object.fromEntries((group?.members || []).map((m) => [m.agent_id, m.name || m.agent_id])));
      setEditingId(id || null);
      setSearch("");
      setFormOpen(true);
      if ((id ?? "") !== requestedId) {
        router.replace(id ? `${pathname}?id=${encodeURIComponent(id)}` : pathname);
      }
    } catch (error) {
      toast.error(errorMessage(error, "加载智能体组失败"));
      if (requestedId) router.replace(pathname);
    }
  }, [pathname, requestedId, router]);

  const closeForm = useCallback(() => {
    setFormOpen(false);
    if (requestedId) router.replace(pathname);
  }, [pathname, requestedId, router]);

  useEffect(() => {
    if (!requestedId || formOpenedFor.current === requestedId) return;
    void openForm(requestedId);
  }, [openForm, requestedId]);

  const saveForm = async () => {
    setSaving(true);
    try {
      await saveAgentGroup({ ...form, name: form.name.trim() }, editingId || undefined);
      toast.success("智能体组已保存");
      closeForm();
      await load();
    } catch (error) {
      toast.error(errorMessage(error, "保存失败"));
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (row: AgentGroup) => {
    try {
      const detail = await getAgentGroup(row.id);
      await saveAgentGroup(toInput(detail, detail.status === ENABLED ? DISABLED : ENABLED), row.id);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, "操作失败"));
    }
  };

  const confirmDelete = async () => {
    if (!deleting) return;
    try {
      await deleteAgentGroup(deleting.id);
      toast.success("已删除");
      setDeleting(null);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, "删除失败"));
    }
  };

  const moveRow = async (row: AgentGroup, direction: "up" | "down") => {
    setMovingId(row.id);
    try {
      await moveAgentGroup(row.id, direction);
      await load();
    } catch (error) {
      toast.error(errorMessage(error, "排序失败"));
    } finally {
      setMovingId("");
    }
  };

  const move = (index: number, direction: number) => setForm((prev) => {
    const next = [...prev.agent_ids];
    [next[index], next[index + direction]] = [next[index + direction], next[index]];
    return { ...prev, agent_ids: next };
  });

  return (
    <>
      <Main fixed className="max-w-none">
        <div className="flex min-h-0 flex-col overflow-hidden rounded-md border bg-card shadow-sm">
          <form
            className="shrink-0 border-b px-4 py-3"
            onSubmit={(e) => {
              e.preventDefault();
              setPage(1);
              setAppliedFilters({ name: draftFilters.name.trim(), status: draftFilters.status });
            }}
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              <FilterField label="组名">
                <Input value={draftFilters.name} placeholder="搜索组名" aria-label="搜索组名" className="h-8 text-xs"
                  onChange={(e) => setDraftFilters((prev) => ({ ...prev, name: e.target.value }))} />
              </FilterField>
              <FilterField label="状态">
                <Select value={draftFilters.status || "all"}
                  onValueChange={(value) => setDraftFilters((prev) => ({ ...prev, status: value === "all" ? "" : value }))}>
                  <SelectTrigger className="h-8 text-xs" aria-label="组状态"><SelectValue placeholder="全部状态" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部状态</SelectItem>
                    <SelectItem value={String(ENABLED)}>启用</SelectItem>
                    <SelectItem value={String(DISABLED)}>禁用</SelectItem>
                  </SelectContent>
                </Select>
              </FilterField>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button type="submit" size="sm" className="h-8">
                <Search className="h-3.5 w-3.5" />
                查询
              </Button>
              <Button type="button" size="sm" variant="outline" className="h-8" onClick={() => {
                setDraftFilters(EMPTY_FILTERS);
                setAppliedFilters(EMPTY_FILTERS);
                setPage(1);
              }}>
                <RotateCcw className="h-3.5 w-3.5" />
                重置
              </Button>
            </div>
          </form>

          <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2.5">
            <div className="ml-auto flex items-center gap-2">
              <Button size="sm" variant="outline" className="h-8" onClick={() => void load()} disabled={loading}>
                {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
                刷新
              </Button>
              <Button size="sm" className="h-8" onClick={() => void openForm()}>
                <Plus className="h-3.5 w-3.5" />
                新增智能体组
              </Button>
            </div>
          </div>

          <TableFrame fill>
            <Table>
              <TableHeader className="sticky top-0 z-10 bg-card">
                <TableRow className="hover:bg-transparent">
                  {["排序", "组名", "描述", "状态", "成员数", "更新时间", "操作"].map((label) => (
                    <TableHead key={label} className="px-3 py-2 text-xs">{label}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading && rows.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="h-40 text-center text-muted-foreground">
                      <Loader2 className="mx-auto h-5 w-5 animate-spin" />
                    </TableCell>
                  </TableRow>
                ) : rows.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="h-40 text-center text-sm text-muted-foreground">
                      暂无智能体组
                    </TableCell>
                  </TableRow>
                ) : (
                  rows.map((row) => (
                    <TableRow key={row.id}>
                      <TableCell className="whitespace-nowrap px-3 py-2 text-xs">
                        <div className="flex items-center gap-1">
                          <span className="w-5 tabular-nums text-muted-foreground">{row.sort_order}</span>
                          <Button size="sm" variant="ghost" className="h-7 w-7 p-0"
                            disabled={movingId !== "" || row.sort_order <= 1}
                            aria-label={`上移 ${row.name}`} title="上移"
                            onClick={() => void moveRow(row, "up")}>
                            <ArrowUp className="h-3.5 w-3.5" />
                          </Button>
                          <Button size="sm" variant="ghost" className="h-7 w-7 p-0"
                            disabled={movingId !== "" || row.sort_order >= lastSortOrder}
                            aria-label={`下移 ${row.name}`} title="下移"
                            onClick={() => void moveRow(row, "down")}>
                            <ArrowDown className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </TableCell>
                      <TableCell className="max-w-[280px] truncate px-3 py-2 text-sm font-medium" title={row.name}>
                        {row.name}
                      </TableCell>
                      <TableCell className="max-w-xs truncate px-3 py-2 text-xs" title={row.description}>
                        {row.description || "-"}
                      </TableCell>
                      <TableCell className="px-3 py-2">
                        <Badge variant="secondary" className={cn("font-normal",
                          row.status === ENABLED ? "bg-emerald-50 text-emerald-700" : "bg-muted text-muted-foreground")}>
                          {row.status === ENABLED ? "启用" : "禁用"}
                        </Badge>
                      </TableCell>
                      <TableCell className="px-3 py-2 text-xs">{row.member_count}</TableCell>
                      <TableCell className="px-3 py-2 text-xs">{formatTime(row.updated_at)}</TableCell>
                      <TableCell className="px-3 py-2">
                        <div className="flex items-center gap-1">
                          <Button size="sm" variant="ghost" className="h-7 px-2 text-primary" asChild>
                            <Link href={`/case-analysis?group=${encodeURIComponent(row.id)}`}>分析</Link>
                          </Button>
                          <Button size="sm" variant="ghost" className="h-7 px-2" onClick={() => void openForm(row.id)}>编辑</Button>
                          <Button size="sm" variant="ghost" className="h-7 px-2" onClick={() => void toggle(row)}>
                            {row.status === ENABLED ? "禁用" : "启用"}
                          </Button>
                          <Button size="sm" variant="ghost" className="h-7 px-2 text-destructive" onClick={() => setDeleting(row)}>
                            删除
                          </Button>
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
              onPageSizeChange={(size) => { setPageSize(size); setPage(1); }}
              pageSizeOptions={PAGE_SIZE_OPTIONS}
            />
          </div>
        </div>
      </Main>

      <Dialog open={formOpen} onOpenChange={(open) => { if (saving) return; if (open) setFormOpen(true); else closeForm(); }}>
        <DialogContent className="flex max-h-[90vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-[960px]">
          <DialogHeader className="shrink-0 border-b p-5 pr-12 text-left">
            <DialogTitle>{editingId ? "编辑智能体组" : "新增智能体组"}</DialogTitle>
            <DialogDescription>设置基本信息与组内智能体的执行顺序。</DialogDescription>
          </DialogHeader>
          <div className="min-h-0 space-y-4 overflow-y-auto p-5">
            <fieldset disabled={saving} className="space-y-3">
              <Field label="组名">
                <Input value={form.name} maxLength={255} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              </Field>
              <Field label="描述">
                <Textarea value={form.description} maxLength={10000}
                  onChange={(e) => setForm({ ...form, description: e.target.value })} />
              </Field>
              <label className="flex items-center gap-2 text-sm">
                <Checkbox checked={form.status === ENABLED}
                  onCheckedChange={(checked) => setForm({ ...form, status: checked === true ? ENABLED : DISABLED })} />
                启用
              </label>
            </fieldset>
            <fieldset disabled={saving} className="grid min-w-0 gap-4 md:grid-cols-2">
              <section className="min-w-0 space-y-3 rounded-md border p-3">
                <p className="text-sm font-medium">组内成员（{form.agent_ids.length}）</p>
                <div className="max-h-72 space-y-2 overflow-y-auto">
                  {form.agent_ids.map((id, index) => (
                    <div key={id} className="flex flex-wrap items-center gap-2 rounded border p-2">
                      <span className="min-w-0 basis-full break-all text-sm xl:basis-auto xl:flex-1">
                        {index + 1}. {nameOf(id)}
                      </span>
                      <Button size="sm" variant="outline" className="h-7 px-2" disabled={index === 0}
                        aria-label={`上移成员 ${index + 1}`} onClick={() => move(index, -1)}>上移</Button>
                      <Button size="sm" variant="outline" className="h-7 px-2" disabled={index === form.agent_ids.length - 1}
                        aria-label={`下移成员 ${index + 1}`} onClick={() => move(index, 1)}>下移</Button>
                      <Button size="sm" variant="ghost" className="h-7 px-2"
                        onClick={() => setForm({ ...form, agent_ids: form.agent_ids.filter((v) => v !== id) })}>移除</Button>
                    </div>
                  ))}
                </div>
                {!form.agent_ids.length && (
                  <p className="py-6 text-center text-sm text-muted-foreground">请添加智能体</p>
                )}
              </section>
              <section className="min-w-0 space-y-3 rounded-md border p-3">
                <p className="text-sm font-medium">可添加智能体</p>
                <Input placeholder="搜索我的智能体" aria-label="搜索我的智能体" value={search}
                  onChange={(e) => setSearch(e.target.value)} />
                {skillsError && <p role="alert" className="text-sm text-destructive">{skillsError}</p>}
                <div className="max-h-72 overflow-y-auto rounded border">
                  {skillsLoading ? (
                    <p className="p-3 text-sm text-muted-foreground">加载中…</p>
                  ) : candidates.map((skill) => (
                    <div key={skill.skill_id} className="flex items-center justify-between gap-2 border-b p-2 last:border-b-0">
                      <span className="min-w-0 break-all text-sm">
                        {skill.skill_name}
                        {detailOf(skill) && <span className="block text-xs text-muted-foreground">{detailOf(skill)}</span>}
                      </span>
                      <Button size="sm" variant="outline" className="h-7 px-2"
                        onClick={() => setForm({ ...form, agent_ids: [...form.agent_ids, skill.skill_id] })}>添加</Button>
                    </div>
                  ))}
                  {!skillsLoading && !skillsError && !candidates.length && (
                    <p className="p-3 text-center text-sm text-muted-foreground">暂无可添加的智能体</p>
                  )}
                </div>
              </section>
            </fieldset>
          </div>
          <DialogFooter className="shrink-0 border-t p-4">
            <Button variant="outline" disabled={saving} onClick={closeForm}>取消</Button>
            <Button disabled={saving || !form.name.trim()} onClick={saveForm}>
              {saving && <Loader2 className="h-4 w-4 animate-spin" />}
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={!!deleting} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除智能体组</AlertDialogTitle>
            <AlertDialogDescription>确认删除「{deleting?.name}」？</AlertDialogDescription>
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
