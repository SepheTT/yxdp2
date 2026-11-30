"use client";

/** 创建任务弹窗：标题 / 任务内容 / 截止日期 / 执行人多选。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Plus, Search } from "lucide-react";
import { toast } from "sonner";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Textarea } from "@/components/ui/textarea";
import {
  createOrgTask,
  listTaskMembers,
  taskDueInputToISO,
  type TaskMember,
} from "@/lib/hospital-api";
import { cn } from "@/lib/utils";

type Props = { open: boolean; onOpenChange: (open: boolean) => void; onCreated: () => void };

export function TaskCreateDialog({ open, onOpenChange, onCreated }: Props) {
  return open ? <CreateForm key="task-create" onOpenChange={onOpenChange} onCreated={onCreated} /> : null;
}

function CreateForm({ onOpenChange, onCreated }: Omit<Props, "open">) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [dueAt, setDueAt] = useState("");
  const [keyword, setKeyword] = useState("");
  const [members, setMembers] = useState<TaskMember[]>([]);
  const [membersLoading, setMembersLoading] = useState(true);
  const [membersFailed, setMembersFailed] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const loadVersion = useRef(0);

  const loadMembers = useCallback((text: string) => {
    const version = ++loadVersion.current;
    setMembersLoading(true);
    setMembersFailed(false);
    listTaskMembers(text.trim())
      .then((items) => { if (version === loadVersion.current) setMembers(items); })
      .catch(() => { if (version === loadVersion.current) { setMembers([]); setMembersFailed(true); } })
      .finally(() => { if (version === loadVersion.current) setMembersLoading(false); });
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => loadMembers(keyword), 250);
    return () => { window.clearTimeout(timer); loadVersion.current += 1; };
  }, [keyword, loadMembers]);

  const toggle = (id: string) =>
    setSelected((prev) => (prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]));

  const submitDisabled = saving || !title.trim() || selected.length === 0;

  async function submit() {
    if (!title.trim()) { toast.error("请填写任务标题"); return; }
    if (selected.length === 0) { toast.error("请选择执行人"); return; }
    const dueISO = taskDueInputToISO(dueAt);
    if (dueAt && !dueISO) { toast.error("截止日期格式不正确"); return; }
    setSaving(true);
    try {
      await createOrgTask({ title: title.trim(), content: content.trim(), assignee_ids: selected, due_at: dueISO });
      toast.success(`任务已创建，指派给 ${selected.length} 位执行人`);
      onCreated();
      onOpenChange(false);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] max-w-2xl flex-col overflow-hidden">
        <DialogHeader>
          <DialogTitle>新建任务</DialogTitle>
          <DialogDescription>选择执行人，填写任务内容与截止日期</DialogDescription>
        </DialogHeader>

        <div className="flex-1 space-y-4 overflow-y-auto pr-1">
          <div className="space-y-1.5">
            <Label>任务标题 *</Label>
            <Input value={title} onChange={(event) => setTitle(event.target.value)}
              placeholder="例如：三季度处方点评汇总" maxLength={255} />
          </div>

          <div className="space-y-1.5">
            <Label>任务内容</Label>
            <Textarea value={content} onChange={(event) => setContent(event.target.value)}
              placeholder="写清楚要做什么、做到什么标准、产物交付在哪里……" rows={4} />
          </div>

          <div className="space-y-1.5">
            <Label>截止日期</Label>
            <Input type="datetime-local" value={dueAt} onChange={(event) => setDueAt(event.target.value)}
              aria-label="截止日期" />
            <p className="text-xs text-slate-400">设置后按截止时间排序，逾期会标红提醒</p>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <Label>执行人 *</Label>
              <span className="text-xs text-slate-400">已选 {selected.length} 人</span>
            </div>
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <Input value={keyword} onChange={(event) => setKeyword(event.target.value)}
                placeholder="按姓名搜索成员" className="pl-8" />
            </div>
            <ScrollArea className="h-56 rounded-lg border border-slate-200">
              {membersLoading ? (
                <p className="p-4 text-sm text-slate-400">加载成员中…</p>
              ) : members.length === 0 ? (
                <p className="p-4 text-sm text-slate-400">
                  {membersFailed ? "成员加载失败，请稍后重试" : "没有符合条件的成员"}
                </p>
              ) : (
                <div className="divide-y divide-slate-100">
                  {members.map((member) => {
                    const checked = selected.includes(member.user_id);
                    return (
                      <label key={member.user_id}
                        className={cn("flex cursor-pointer items-center gap-3 px-3 py-2.5 transition-colors",
                          checked ? "bg-primary/5" : "hover:bg-slate-50")}>
                        <Checkbox checked={checked} onCheckedChange={() => toggle(member.user_id)}
                          aria-label={`选择${member.name || member.user_id}`} />
                        <Avatar className="h-8 w-8">
                          <AvatarFallback>{(member.name || "?").slice(0, 1)}</AvatarFallback>
                        </Avatar>
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-medium text-slate-700">
                            {member.name || "未命名成员"}
                            {member.is_self ? <span className="ml-1.5 text-xs text-primary">（我）</span> : null}
                          </p>
                          <p className="truncate text-xs text-slate-400">
                            {[member.department, member.role].filter(Boolean).join(" · ") || "暂无部门信息"}
                          </p>
                        </div>
                      </label>
                    );
                  })}
                </div>
              )}
            </ScrollArea>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>取消</Button>
          <Button onClick={submit} disabled={submitDisabled}>
            {saving ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Plus className="mr-1 h-4 w-4" />}
            {saving ? "创建中…" : "创建任务"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
