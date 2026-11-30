"use client";

import { useEffect, useState } from "react";
import { confirm } from "@/components/ui/confirm";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Download, FileSpreadsheet, Loader2, Plus, Trash2 } from "lucide-react";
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
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
  type PharmacyReportSummary,
  type PharmacyRoom,
  createPharmacyReport,
  deletePharmacyReport,
  downloadPharmacyTemplate,
  listPharmacyReports,
  listPharmacyRooms,
  uploadPharmacyReportFiles,
} from "@/lib/hospital-api";

function formatTime(value: string): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

export default function PharmacyExpiryAnalysisPage() {
  const router = useRouter();
  const [reports, setReports] = useState<PharmacyReportSummary[]>([]);
  const [rooms, setRooms] = useState<PharmacyRoom[]>([]);
  const [loading, setLoading] = useState(true);

  const [createOpen, setCreateOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [drafts, setDrafts] = useState<PharmacyUploadDraft[]>([createUploadDraft()]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void load();
  }, []);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const [reportItems, roomItems] = await Promise.all([listPharmacyReports(), listPharmacyRooms()]);
      setReports(reportItems);
      setRooms(roomItems);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载报表失败");
    } finally {
      setLoading(false);
    }
  }

  function openCreate(): void {
    const today = new Date();
    const stamp = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
    setTitle(`${stamp} 药品近效期分析`);
    setDrafts([createUploadDraft()]);
    setCreateOpen(true);
  }

  async function handleCreate(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    const cleanTitle = title.trim();
    if (!cleanTitle) {
      toast.error("请输入报表名称");
      return;
    }
    const usable = drafts.filter(isUploadDraftReady);
    if (usable.length === 0) {
      toast.error("请至少选择一份文件，并指定所属药房（追溯码信息除外）和类型");
      return;
    }
    if (rooms.length === 0 && usable.some((draft) => draft.kind !== "trace")) {
      toast.error("还没有药房，请先在“维护药房基础数据”里新建药房");
      return;
    }
    setSaving(true);
    try {
      const created = await createPharmacyReport({ title: cleanTitle });
      let failed = 0;
      for (const draft of usable) {
        try {
          await uploadPharmacyReportFiles(created.report_id, {
            room_id: draft.kind === "trace" ? undefined : draft.room_id,
            kind: draft.kind,
            files: draft.files,
          });
        } catch (error) {
          failed += 1;
          toast.error(`${PHARMACY_KIND_LABELS[draft.kind]}上传失败：${error instanceof Error ? error.message : "未知错误"}`);
        }
      }
      if (failed === 0) {
        toast.success("报表已创建");
      }
      setCreateOpen(false);
      router.push(`/pharmacy/expiry-analysis/${created.report_id}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "新建报表失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(report: PharmacyReportSummary): Promise<void> {
    if (!(await confirm(`删除报表「${report.title}」？上传的文件和结果会一并删除。`))) return;
    try {
      await deletePharmacyReport(report.report_id);
      toast.success("报表已删除");
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "删除报表失败");
    }
  }

  async function handleTemplate(kind: "stock" | "consumption" | "trace"): Promise<void> {
    try {
      await downloadPharmacyTemplate(kind);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "下载模板失败");
    }
  }

  return (
    <>
      <Header />
      <Main>
        <div className="clinical-list-heading">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">药品近效期分析</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              上传库存、消耗、追溯码信息后，按药房汇总库存与消耗，判断近效期、滞销与调拨去向。
            </p>
          </div>
          <Button onClick={openCreate}>
            <Plus className="mr-2 h-4 w-4" />
            新建报表
          </Button>
        </div>

        <PageSectionCard
          title="模板下载"
          description="按模板整理数据后上传；药品以“药品名称 + 规格”唯一识别。"
        >
          <div className="flex flex-wrap gap-2 px-6 py-5">
            {(["stock", "consumption", "trace"] as const).map((kind) => (
              <Button key={kind} variant="outline" onClick={() => void handleTemplate(kind)}>
                <Download className="mr-2 h-4 w-4" />
                {PHARMACY_KIND_LABELS[kind]}模板
              </Button>
            ))}
          </div>
          <div className="border-t border-faint px-6 py-3 text-xs text-muted-foreground">
            库存信息：药品名称、规格、单位、生产厂商、库存数量；消耗信息：药品名称、生产商、规格、单位、处方出库数、摆药出库数；
            追溯码信息：药品名称、规格、生产厂家、批价、有效期、批号、追溯码。
          </div>
        </PageSectionCard>

        <Card className="gap-0 overflow-hidden"><CardContent className="px-0">
          {loading ? (
            <div role="status" aria-label="正在加载报表列表" aria-busy="true"><SectionSkeleton rows={5} variant="table" /></div>
          ) : reports.length === 0 ? (
            <div className="p-6 text-center text-muted-foreground">暂无报表，点击“新建报表”开始</div>
          ) : (
            <TableFrame contentClassName="px-6 py-5">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>报表名称</TableHead>
                    <TableHead className="w-[140px]">创建人</TableHead>
                    <TableHead className="w-[190px]">创建时间</TableHead>
                    <TableHead className="w-[110px]">上传文件</TableHead>
                    <TableHead className="w-[100px]">涉及药房</TableHead>
                    <TableHead className="w-[140px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {reports.map((report) => (
                    <TableRow key={report.report_id}>
                      <TableCell className="font-medium">
                        <Link className="hover:underline" href={`/pharmacy/expiry-analysis/${report.report_id}`}>
                          {report.title}
                        </Link>
                      </TableCell>
                      <TableCell>{report.created_by_name || "—"}</TableCell>
                      <TableCell>{formatTime(report.created_at)}</TableCell>
                      <TableCell>{report.upload_count}</TableCell>
                      <TableCell>{report.room_count}</TableCell>
                      <TableCell>
                        <div className="flex gap-1">
                          <Button variant="ghost" size="sm" asChild title="查看报表">
                            <Link href={`/pharmacy/expiry-analysis/${report.report_id}`}>
                              <FileSpreadsheet className="h-4 w-4" />
                            </Link>
                          </Button>
                          <Button variant="ghost" size="sm" onClick={() => void handleDelete(report)} title="删除报表">
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableFrame>
          )}
        </CardContent></Card>

        <Dialog open={createOpen} onOpenChange={(next) => { if (!saving) setCreateOpen(next); }}>
          <DialogContent className="max-w-3xl">
            <DialogHeader>
              <DialogTitle>新建报表</DialogTitle>
              <DialogDescription>
                每一行选择想要上传的文件并指定类型（库存信息 / 消耗信息 / 追溯码信息），支持多文件；库存和消耗信息需选所属药房，追溯码信息与药房无关。
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleCreate} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="report-title">报表名称 *</Label>
                <Input
                  id="report-title"
                  value={title}
                  onChange={(event) => setTitle(event.target.value)}
                  required
                />
              </div>
              <ReportUploadEditor drafts={drafts} rooms={rooms} onChange={setDrafts} disabled={saving} />
              {rooms.length === 0 ? (
                <p className="text-sm text-destructive">
                  还没有药房：库存信息和消耗信息需要先选药房，请先在“维护药房基础数据”里新建药房；追溯码信息可以直接上传。
                </p>
              ) : null}
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setCreateOpen(false)} disabled={saving}>
                  取消
                </Button>
                <Button type="submit" disabled={saving}>
                  {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  创建并上传
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
      </Main>
    </>
  );
}
