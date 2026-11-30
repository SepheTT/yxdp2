"use client";

/** 任务详情弹窗：任务信息 / 执行人进度 / 产物时间线 / 状态流转操作。 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Ban, CheckCircle2, FileText, HandMetal, Loader2, XCircle } from "lucide-react";
import { toast } from "sonner";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  acceptOrgTask,
  cancelOrgTask,
  formatTaskDueDate,
  getOrgTask,
  reviewOrgTaskSubmission,
  TASK_STATUS_LABELS,
  type TaskDetail,
} from "@/lib/hospital-api";

import { ReviewStatusBadge, TaskProgressBar, TaskStatusBadge } from "./TaskStatusBadge";
import { TaskSubmitDialog } from "./TaskSubmitDialog";

type Props = {
  open: boolean; onOpenChange: (open: boolean) => void;
  taskId: string | null; onChanged: () => void;
};

export function TaskDetailDialog({ open, onOpenChange, taskId, onChanged }: Props) {
  return open && taskId ? (
    <DetailBody key={taskId} taskId={taskId} onOpenChange={onOpenChange} onChanged={onChanged} />
  ) : null;
}

function DetailBody({ taskId, onOpenChange, onChanged }: Omit<Props, "open" | "taskId"> & { taskId: string }) {
  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [submitOpen, setSubmitOpen] = useState(false);
  const [rejectId, setRejectId] = useState<string | null>(null);
  const [rejectComment, setRejectComment] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const loadVersion = useRef(0);

  const load = useCallback(() => {
    const version = ++loadVersion.current;
    setLoading(true);
    setFailed(false);
    getOrgTask(taskId)
      .then((next) => { if (version === loadVersion.current) setDetail(next); })
      .catch(() => { if (version === loadVersion.current) setFailed(true); })
      .finally(() => { if (version === loadVersion.current) setLoading(false); });
  }, [taskId]);

  useEffect(() => { load(); return () => { loadVersion.current += 1; }; }, [load]);

  async function mutate(key: string, action: () => Promise<TaskDetail>, success: string) {
    setBusy(key);
    try {
      await action();
      toast.success(success);
      load();
      onChanged();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
    } finally {
      setBusy(null);
    }
  }

  function reject() {
    if (!rejectId) return;
    if (!rejectComment.trim()) { toast.error("驳回时必须填写原因"); return; }
    void mutate(`reject-${rejectId}`,
      () => reviewOrgTaskSubmission(taskId, rejectId, "reject", rejectComment.trim()),
      "已驳回，执行人可再次提交",
    ).then(() => { setRejectId(null); setRejectComment(""); });
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] max-w-3xl flex-col overflow-hidden">
        {loading || !detail ? (
          <div className="p-8 text-center text-sm text-slate-400">
            {failed ? "任务加载失败" : "任务加载中…"}
          </div>
        ) : (
          <>
            <DialogHeader>
              <div className="flex items-start gap-2">
                <DialogTitle className="flex-1 leading-snug">{detail.task.title}</DialogTitle>
                <TaskStatusBadge status={detail.task.status} />
              </div>
              <DialogDescription>
                发起人 {detail.task.creator_name || "未知"} · 截止 {formatTaskDueDate(detail.task.due_at)} ·
                已完成 {detail.task.assignee_done}/{detail.task.assignee_total} ·
                产物 {detail.task.submission_total} 版
              </DialogDescription>
            </DialogHeader>

            <Tabs defaultValue="submissions" className="flex min-h-0 flex-1 flex-col">
              <TabsList className="w-fit">
                <TabsTrigger value="submissions">产物时间线（{detail.submissions.length}）</TabsTrigger>
                <TabsTrigger value="assignees">执行人（{detail.assignees.length}）</TabsTrigger>
                <TabsTrigger value="info">任务说明</TabsTrigger>
              </TabsList>

              <div className="mt-3 min-h-0 flex-1 overflow-hidden">
                <TabsContent value="submissions" className="m-0 h-full">
                  <ScrollArea className="h-[46vh] pr-4">
                    {detail.submissions.length === 0 ? (
                      <p className="py-8 text-center text-sm text-slate-400">
                        还没有产物提交，执行人提交后会出现在这里
                      </p>
                    ) : (
                      <ol className="relative ml-2 space-y-4 border-l border-slate-200 pl-5">
                        {detail.submissions.map((submission) => (
                          <li key={submission.id} className="relative">
                            <span className="absolute -left-[27px] top-1 h-3 w-3 rounded-full border-2 border-primary bg-white" />
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-medium text-slate-700">
                                第 {submission.version} 版 · {submission.assignee_name || "执行人"}
                              </span>
                              <ReviewStatusBadge status={submission.review_status} />
                              <span className="text-xs text-slate-400">
                                {new Date(submission.created_at).toLocaleString("zh-CN")}
                              </span>
                            </div>
                            {submission.content ? (
                              <p className="mt-1.5 whitespace-pre-wrap text-sm text-slate-600">
                                {submission.content}
                              </p>
                            ) : null}
                            {submission.attachments.length > 0 ? (
                              <div className="mt-1.5 flex flex-wrap gap-1.5">
                                {submission.attachments.map((file) => (
                                  <a key={file.url} href={file.url} target="_blank" rel="noreferrer"
                                    className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-1 text-xs text-primary hover:bg-slate-200">
                                    <FileText className="h-3.5 w-3.5" />
                                    {file.name || "附件"}
                                  </a>
                                ))}
                              </div>
                            ) : null}
                            {submission.review_comment ? (
                              <p className="mt-1.5 rounded-md bg-slate-50 px-2 py-1.5 text-xs text-slate-500">
                                验收意见：{submission.review_comment}
                              </p>
                            ) : null}
                            {submission.review_status === "pending" && detail.can.review ? (
                              <div className="mt-2 flex gap-2">
                                <Button size="sm" disabled={busy !== null}
                                  onClick={() => void mutate(`approve-${submission.id}`,
                                    () => reviewOrgTaskSubmission(taskId, submission.id, "approve", ""),
                                    "已验收通过")}>
                                  <CheckCircle2 className="mr-1 h-4 w-4" />通过
                                </Button>
                                <Button size="sm" variant="outline" disabled={busy !== null}
                                  onClick={() => { setRejectId(submission.id); setRejectComment(""); }}>
                                  <XCircle className="mr-1 h-4 w-4" />驳回
                                </Button>
                              </div>
                            ) : null}
                          </li>
                        ))}
                      </ol>
                    )}
                  </ScrollArea>
                </TabsContent>

                <TabsContent value="assignees" className="m-0 h-full">
                  <ScrollArea className="h-[46vh] pr-4">
                    <ul className="space-y-2">
                      {detail.assignees.map((assignee) => (
                        <li key={assignee.id}
                          className="flex items-center gap-3 rounded-lg border border-slate-200 px-3 py-2.5">
                          <Avatar className="h-9 w-9">
                            <AvatarFallback>{(assignee.name || "?").slice(0, 1)}</AvatarFallback>
                          </Avatar>
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm font-medium text-slate-700">
                              {assignee.name || "未命名成员"}
                            </p>
                            <p className="truncate text-xs text-slate-400">
                              {assignee.department || "暂无部门信息"}
                              {assignee.submission_count > 0 ? ` · 已提交 ${assignee.submission_count} 版` : ""}
                            </p>
                          </div>
                          <TaskStatusBadge status={assignee.status} assignee />
                        </li>
                      ))}
                    </ul>
                    <TaskProgressBar done={detail.task.assignee_done} total={detail.task.assignee_total} className="mt-3" />
                  </ScrollArea>
                </TabsContent>

                <TabsContent value="info" className="m-0 h-full">
                  <ScrollArea className="h-[46vh] pr-4">
                    {detail.task.content ? (
                      <p className="whitespace-pre-wrap text-sm leading-relaxed text-slate-600">{detail.task.content}</p>
                    ) : (
                      <p className="text-sm text-slate-400">发起人没有填写任务说明</p>
                    )}
                  </ScrollArea>
                </TabsContent>
              </div>
            </Tabs>

            <DialogFooter className="flex-wrap gap-2">
              {rejectId ? (
                <div className="w-full space-y-2 rounded-lg border border-red-200 bg-red-50/50 p-3">
                  <Label className="text-red-700">驳回原因（必填，执行人会看到）</Label>
                  <Textarea value={rejectComment} onChange={(event) => setRejectComment(event.target.value)}
                    placeholder="说清楚哪里不行、要怎么改……" rows={2} />
                  <div className="flex justify-end gap-2">
                    <Button variant="outline" size="sm" onClick={() => setRejectId(null)}>取消</Button>
                    <Button size="sm" variant="destructive" onClick={reject} disabled={busy !== null}>确认驳回</Button>
                  </div>
                </div>
              ) : (
                <>
                  {detail.can.accept ? (
                    <Button disabled={busy !== null}
                      onClick={() => void mutate("accept", () => acceptOrgTask(taskId), "已启动，任务进入进行中")}>
                      {busy === "accept" ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <HandMetal className="mr-1 h-4 w-4" />}
                      启动
                    </Button>
                  ) : null}
                  {detail.can.submit ? (
                    <Button variant={detail.my?.status === "pending" ? "outline" : "default"}
                      onClick={() => setSubmitOpen(true)} disabled={busy !== null}>
                      提交产物
                    </Button>
                  ) : null}
                  {detail.can.cancel ? (
                    <Button variant="ghost" className="text-slate-400" disabled={busy !== null}
                      onClick={() => void mutate("cancel", () => cancelOrgTask(taskId), "任务已取消")}>
                      <Ban className="mr-1 h-4 w-4" />取消任务
                    </Button>
                  ) : null}
                  {detail.task.status === "completed" ? (
                    <p className="flex items-center gap-1 text-xs text-green-600">
                      <CheckCircle2 className="h-4 w-4" />任务已全部完成（{TASK_STATUS_LABELS.completed}）
                    </p>
                  ) : null}
                </>
              )}
            </DialogFooter>

            <TaskSubmitDialog open={submitOpen} onOpenChange={setSubmitOpen} taskId={taskId}
              round={(detail.my?.submission_count || 0) + 1}
              onSubmitted={() => { load(); onChanged(); }} />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
