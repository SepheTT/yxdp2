"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  FileCheck2,
  Loader2,
  RefreshCw,
  Rocket,
  ShieldCheck,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { Textarea } from "@/components/ui/textarea";
import {
  getRuleCollectionDetail,
  listRuleCollections,
  publishRuleAssetCollection,
  reviewRuleAssetCandidateRows,
  signRuleCollection,
  type RuleAssetCandidateRow,
  type RuleCollectionDetail,
  type RuleCollectionOption,
} from "@/lib/api";

type BadgeVariant = "default" | "secondary" | "destructive" | "outline" | "success" | "warning" | "danger" | "info" | "accent";

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function textValue(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value).trim() : "";
}

function shortText(value: string | null | undefined, length = 10): string {
  if (!value) return "-";
  return value.length > length ? `${value.slice(0, length)}...` : value;
}

function formatTime(value: string | null | undefined): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿", pending: "待审核", in_review: "审核中", approved: "已通过",
  signed: "已签署", published: "已发布", rejected: "已拒绝", deprecated: "已停用",
};

function statusLabel(status: string | null | undefined) {
  return status ? STATUS_LABELS[status] || "状态待确认" : "未选择";
}

function statusVariant(status: string | null | undefined): BadgeVariant {
  if (status === "published" || status === "approved" || status === "signed") return "success";
  if (status === "pending" || status === "in_review") return "warning";
  if (status === "rejected" || status === "deprecated") return "danger";
  return "secondary";
}

function candidateCard(row: RuleAssetCandidateRow): Record<string, unknown> {
  return asRecord(asRecord(row.mapped_rule).rule_card_json);
}

function candidateMapped(row: RuleAssetCandidateRow): Record<string, unknown> {
  return asRecord(row.mapped_rule);
}

function candidateSourceRef(row: RuleAssetCandidateRow): Record<string, unknown> {
  const refs = candidateCard(row).source_refs;
  if (!Array.isArray(refs) || refs.length === 0) return {};
  return asRecord(refs[0]);
}

function candidateField(row: RuleAssetCandidateRow, key: string): string {
  const mapped = candidateMapped(row);
  const card = candidateCard(row);
  return textValue(mapped[key]) || textValue(card[key]);
}

function quoteSummary(row: RuleAssetCandidateRow): string {
  const ref = candidateSourceRef(row);
  return textValue(ref.quote_text) || textValue(ref.text) || "-";
}

function preflightMarker(row: RuleAssetCandidateRow): string {
  const mapped = candidateMapped(row);
  const trace = asRecord(mapped.source_trace);
  const ref = candidateSourceRef(row);
  const status = textValue(trace.preflight_status) || textValue(mapped.preflight_status);
  if (status) return STATUS_LABELS[status] || ({ ok: "通过", matched: "已匹配", failed: "未通过" } as Record<string, string>)[status] || "待核对";
  return textValue(ref.quote_hash) ? "已记录原文" : "暂无记录";
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-md border border-faint bg-background px-3 py-2">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-lg font-semibold text-foreground">{value}</div>
    </div>
  );
}

