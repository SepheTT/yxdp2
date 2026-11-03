"use client";

import { useEffect, useState } from "react";
import {
  type KbSubmissionItem,
  type KbSubmissionListResponse,
  listKbSubmissions,
  approveKbSubmission,
  rejectKbSubmission,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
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
import { Check, FileText, Loader2, X } from "lucide-react";
import { toast } from "sonner";

const STATUS_LABEL: Record<string, string> = {
  pending: "待审批",
  approved: "已通过",
  rejected: "已拒绝",
};
const STATUS_VARIANT: Record<string, "default" | "success" | "destructive" | "secondary"> = {
  pending: "default",
  approved: "success",
  rejected: "destructive",
};
const TIER_LABEL: Record<string, string> = {
  system: "全局",
  department: "部门级",
  personal: "个人",
};

function formatDate(v?: string | null): string {
  if (!v) return "-";
  try { return new Date(v).toLocaleString("zh-CN"); } catch { return v; }
}

export default function KbSubmissionsPage(): JSX.Element {
  const { user } = useAuth();
  const [data, setData] = useState<KbSubmissionListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [page, setPage] = useState(1);
  const pageSize = 20;

  // Reject dialog
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectId, setRejectId] = useState("");
  const [rejectReason, setRejectReason] = useState("");
  const [rejecting, setRejecting] = useState(false);

  useEffect(() => { void load(); }, [page, statusFilter]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listKbSubmissions({
        status: statusFilter || undefined,
        page,
        page_size: pageSize,
      });
      setData(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }

  async function handleApprove(requestId: string): Promise<void> {
    try {
      const result = await approveKbSubmission(requestId);
      toast.success(`已审批通过，KB 文档 ${result.created_doc_id} 已入库`);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "审批失败");
    }
  }

  function openReject(requestId: string): void {
    setRejectId(requestId);
    setRejectReason("");
    setRejectOpen(true);
  }

  async function handleReject(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    setRejecting(true);
    try {
      await rejectKbSubmission(rejectId, rejectReason.trim() || undefined);
      toast.success("已拒绝该上传申请");
      setRejectOpen(false);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "拒绝失败");
    } finally {
      setRejecting(false);
    }
  }

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.ceil(total / pageSize);

  return (
    <>
      <Header />
      <Main>
        <div className="mb-4 flex items-center justify-between">
          <h1 className="text-2xl font-bold tracking-tight">知识提交与审批</h1>
          <Select value={statusFilter} onValueChange={(v) => { setStatusFilter(v === "all" ? "" : v); setPage(1); }}>
            <SelectTrigger className="w-[140px]"><SelectValue placeholder="全部状态" /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">全部状态</SelectItem>
              <SelectItem value="pending">待审批</SelectItem>
              <SelectItem value="approved">已通过</SelectItem>
              <SelectItem value="rejected">已拒绝</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <PageSectionCard hideHeader title="上传申请列表">
          {loading ? (
            <div className="p-6 text-center text-muted-foreground">加载中...</div>
          ) : items.length === 0 ? (
            <div className="p-6 text-center text-muted-foreground">暂无上传申请</div>
          ) : (
            <>
              <div className="overflow-x-auto px-6 py-5">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>文档名称</TableHead>
                      <TableHead className="w-[80px]">层级</TableHead>
                      <TableHead className="w-[100px]">部门</TableHead>
                      <TableHead className="w-[100px]">提交者</TableHead>
                      <TableHead className="w-[80px]">状态</TableHead>
                      <TableHead className="w-[160px]">提交时间</TableHead>
                      <TableHead className="w-[140px]">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((item) => (
                      <TableRow key={item.request_id}>
                        <TableCell>
                          <div className="flex items-center gap-2">
                            <FileText className="h-4 w-4 text-muted-foreground shrink-0" />
                            <span className="font-medium">{item.doc_title}</span>
                          </div>
                          {item.approval_status === "pending" ? (
                            <span className="text-xs text-warning-fg">原始文件已上传，尚未入库为知识库文档</span>
                          ) : null}
                        </TableCell>
                        <TableCell>{TIER_LABEL[item.requested_kb_tier] ?? item.requested_kb_tier}</TableCell>
                        <TableCell>{item.requested_department_id || "-"}</TableCell>
                        <TableCell className="text-sm">{item.submitter_user_id}</TableCell>
                        <TableCell>
                          <Badge variant={STATUS_VARIANT[item.approval_status] ?? "secondary"}>
                            {STATUS_LABEL[item.approval_status] ?? item.approval_status}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-sm">{formatDate(item.created_at)}</TableCell>
                        <TableCell>
                          {item.approval_status === "pending" && item.submitter_user_id !== user?.user_id ? (
                            <div className="flex gap-1">
                              <Button variant="ghost" size="sm" onClick={() => void handleApprove(item.request_id)} title="通过">
                                <Check className="h-4 w-4 text-success-fg" />
                              </Button>
                              <Button variant="ghost" size="sm" onClick={() => openReject(item.request_id)} title="拒绝">
                                <X className="h-4 w-4 text-danger-fg" />
                              </Button>
                            </div>
                          ) : item.approval_status === "pending" ? (
                            <span className="text-xs text-muted-foreground">等待审批</span>
                          ) : item.approval_status === "approved" && item.created_doc_id ? (
                            <span className="text-xs text-muted-foreground">已入库</span>
                          ) : item.approval_status === "rejected" ? (
                            <span className="text-xs text-muted-foreground">{item.rejection_reason || "已拒绝"}</span>
                          ) : null}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>

              {totalPages > 1 ? (
                <div className="flex items-center justify-end gap-2 border-t border-faint px-6 py-4">
                  <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
                    上一页
                  </Button>
                  <span className="text-sm text-muted-foreground">{page} / {totalPages} (共 {total} 条)</span>
                  <Button variant="outline" size="sm" disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)}>
                    下一页
                  </Button>
                </div>
              ) : null}
            </>
          )}
        </PageSectionCard>

        {/* Reject Dialog */}
        <Dialog open={rejectOpen} onOpenChange={setRejectOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>拒绝上传申请</DialogTitle>
              <DialogDescription>被拒绝的文件不会入库为知识库文档。</DialogDescription>
            </DialogHeader>
            <form onSubmit={handleReject} className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium">拒绝原因（可选）</label>
                <Input
                  value={rejectReason}
                  onChange={(e) => setRejectReason(e.target.value)}
                  placeholder="简要说明拒绝原因"
                />
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setRejectOpen(false)}>取消</Button>
                <Button type="submit" variant="destructive" disabled={rejecting}>
                  {rejecting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  确认拒绝
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
      </Main>
    </>
  );
}
