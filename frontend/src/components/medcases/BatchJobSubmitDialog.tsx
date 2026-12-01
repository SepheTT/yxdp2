"use client";

/**
 * 病案批量智能体任务提交：确认已选病案，选一个智能体或一个启用的智能体组，配置任务后提交。
 * 交互照 chocwell-yaozhiyun-platform 的 BatchJobSubmitDialog.tsx。
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Loader2, Play, Search } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import {
  createBatchJob,
  getAgentGroup,
  precheckBatchJob,
  type AgentGroup,
  type BatchJobBlocked,
  type MedcaseRecord,
} from "@/lib/hospital-api";
import { cn } from "@/lib/utils";
import { beijingISO, duplicateNameDetail, loadEnabledGroups, loadMySkills, type SkillOption } from "./my-skills";
import { hasUsableMedcaseVersion } from "./medcase-format";

type Mode = "agent" | "group";
type Option = {
  id: string; name: string; description?: string | null; category?: string | null; member_count?: number; detail?: string;
};
const PREVIEW_SIZE = 20;
const MAX_ITEMS = 10000;

const newRequestId = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`);
const visitTypeLabel = (value: number) => (value === 2 ? "住院" : value === 1 ? "门诊" : "-");

export function BatchJobSubmitDialog(props: {
  open: boolean; onOpenChange: (open: boolean) => void; records: MedcaseRecord[]; mode: Mode;
  /** 在提交框里去掉的病案，同步取消背后列表里的勾选。 */
  onRemove?: (ids: string[]) => void;
}) {
  return props.open ? <SubmitForm key={props.mode} {...props} /> : null;
}

