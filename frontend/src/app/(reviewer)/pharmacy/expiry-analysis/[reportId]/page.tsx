"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { confirm } from "@/components/ui/confirm";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, Download, Loader2, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardContent } from "@/components/ui/card";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import {
  PHARMACY_KIND_LABELS,
  ReportUploadEditor,
  createUploadDraft,
  isUploadDraftReady,
  type PharmacyUploadDraft,
} from "@/components/pharmacy/ReportUploadEditor";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  type PharmacyReportDetail,
  type PharmacyRoom,
  deletePharmacyUpload,
  downloadPharmacyReport,
  getPharmacyReport,
  listPharmacyRooms,
  uploadPharmacyReportFiles,
} from "@/lib/hospital-api";
import { TableFrame } from "@/components/ui/table-frame";

const LEVEL_VARIANT: Record<string, "danger" | "warning" | "info" | "success"> = {
  临床: "danger",
  困难: "warning",
  紧急: "info",
  正常: "success",
};

function splitNote(note: string): { level: string; rest: string } {
  const index = note.indexOf("；");
  if (index < 0) return { level: "", rest: note };
  return { level: note.slice(0, index), rest: note.slice(index + 1) };
}

export default function PharmacyExpiryReportPage() {
  const params = useParams<{ reportId: string }>();
  const reportId = params?.reportId ?? "";

  const [detail, setDetail] = useState<PharmacyReportDetail | null>(null);
  const [rooms, setRooms] = useState<PharmacyRoom[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [drafts, setDrafts] = useState<PharmacyUploadDraft[]>([createUploadDraft()]);
  const [roomFilter, setRoomFilter] = useState("");
  const [levelFilter, setLevelFilter] = useState("");
  const [slowMovingFilter, setSlowMovingFilter] = useState("");

  const load = useCallback(async (): Promise<void> => {
    if (!reportId) return;
    setLoading(true);
    setError("");
    try {
      const [reportDetail, roomItems] = await Promise.all([
        getPharmacyReport(reportId),
        listPharmacyRooms(),
      ]);
      setDetail(reportDetail);
      setRooms(roomItems);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载报表失败");
    } finally {
      setLoading(false);
    }
  }, [reportId]);

  useEffect(() => {
    void load();
  }, [load]);

  const items = useMemo(() => {
    const all = detail?.items ?? [];
    return all.filter(
      (item) =>
        (!roomFilter || item.room_id === roomFilter)
        && (!levelFilter || item.level === levelFilter)
        && (!slowMovingFilter || (slowMovingFilter === "yes") === item.slow_moving),
    );
  }, [detail, roomFilter, levelFilter, slowMovingFilter]);

  const filtering = Boolean(roomFilter || levelFilter || slowMovingFilter);

  async function handleUpload(): Promise<void> {
    const usable = drafts.filter(isUploadDraftReady);
    if (usable.length === 0) {
      toast.error("请选择文件，并指定所属药房（追溯码信息除外）和类型");
      return;
    }
    setUploading(true);
    let failed = 0;
    try {
      for (const draft of usable) {
        try {
          await uploadPharmacyReportFiles(reportId, {
            room_id: draft.kind === "trace" ? undefined : draft.room_id,
            kind: draft.kind,
            files: draft.files,
          });
        } catch (err) {
          failed += 1;
          toast.error(`${PHARMACY_KIND_LABELS[draft.kind]}上传失败：${err instanceof Error ? err.message : "未知错误"}`);
        }
      }
      if (failed === 0) toast.success("上传完成");
      setDrafts([createUploadDraft()]);
      await load();
    } finally {
      setUploading(false);
    }
  }

  async function handleDeleteUpload(uploadId: string, fileName: string): Promise<void> {
    if (!(await confirm(`删除上传文件「${fileName}」？该文件的数据会从报表中移除。`))) return;
    try {
      await deletePharmacyUpload(reportId, uploadId);
      toast.success("已删除");
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "删除失败");
    }
  }

  async function handleExport(): Promise<void> {
    try {
      await downloadPharmacyReport(reportId);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "导出失败");
    }
  }

  if (loading) {
    return (
      <>
        <Header />
        <Main><div role="status" aria-label="正在加载报表" aria-busy="true"><SectionSkeleton rows={8} variant="table" /></div></Main>
      </>
    );
  }

  if (error || !detail) {
    return (
      <>
        <Header />
        <Main>
          <Card className="gap-0 overflow-hidden"><CardContent className="px-0">
            <div className="space-y-3 p-6 text-center">
              <p className="text-muted-foreground">{error || "报表不存在"}</p>
              <Button asChild variant="outline">
                <Link href="/pharmacy/expiry-analysis">返回报表列表</Link>
              </Button>
            </div>
          </CardContent></Card>
        </Main>
      </>
    );
  }

  const levels = detail.summary.levels;

  return (
    <>
      <Header />
      <Main>
        <div className="flex flex-wrap items-center gap-3">
          <Button asChild variant="ghost" size="sm">
            <Link href="/pharmacy/expiry-analysis"><ArrowLeft className="mr-1 h-4 w-4" />报表列表</Link>
          </Button>
          <h1 className="text-2xl font-bold tracking-tight">{detail.report.title}</h1>
          <span className="text-sm text-muted-foreground">
            {detail.report.created_by_name || ""} · {detail.uploads.length} 个文件
          </span>
          <Button className="ml-auto" variant="outline" onClick={() => void handleExport()}>
            <Download className="mr-2 h-4 w-4" />
            导出报表
          </Button>
        </div>

        <div className="flex flex-wrap gap-2 text-sm">
          <Badge variant="outline">共 {detail.summary.total} 条</Badge>
          {filtering ? <Badge variant="outline">筛选后 {items.length} 条</Badge> : null}
          <Badge variant="danger">临床 {levels["临床"] ?? 0}</Badge>
          <Badge variant="warning">困难 {levels["困难"] ?? 0}</Badge>
          <Badge variant="info">紧急 {levels["紧急"] ?? 0}</Badge>
          <Badge variant="success">正常 {levels["正常"] ?? 0}</Badge>
          <Badge variant="secondary">滞销 {detail.summary.slow_moving}</Badge>
        </div>

        <PageSectionCard title="上传文件" description="可继续补充或替换文件；同一药品名称+规格会合并计算。">
          {detail.uploads.length > 0 ? (
            <TableFrame contentClassName="px-6 pb-2 pt-4">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[150px]">药房</TableHead>
                    <TableHead className="w-[120px]">类型</TableHead>
                    <TableHead>文件名</TableHead>
                    <TableHead className="w-[90px]">数据行</TableHead>
                    <TableHead className="w-[70px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {detail.uploads.map((upload) => (
                    <TableRow key={upload.upload_id}>
                      <TableCell>{upload.room_name || "—"}</TableCell>
                      <TableCell>{upload.kind_label}</TableCell>
                      <TableCell className="max-w-[420px] truncate" title={upload.file_name}>{upload.file_name}</TableCell>
                      <TableCell>{upload.row_count}</TableCell>
                      <TableCell>
                        <Button
                          variant="ghost"
                          size="sm"
                          title="删除该文件"
                          onClick={() => void handleDeleteUpload(upload.upload_id, upload.file_name)}
                        >
                          <Trash2 className="h-4 w-4" />
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableFrame>
          ) : (
            <p className="px-6 py-4 text-sm text-muted-foreground">还没有上传文件。</p>
          )}
          <div className="space-y-3 border-t border-faint px-6 py-4">
            <ReportUploadEditor drafts={drafts} rooms={rooms} onChange={setDrafts} disabled={uploading} />
            <Button onClick={() => void handleUpload()} disabled={uploading}>
              {uploading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Upload className="mr-2 h-4 w-4" />}
              上传到本报表
            </Button>
          </div>
        </PageSectionCard>

        <PageSectionCard
          title="分析结果"
          description="近效期（8 个月内）为临床等级，不显示负责人；本月消耗不完为紧急，显示药库负责人；2 个月消耗不完为困难，显示总负责人；库存 2 个月以上消耗不完同时计为滞销。"
          action={
            <div className="flex flex-wrap items-center gap-2">
              <select
                className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
                value={roomFilter}
                onChange={(event) => setRoomFilter(event.target.value)}
                aria-label="按药房筛选"
              >
                <option value="">全部药房</option>
                {rooms.map((room) => (
                  <option key={room.room_id} value={room.room_id}>{room.name}</option>
                ))}
              </select>
              <select
                className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
                value={levelFilter}
                onChange={(event) => setLevelFilter(event.target.value)}
                aria-label="按等级筛选"
              >
                <option value="">全部等级</option>
                {Object.keys(LEVEL_VARIANT).map((level) => (
                  <option key={level} value={level}>{level}</option>
                ))}
              </select>
              <select
                className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
                value={slowMovingFilter}
                onChange={(event) => setSlowMovingFilter(event.target.value)}
                aria-label="按是否滞销筛选"
              >
                <option value="">全部（含滞销）</option>
                <option value="yes">只看滞销</option>
                <option value="no">只看非滞销</option>
              </select>
              {filtering ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setRoomFilter("");
                    setLevelFilter("");
                    setSlowMovingFilter("");
                  }}
                >
                  清空筛选
                </Button>
              ) : null}
            </div>
          }
        >
          {items.length === 0 ? (
            <div className="p-6 text-center text-muted-foreground">
              {detail.items.length === 0
                ? "暂无数据，请先上传库存 / 消耗 / 追溯码信息"
                : "没有符合筛选条件的数据，清空筛选后查看全部"}
            </div>
          ) : (
            <TableFrame contentClassName="px-6 py-5">
                <Table>
                  <TableHeader className="sticky top-0 z-10">
                    <TableRow>
                      <TableHead className="w-[130px]">药房</TableHead>
                      <TableHead className="w-[180px]">药品名称</TableHead>
                      <TableHead className="w-[130px]">规格</TableHead>
                      <TableHead className="w-[70px]">单位</TableHead>
                      <TableHead className="w-[90px]">库存数量</TableHead>
                      <TableHead className="w-[90px]">消耗数量</TableHead>
                      <TableHead className="min-w-[320px]">消耗情况</TableHead>
                      <TableHead className="w-[80px]">是否滞销</TableHead>
                      <TableHead className="min-w-[220px]">处理方式</TableHead>
                      <TableHead className="w-[110px]">总负责人</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((item) => {
                      const note = splitNote(item.consumption_note);
                      return (
                        <TableRow key={`${item.room_id}-${item.drug_name}-${item.spec}`}>
                          <TableCell>{item.room_name}</TableCell>
                          <TableCell className="font-medium">{item.drug_name}</TableCell>
                          <TableCell>{item.spec || "—"}</TableCell>
                          <TableCell>{item.unit || "—"}</TableCell>
                          <TableCell>{item.stock_qty}</TableCell>
                          <TableCell>{item.consumption_qty}</TableCell>
                          <TableCell>
                            <div className="space-y-1">
                              {note.level ? (
                                <Badge variant={LEVEL_VARIANT[item.level] ?? "outline"}>{note.level}</Badge>
                              ) : null}
                              <p className="text-xs leading-5 text-muted-foreground">{note.rest}</p>
                            </div>
                          </TableCell>
                          <TableCell>
                            <Badge variant={item.slow_moving ? "destructive" : "secondary"}>
                              {item.slow_moving ? "是" : "否"}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-sm">{item.handling || "—"}</TableCell>
                          <TableCell>{item.owner_name || "—"}</TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
            </TableFrame>
          )}
        </PageSectionCard>
      </Main>
    </>
  );
}