export default function RuleAssetsPage(): JSX.Element {
  const { user } = useAuth();
  const [collections, setCollections] = useState<RuleCollectionOption[]>([]);
  const [selectedCollectionId, setSelectedCollectionId] = useState<string>("");
  const [detail, setDetail] = useState<RuleCollectionDetail | null>(null);
  const [loadingCollections, setLoadingCollections] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [rowNotes, setRowNotes] = useState<Record<string, string>>({});
  const [rowBusy, setRowBusy] = useState<Record<string, string>>({});
  const [signOpen, setSignOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const [collectionBusy, setCollectionBusy] = useState<"sign" | "publish" | null>(null);

  const loadCollections = useCallback(async () => {
    setLoadingCollections(true);
    try {
      const items = await listRuleCollections();
      setCollections(items);
      setSelectedCollectionId((current) => current || items[0]?.collection_id || "");
    } catch (error) {
      toast.error(errorMessage(error, "加载集合失败"));
    } finally {
      setLoadingCollections(false);
    }
  }, []);

  const loadDetail = useCallback(async (collectionId: string) => {
    if (!collectionId) {
      setDetail(null);
      return;
    }
    setLoadingDetail(true);
    try {
      const next = await getRuleCollectionDetail(collectionId);
      setDetail(next);
    } catch (error) {
      setDetail(null);
      toast.error(errorMessage(error, "加载集合详情失败"));
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    void loadCollections();
  }, [loadCollections]);

  useEffect(() => {
    void loadDetail(selectedCollectionId);
  }, [loadDetail, selectedCollectionId]);

  const counts = useMemo(() => {
    const rows = detail?.candidate_rows ?? [];
    return {
      total: rows.length,
      pending: rows.filter((row) => row.review_status === "pending").length,
      approved: rows.filter((row) => row.review_status === "approved").length,
      rejected: rows.filter((row) => row.review_status === "rejected").length,
      published: rows.filter((row) => row.review_status === "published").length,
    };
  }, [detail]);

  const [candidateStatus, setCandidateStatus] = useState<string>("all");
  const visibleCandidates = (detail?.candidate_rows ?? []).filter(
    (row) => candidateStatus === "all" || row.review_status === candidateStatus,
  );
  const collectionStatus = textValue(detail?.collection.status);
  const canSign = Boolean(user?.is_clinical_reviewer && detail && counts.pending === 0 && collectionStatus !== "signed" && collectionStatus !== "published");
  const canPublish = Boolean(detail && collectionStatus === "signed" && counts.approved > 0);

  async function refreshCurrent(): Promise<void> {
    await Promise.all([loadCollections(), selectedCollectionId ? loadDetail(selectedCollectionId) : Promise.resolve()]);
  }

  async function reviewRow(row: RuleAssetCandidateRow, reviewStatus: "approved" | "rejected"): Promise<void> {
    setRowBusy((prev) => ({ ...prev, [row.candidate_row_id]: reviewStatus }));
    try {
      await reviewRuleAssetCandidateRows(row.collection_id, {
        candidate_row_ids: [row.candidate_row_id],
        review_status: reviewStatus,
        review_note: rowNotes[row.candidate_row_id] ?? row.review_note ?? null,
      });
      toast.success(reviewStatus === "approved" ? "已通过" : "已拒绝");
      await refreshCurrent();
    } catch (error) {
      toast.error(errorMessage(error, "审核失败"));
    } finally {
      setRowBusy((prev) => {
        const next = { ...prev };
        delete next[row.candidate_row_id];
        return next;
      });
    }
  }

  async function confirmSign(): Promise<void> {
    if (!detail) return;
    setCollectionBusy("sign");
    try {
      await signRuleCollection(detail.collection.collection_id);
      toast.success("已签核");
      setSignOpen(false);
      await refreshCurrent();
    } catch (error) {
      toast.error(errorMessage(error, "签核失败"));
    } finally {
      setCollectionBusy(null);
    }
  }

  async function confirmPublish(): Promise<void> {
    if (!detail) return;
    setCollectionBusy("publish");
    try {
      const result = await publishRuleAssetCollection(detail.collection.collection_id);
      toast.success(`已发布 ${result.published_count} 条规则`);
      setPublishOpen(false);
      await refreshCurrent();
    } catch (error) {
      toast.error(errorMessage(error, "发布失败"));
    } finally {
      setCollectionBusy(null);
    }
  }

  return (
    <>
      <Header fixed>
        <Button type="button" variant="outline" size="sm" onClick={refreshCurrent} disabled={loadingCollections || loadingDetail}>
          {loadingCollections || loadingDetail ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
          刷新
        </Button>
      </Header>
      <Main>
        <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <PageHeader title="规则审核" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
            <div className="mt-2 flex flex-wrap gap-2">
              <Badge variant={statusVariant(collectionStatus)}>{statusLabel(collectionStatus)}</Badge>
              {[
                ["all", "候选", counts.total],
                ["pending", "待审", counts.pending],
                ["approved", "已通过", counts.approved],
                ["rejected", "已拒绝", counts.rejected],
                ["published", "已发布候选", counts.published],
              ].map(([value, label, count]) => (
                <Button key={value} type="button" size="sm" variant={candidateStatus === value ? "secondary" : "ghost"}
                  aria-pressed={candidateStatus === value} onClick={() => setCandidateStatus(String(value))}>
                  {label} {count}
                </Button>
              ))}
            </div>
          </div>
          <div className="flex w-full flex-col gap-2 sm:flex-row lg:w-auto">
            <Select
              value={selectedCollectionId}
              onValueChange={(value) => {
                setSelectedCollectionId(value);
                setCandidateStatus("all");
                setRowNotes({});
              }}
              disabled={loadingCollections || collections.length === 0}
            >
              <SelectTrigger className="h-10 w-full sm:w-[360px]">
                <SelectValue placeholder="选择集合" />
              </SelectTrigger>
              <SelectContent>
                {collections.map((collection) => (
                  <SelectItem key={collection.collection_id} value={collection.collection_id}>
                    {collection.collection_name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button type="button" variant="outline" onClick={() => setSignOpen(true)} title={!user?.is_clinical_reviewer ? "签署需要临床审核资格" : undefined} disabled={!canSign || collectionBusy !== null}>
              <ShieldCheck className="size-4" />
              签核
            </Button>
            <Button type="button" variant="accent" onClick={() => setPublishOpen(true)} disabled={!canPublish || collectionBusy !== null}>
              <Rocket className="size-4" />
              发布
            </Button>
          </div>
        </div>

        <PageSectionCard
          title={detail?.collection.collection_name || "候选行"}
          action={detail ? (
            <div className="grid min-w-[260px] grid-cols-2 gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span>版本</span>
              <span className="truncate text-right font-medium text-foreground">{detail.collection.version || "-"}</span>
              <span>签核</span>
              <span className="truncate text-right font-medium text-foreground">{detail.collection.signed_by || "-"}</span>
              <span>更新时间</span>
              <span className="truncate text-right font-medium text-foreground">{formatTime(detail.collection.updated_at)}</span>
            </div>
          ) : null}
          contentClassName="p-0"
        >
          {!selectedCollectionId && !loadingCollections ? (
            <EmptyState icon={<FileCheck2 />} title="暂无资产集合" description="-" />
          ) : loadingDetail ? (
            <div className="flex h-[240px] items-center justify-center text-muted-foreground">
              <Loader2 className="mr-2 size-4 animate-spin" />
              加载中
            </div>
          ) : !detail ? (
            <EmptyState icon={<FileCheck2 />} title="未选择集合" description="-" />
          ) : detail.candidate_rows.length === 0 ? (
            <EmptyState icon={<FileCheck2 />} title="暂无候选规则" description="" />
          ) : visibleCandidates.length === 0 ? (
            <EmptyState icon={<FileCheck2 />} title="没有符合此状态的规则" description="" />
          ) : (
            <div className="overflow-x-auto">
              <Table className="min-w-[1180px]">
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[150px]">规则</TableHead>
                    <TableHead className="w-[110px]">维度</TableHead>
                    <TableHead className="w-[90px]">严重度</TableHead>
                    <TableHead className="w-[90px]">警示</TableHead>
                    <TableHead className="w-[90px]">证据</TableHead>
                    <TableHead>原文摘录</TableHead>
                    <TableHead className="w-[120px]">原文核对</TableHead>
                    <TableHead className="w-[105px]">状态</TableHead>
                    <TableHead className="w-[210px]">备注</TableHead>
                    <TableHead className="w-[180px] text-right">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {visibleCandidates.map((row) => {
                    const busy = rowBusy[row.candidate_row_id];
                    const locked = row.review_status === "published";
                    return (
                      <TableRow key={row.candidate_row_id}>
                        <TableCell>
                          <div className="font-medium text-foreground">{candidateField(row, "rule_code") || shortText(row.candidate_row_id, 8)}</div>
                          <div className="mt-1 truncate text-xs text-muted-foreground">{candidateField(row, "rule_name")}</div>
                        </TableCell>
                        <TableCell>{candidateField(row, "dimension") || "-"}</TableCell>
                        <TableCell>{candidateField(row, "severity") || "-"}</TableCell>
                        <TableCell>{candidateField(row, "alert_level") || "-"}</TableCell>
                        <TableCell>{candidateField(row, "evidence_grade") || "-"}</TableCell>
                        <TableCell>
                          <div className="line-clamp-2 max-w-[320px] text-sm text-foreground">{quoteSummary(row)}</div>
                          <div className="mt-1 text-xs text-muted-foreground">{textValue(candidateSourceRef(row).doc_id) || "-"}</div>
                        </TableCell>
                        <TableCell>
                          <span className="text-xs text-muted-foreground">{preflightMarker(row)}</span>
                        </TableCell>
                        <TableCell>
                          <Badge variant={statusVariant(row.review_status)}>{statusLabel(row.review_status)}</Badge>
                        </TableCell>
                        <TableCell>
                          <Textarea
                            value={rowNotes[row.candidate_row_id] ?? row.review_note ?? ""}
                            onChange={(event) => setRowNotes((prev) => ({ ...prev, [row.candidate_row_id]: event.target.value }))}
                            rows={2}
                            disabled={locked}
                            className="min-h-[60px] resize-none text-xs"
                          />
                        </TableCell>
                        <TableCell>
                          <div className="flex justify-end gap-2">
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              disabled={locked || Boolean(busy)}
                              onClick={() => void reviewRow(row, "approved")}
                              aria-label="通过"
                            >
                              {busy === "approved" ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}
                              通过
                            </Button>
                            <Button
                              type="button"
                              variant="destructive"
                              size="sm"
                              disabled={locked || Boolean(busy)}
                              onClick={() => void reviewRow(row, "rejected")}
                              aria-label="拒绝"
                            >
                              {busy === "rejected" ? <Loader2 className="size-4 animate-spin" /> : <X className="size-4" />}
                              拒绝
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </PageSectionCard>
      </Main>

      <Dialog open={signOpen} onOpenChange={setSignOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>签核集合</DialogTitle>
            <DialogDescription>
              {detail?.collection.collection_name || "-"}
            </DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-3 gap-3">
            <Metric label="待审" value={counts.pending} />
            <Metric label="通过" value={counts.approved} />
            <Metric label="拒绝" value={counts.rejected} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setSignOpen(false)} disabled={collectionBusy !== null}>
              取消
            </Button>
            <Button type="button" onClick={confirmSign} disabled={!canSign || collectionBusy !== null}>
              {collectionBusy === "sign" ? <Loader2 className="size-4 animate-spin" /> : <ShieldCheck className="size-4" />}
              确认签核
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={publishOpen} onOpenChange={setPublishOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>发布资产</DialogTitle>
            <DialogDescription>
              {detail?.collection.collection_name || "-"}
            </DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-3 gap-3">
            <Metric label="通过候选" value={counts.approved} />
            <Metric label="当前规则" value={detail?.collection.published_rule_count ?? 0} />
            <Metric label="状态" value={statusLabel(collectionStatus)} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setPublishOpen(false)} disabled={collectionBusy !== null}>
              取消
            </Button>
            <Button type="button" variant="accent" onClick={confirmPublish} disabled={!canPublish || collectionBusy !== null}>
              {collectionBusy === "publish" ? <Loader2 className="size-4 animate-spin" /> : <Rocket className="size-4" />}
              确认发布
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