function SubmitForm({ onOpenChange, records: selectedRecords, mode, onRemove }: {
  onOpenChange: (open: boolean) => void; records: MedcaseRecord[]; mode: Mode; onRemove?: (ids: string[]) => void;
}) {
  const router = useRouter();
  const [removed, setRemoved] = useState<Set<string>>(() => new Set());
  const records = selectedRecords.filter((record) => !removed.has(record.id));
  const [blocked, setBlocked] = useState<BatchJobBlocked[]>([]);
  const [unreadIds, setUnreadIds] = useState<Set<string>>(() => new Set());
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState("");
  const [checkRetry, setCheckRetry] = useState(0);
  const [options, setOptions] = useState<Option[]>([]);
  const [optionsLoading, setOptionsLoading] = useState(true);
  const [optionsError, setOptionsError] = useState("");
  const [selected, setSelected] = useState("");
  const [members, setMembers] = useState<string[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [name, setName] = useState("");
  const [concurrency, setConcurrency] = useState(2);
  const [timed, setTimed] = useState(false);
  const [date, setDate] = useState("");
  const [search, setSearch] = useState("");
  const [previewPage, setPreviewPage] = useState(1);
  const [saving, setSaving] = useState(false);
  const request = useRef({ payload: "", id: "" });

  const loadOptions = () => {
    setOptionsLoading(true);
    setOptionsError("");
    (mode === "agent"
      ? loadMySkills({ runnableOnly: true }).then((skills: SkillOption[]) => {
          const detailOf = duplicateNameDetail(skills);
          return skills.map((s) => ({
            id: s.skill_id, name: s.skill_name, description: s.description, category: s.category, detail: detailOf(s),
          }));
        })
      : loadEnabledGroups().then((groups: AgentGroup[]) => groups.map((g) => ({
          id: g.id, name: g.name, description: g.description, member_count: g.member_count,
        }))))
      .then(setOptions)
      .catch((error) => setOptionsError(error instanceof Error ? error.message : "加载失败"))
      .finally(() => setOptionsLoading(false));
  };
  useEffect(loadOptions, [mode]);

  const selectedOption = options.find((o) => o.id === selected);
  useEffect(() => {
    if (!selectedOption) { setMembers([]); return; }
    if (mode === "agent") { setMembers([selectedOption.name]); return; }
    let cancelled = false;
    setMembers([]);
    setMembersLoading(true);
    getAgentGroup(selectedOption.id)
      .then((group) => {
        if (!cancelled) setMembers([...(group.members || [])].sort((a, b) => a.idx - b.idx).map((m) => m.name || "智能体已删除"));
      })
      .catch(() => { if (!cancelled) toast.error("组成员加载失败"); })
      .finally(() => { if (!cancelled) setMembersLoading(false); });
    return () => { cancelled = true; };
  }, [mode, selectedOption]);

  // 选定执行对象后，用主线运行前同一套检查标出不能运行的病案，不让它们跑起来才失败。
  const recordIds = records.map((record) => record.id).join(",");
  // 检查请求失败时不显示“可以运行”，标为“检查未完成”并可重试；提交时服务端仍按同一套检查拦截。
  useEffect(() => {
    setBlocked([]);
    setUnreadIds(new Set());
    setCheckError("");
    if (!selectedOption || !recordIds) return;
    let cancelled = false;
    setChecking(true);
    precheckBatchJob({ medcase_ids: recordIds.split(","), ...(mode === "agent" ? { agent_id: selectedOption.id } : { group_id: selectedOption.id }) })
      .then((result) => {
        if (cancelled) return;
        setBlocked(result.blocked || []);
        setUnreadIds(new Set(result.unread_ids || []));
      })
      .catch((error) => { if (!cancelled) setCheckError(error instanceof Error && error.message ? error.message : "检查失败"); })
      .finally(() => { if (!cancelled) setChecking(false); });
    return () => { cancelled = true; };
  }, [mode, selectedOption, recordIds, checkRetry]);
  const blockedByRecord = new Map<string, BatchJobBlocked[]>();
  const currentIds = new Set(records.map((record) => record.id));
  for (const item of blocked.filter((entry) => currentIds.has(entry.medcase_id))) blockedByRecord.set(item.medcase_id, [...(blockedByRecord.get(item.medcase_id) || []), item]);
  const removeBlocked = () => {
    const ids = [...blockedByRecord.keys()];
    setRemoved((current) => new Set([...current, ...ids]));
    onRemove?.(ids);
  };

  const count = records.length * members.length;
  const unread = records.filter((record) => !hasUsableMedcaseVersion(record) || unreadIds.has(record.id)).length;
  const visibleOptions = options.filter((o) => o.name.toLowerCase().includes(search.trim().toLowerCase()));
  const page = Math.min(previewPage, Math.max(1, Math.ceil(records.length / PREVIEW_SIZE)));
  const preview = records.slice((page - 1) * PREVIEW_SIZE, page * PREVIEW_SIZE);
  const valid = unread === 0 && !!selectedOption && !!name.trim() && records.length > 0 && members.length > 0 && count <= MAX_ITEMS
    && Number.isInteger(concurrency) && concurrency >= 1 && concurrency <= 10 && (!timed || !!date);

  const choose = (option: Option) => {
    setSelected(option.id);
    setName(option.name);
  };

  const submit = async () => {
    if (saving || !valid) return;
    setSaving(true);
    try {
      const input = {
        job_name: name.trim(),
        medcase_ids: records.map((r) => r.id),
        concurrency,
        scheduled_at: timed ? beijingISO(date) : null,
        ...(mode === "agent" ? { agent_id: selected } : { group_id: selected }),
      };
      const signature = JSON.stringify(input);
      if (request.current.payload !== signature) request.current = { payload: signature, id: newRequestId() };
      const job = await createBatchJob({ ...input, request_id: request.current.id });
      toast.success("任务已提交");
      onOpenChange(false);
      router.push(`/med-cases/jobs?job_id=${encodeURIComponent(job.id)}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "提交失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !saving && onOpenChange(open)}>
      <DialogContent className="flex max-h-[90vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-6xl">
        <DialogHeader className="shrink-0 border-b p-5 pr-12 text-left">
          <DialogTitle>{mode === "agent" ? "智能体任务" : "智能体组任务"}</DialogTitle>
          <DialogDescription>确认病案与执行对象，配置任务后提交。</DialogDescription>
        </DialogHeader>
        <div className="min-h-0 space-y-5 overflow-y-auto p-5">
          <section className="overflow-hidden rounded-md border">
            <div className="flex items-center justify-between border-b bg-muted/30 px-4 py-2.5">
              <h2 className="text-sm font-semibold">已选病案</h2>
              <span className="text-xs text-muted-foreground">共 {records.length} 个</span>
            </div>
            <TableFrame>
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  {["序号", "病案编码", "姓名", "就诊类型", "就诊号", "就诊日期", "能否运行"].map((label) => (
                    <TableHead key={label} className="px-3 py-2 text-xs">{label}</TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {preview.map((record, index) => (
                  <TableRow key={record.id}>
                    <TableCell className="px-3 py-2 text-xs">{(page - 1) * PREVIEW_SIZE + index + 1}</TableCell>
                    <TableCell className="px-3 py-2 font-mono text-xs">{record.mc_code || record.patient_code || "-"}</TableCell>
                    <TableCell className="px-3 py-2 text-sm">{record.patient_name || "-"}</TableCell>
                    <TableCell className="px-3 py-2 text-xs">{visitTypeLabel(record.visit_type)}</TableCell>
                    <TableCell className="px-3 py-2 font-mono text-xs">{record.visit_number || "-"}</TableCell>
                    <TableCell className="px-3 py-2 text-xs">{record.visit_date?.slice(0, 10) || "-"}</TableCell>
                    <TableCell className="max-w-[320px] px-3 py-2 text-xs">
                      {blockedByRecord.has(record.id) ? (
                        <span className="text-destructive" data-testid="record-blocked">
                          {blockedByRecord.get(record.id)!.map((item) => `「${item.agent_name}」不能运行：${item.message}`).join("；")}
                        </span>
                      ) : !hasUsableMedcaseVersion(record) || unreadIds.has(record.id) ? (
                        <span className="text-destructive">尚未读入，请先读入并等待整理完成</span>
                      ) : selectedOption ? (checking ? "检查中…" : checkError ? (
                        <span className="text-muted-foreground" data-testid="record-check-incomplete">检查未完成</span>
                      ) : "可以运行") : "-"}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </TableFrame>
            {checkError && (
              <div role="alert" className="flex flex-wrap items-center gap-2 border-t px-4 py-2 text-xs text-destructive">
                运行前检查未完成：{checkError}
                <Button variant="outline" size="sm" onClick={() => setCheckRetry((value) => value + 1)}>重新检查</Button>
              </div>
            )}
            {records.length > PREVIEW_SIZE && (
              <div className="border-t px-3">
                <DataTablePagination page={page} pageSize={PREVIEW_SIZE} total={records.length}
                  onPageChange={setPreviewPage} onPageSizeChange={() => undefined} pageSizeOptions={[PREVIEW_SIZE]} />
              </div>
            )}
          </section>

          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-sm font-semibold">选择{mode === "agent" ? "智能体" : "智能体组"}</h2>
              <div className="relative w-full sm:w-72">
                <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                <Input className="h-9 pl-9" aria-label="搜索执行对象" value={search} disabled={saving}
                  placeholder={mode === "agent" ? "搜索智能体" : "搜索智能体组"} onChange={(e) => setSearch(e.target.value)} />
              </div>
            </div>
            {optionsLoading ? (
              <p className="py-6 text-center text-sm text-muted-foreground">加载中…</p>
            ) : optionsError ? (
              <div role="alert" className="flex items-center gap-2 text-sm text-destructive">
                执行对象加载失败：{optionsError}
                <Button variant="outline" size="sm" onClick={loadOptions}>重试</Button>
              </div>
            ) : !visibleOptions.length ? (
              <p className="rounded-md border p-6 text-center text-sm text-muted-foreground">
                {options.length
                  ? "没有匹配的执行对象，请调整搜索条件。"
                  : mode === "agent"
                    ? "暂无可运行的智能体，请先发布智能体后重试。"
                    : "暂无可用对象，请先创建智能体或设置智能体组。"}
              </p>
            ) : mode === "agent" ? (
              <fieldset disabled={saving} className="grid max-h-72 gap-3 overflow-y-auto sm:grid-cols-2 lg:grid-cols-3">
                <legend className="sr-only">执行对象</legend>
                {visibleOptions.map((option) => (
                  <label key={option.id} className={cn("flex cursor-pointer items-start gap-3 rounded-md border p-3",
                    selected === option.id ? "border-primary bg-primary/5" : "hover:bg-muted/40")}>
                    <input type="radio" name="execution-object" className="mt-1 shrink-0 accent-primary"
                      checked={selected === option.id} onChange={() => choose(option)} />
                    <span className="min-w-0 space-y-1">
                      <span className="block break-all text-sm font-medium">{option.name}</span>
                      {option.detail && <span className="block text-xs text-muted-foreground">{option.detail}</span>}
                      <span className="block text-xs text-primary">{option.category || "未分类"}</span>
                      <span className="line-clamp-2 block break-all text-xs text-muted-foreground">{option.description || "暂无描述"}</span>
                    </span>
                  </label>
                ))}
              </fieldset>
            ) : (
              <TableFrame className="max-h-72 rounded-md border">
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      {["选择", "组名", "描述", "成员数"].map((label) => (
                        <TableHead key={label} className="px-3 py-2 text-xs">{label}</TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {visibleOptions.map((option) => (
                      <TableRow key={option.id} data-state={selected === option.id ? "selected" : undefined}>
                        <TableCell className="px-3 py-2">
                          <input type="radio" name="execution-object" className="accent-primary" aria-label={option.name}
                            checked={selected === option.id} disabled={saving} onChange={() => choose(option)} />
                        </TableCell>
                        <TableCell className="max-w-[260px] truncate px-3 py-2 text-sm font-medium" title={option.name}>{option.name}</TableCell>
                        <TableCell className="max-w-[360px] truncate px-3 py-2 text-xs" title={option.description || ""}>
                          {option.description || "-"}
                        </TableCell>
                        <TableCell className="px-3 py-2 text-xs">{option.member_count}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableFrame>
            )}
            {selectedOption && (
              <div className="space-y-2 rounded-md border bg-muted/20 p-3 text-sm">
                <p className="break-all font-medium">已选：{selectedOption.name}</p>
                {mode === "group" && (membersLoading ? (
                  <p className="text-muted-foreground">正在加载组成员…</p>
                ) : members.length ? (
                  <ol className="grid max-h-32 list-inside list-decimal gap-1 overflow-auto text-muted-foreground sm:grid-cols-2">
                    {members.map((member, index) => <li key={index} className="break-all">{member}</li>)}
                  </ol>
                ) : (
                  <p className="text-muted-foreground">组内暂无智能体，请先设置组成员。</p>
                ))}
              </div>
            )}
          </section>

          <section className="space-y-3 rounded-md border p-4">
            <h2 className="text-sm font-semibold">任务配置</h2>
            <fieldset disabled={saving} className="grid gap-3 sm:grid-cols-2">
              <Field label="任务名称">
                <Input aria-label="任务名称" maxLength={255} value={name} onChange={(e) => setName(e.target.value)} />
              </Field>
              <Field label="并发数（1–10）">
                <Input aria-label="并发数（1–10）" type="number" min={1} max={10} step={1} value={concurrency}
                  onChange={(e) => setConcurrency(Number(e.target.value))} />
              </Field>
              <Field label="执行方式">
                <Select value={timed ? "timed" : "now"} onValueChange={(value) => setTimed(value === "timed")}>
                  <SelectTrigger aria-label="执行方式"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="now">立即执行</SelectItem>
                    <SelectItem value="timed">定时执行（北京时间）</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              {timed && (
                <Field label="定时执行时间（北京时间）">
                  <Input aria-label="定时执行时间" type="datetime-local" value={date} onChange={(e) => setDate(e.target.value)} />
                </Field>
              )}
            </fieldset>
            <p className="text-xs text-muted-foreground">
              每条任务使用本账号已读入并整理完成的病案版本。同一患者有至少两份有效报告时，自动生成综合报告。
            </p>
            {blockedByRecord.size > 0 && (
              <div role="alert" className="flex flex-wrap items-center gap-2 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
                <span>有 {blockedByRecord.size} 份病案不能由所选智能体运行（原因见上表“能否运行”列）。直接提交时这些会记为“未运行”并写明原因。</span>
                <Button variant="outline" size="sm" disabled={saving} onClick={removeBlocked}>从本次任务中去掉这些病案</Button>
              </div>
            )}
            {unread > 0 ? <p role="alert" className="text-sm text-destructive">所选 {unread} 份病案尚未完成读入，请返回病历管理读入后再提交整批任务。</p> : null}
            {count > MAX_ITEMS && (
              <p role="alert" className="text-sm text-destructive">任务明细不能超过 {MAX_ITEMS} 条，请减少病案或组成员数量。</p>
            )}
          </section>
        </div>
        <DialogFooter className="shrink-0 flex-col gap-3 border-t p-4 sm:flex-row sm:items-center">
          <p className="mr-auto text-sm text-muted-foreground">
            已选 {records.length} 个病案 · 预计 <strong className="text-foreground">{count}</strong> 条任务明细
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" disabled={saving} onClick={() => onOpenChange(false)}>取消</Button>
            <Button disabled={saving || optionsLoading || !valid} onClick={submit}>
              {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {saving ? "提交中…" : "提交任务"}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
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
