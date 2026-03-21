"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import {
  type ReviewType,
  type RunStatus,
  ReviewListItem,
  ReviewQuery,
  downloadReviewReport,
  listReviews,
  retryReview,
  reviewTypeLabel,
} from "@/lib/api";
import { FileSearch } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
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
import { DataTablePagination } from "@/components/ui/data-table-pagination";

const STATUS_VARIANT: Record<string, "secondary" | "info" | "success" | "danger" | "warning"> = {
  queued: "secondary",
  running: "info",
  success: "success",
  failed: "danger",
  blocked: "warning",
};

const OUTCOME_VARIANT: Record<string, "warning"> = {
  insufficient_info: "warning",
  blocked: "warning",
};

const ALL_VALUE = "__all__";

export default function ReviewListPage(): JSX.Element {
  const { user: authUser } = useAuth();
  const [items, setItems] = useState<ReviewListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState<ReviewQuery>({ page: 1, page_size: 10 });
  const [keywordInput, setKeywordInput] = useState("");
  const [total, setTotal] = useState(0);

  useEffect(() => {
    void load();
  }, [query]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listReviews(query);
      setItems(result.items);
      setTotal(result.total);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载分析列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function onRetry(runId: string): Promise<void> {
    try {
      const result = await retryReview(runId);
      toast.success(`重跑已创建：${result.run_id}`);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重跑失败");
    }
  }

  async function onDownload(
    runId: string,
    format: "markdown" | "pdf" | "doctor_markdown"
  ): Promise<void> {
    try {
      const blob = await downloadReviewReport(runId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      if (format === "pdf") {
        anchor.download = `${runId}.pdf`;
      } else if (format === "doctor_markdown") {
        anchor.download = `${runId}.doctor.md`;
      } else {
        anchor.download = `${runId}.md`;
      }
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "任务看板" }]} />
      <Main>
        <div className="max-w-[1400px] mx-auto">
            {/* Filters */}
            <div className="flex flex-wrap gap-3 mb-6 border border-border rounded-[6px] bg-card px-4 py-3">
              <Select
                onValueChange={(v) =>
                  setQuery((prev) => ({
                    ...prev,
                    status: (v === ALL_VALUE ? "" : v) as RunStatus | "",
                    page: 1,
                  }))
                }
              >
                <SelectTrigger className="w-[160px]">
                  <SelectValue placeholder="状态" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_VALUE}>全部</SelectItem>
                  <SelectItem value="queued">queued</SelectItem>
                  <SelectItem value="running">running</SelectItem>
                  <SelectItem value="success">success</SelectItem>
                  <SelectItem value="failed">failed</SelectItem>
                  <SelectItem value="blocked">blocked</SelectItem>
                </SelectContent>
              </Select>

              <Select
                onValueChange={(v) =>
                  setQuery((prev) => ({
                    ...prev,
                    review_type: (v === ALL_VALUE ? "" : v) as ReviewType | "",
                    page: 1,
                  }))
                }
              >
                <SelectTrigger className="w-[220px]">
                  <SelectValue placeholder="分析类型" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL_VALUE}>全部</SelectItem>
                  <SelectItem value="stroke_medication_review">脑卒中</SelectItem>
                  <SelectItem value="pneumonia_medication_review">肺炎</SelectItem>
                  <SelectItem value="ppi_medication_review">PPI</SelectItem>
                  <SelectItem value="antibiotic_medication_review">抗菌药</SelectItem>
                </SelectContent>
              </Select>

              <Input
                placeholder="关键词：Run ID/案例/案例标识"
                className="w-[260px]"
                value={keywordInput}
                onChange={(e) => setKeywordInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter")
                    setQuery((prev) => ({
                      ...prev,
                      keyword: keywordInput.trim(),
                      page: 1,
                    }));
                }}
              />

              <Input
                type="date"
                className="w-[180px]"
                placeholder="开始日期"
                onChange={(e) =>
                  setQuery((prev) => ({
                    ...prev,
                    date_from: e.target.value || undefined,
                    page: 1,
                  }))
                }
              />

              <Input
                type="date"
                className="w-[180px]"
                placeholder="结束日期"
                onChange={(e) =>
                  setQuery((prev) => ({
                    ...prev,
                    date_to: e.target.value || undefined,
                    page: 1,
                  }))
                }
              />

              <Button
                variant="outline"
                onClick={() =>
                  setQuery((prev) => ({
                    ...prev,
                    keyword: keywordInput.trim(),
                    page: 1,
                  }))
                }
              >
                查询
              </Button>
            </div>

            {/* Table */}
            <div className="overflow-x-auto rounded-[6px] border border-border bg-card">
              <Table className="min-w-[1500px]">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[240px]">Run ID</TableHead>
                    <TableHead>案例</TableHead>
                    <TableHead className="w-[160px]">案例标识</TableHead>
                    <TableHead>分析类型</TableHead>
                    <TableHead className="w-[120px]">状态</TableHead>
                    <TableHead className="w-[140px]">结果</TableHead>
                    <TableHead className="w-[240px]">创建时间</TableHead>
                    <TableHead className="w-[420px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading ? (
                    <TableRow>
                      <TableCell colSpan={8} className="text-center py-8">
                        <Loader2 className="h-6 w-6 animate-spin mx-auto text-muted-foreground" />
                      </TableCell>
                    </TableRow>
                  ) : items.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={8}
                        className="text-center py-16"
                      >
                        <div className="flex flex-col items-center gap-3">
                          <FileSearch className="size-16 text-muted-foreground/30" />
                          <div className="font-medium text-muted-foreground">尚无分析任务</div>
                          <p className="text-sm text-muted-foreground/70 max-w-[30ch]">创建新任务开始药学点评</p>
                          <Button variant="accent" size="sm" asChild>
                            <Link href="/reviews/new">开始新任务</Link>
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ) : (
                    items.map((record) => (
                      <TableRow key={record.run_id}>
                        <TableCell className="font-mono text-sm">
                          {record.run_id}
                        </TableCell>
                        <TableCell>{record.case_name}</TableCell>
                        <TableCell>{record.patient_id_masked}</TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1">
                            {record.review_types.map((type) => (
                              <Badge key={type} variant="outline" className="text-xs">
                                {reviewTypeLabel(type)}
                              </Badge>
                            ))}
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant={STATUS_VARIANT[record.status] ?? "secondary"}
                          >
                            {record.status}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          {record.final_outcome && (
                            <Badge
                              variant={OUTCOME_VARIANT[record.final_outcome] ?? "info"}
                            >
                              {record.final_outcome}
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell className="text-sm">
                          {record.created_at}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-2">
                            <Button variant="link" size="sm" className="h-auto p-0" asChild>
                              <Link href={`/reviews/${record.run_id}`}>
                                查看详情
                              </Link>
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() =>
                                void onDownload(record.run_id, "markdown")
                              }
                            >
                              导出MD
                            </Button>
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() =>
                                void onDownload(
                                  record.run_id,
                                  "doctor_markdown"
                                )
                              }
                            >
                              完整报告
                            </Button>
                            {(authUser?.role === "admin" || record.operator === authUser?.user_id) && (
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void onRetry(record.run_id)}
                              >
                                重跑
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

            <DataTablePagination
              page={query.page ?? 1}
              pageSize={query.page_size ?? 10}
              total={total}
              onPageChange={(page) =>
                setQuery((prev) => ({ ...prev, page }))
              }
              onPageSizeChange={(size) =>
                setQuery((prev) => ({ ...prev, page_size: size, page: 1 }))
              }
            />
        </div>
      </Main>
    </>
  );
}
