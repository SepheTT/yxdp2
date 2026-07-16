"use client";

import React from "react";
import { useEffect, useMemo, useState } from "react";
import { Check, ChevronDown, ChevronRight, Loader2, Search, Table2 } from "lucide-react";

import {
  getDocumentDistillationEvidenceDetail,
  getDocumentDistillationCoverage,
  getDocumentDistillationReviewProgress,
  getDocumentDistillationStatus,
  listDocumentDistillationReviewItems,
  publishReviewedDocumentVersion,
  saveDocumentDistillationContentDecisions,
  type DocumentDistillationEvidenceDetail,
  type DocumentDistillationReviewItem,
  type DocumentDistillationReviewProgress,
  type DocumentSourceCoverage,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type Action = "accept" | "revise" | "reject";

const ACTION_LABELS: Record<string, string> = {
  accept: "接受",
  revise: "需修改",
  reject: "不采用",
  merge: "合并处理",
};

export function DocumentContentReview({
  documentId,
  runId,
  currentVersionId,
  initialItemId,
  onOpenTable,
  onChanged,
}: {
  documentId: string;
  runId: string;
  currentVersionId?: string | null;
  initialItemId?: string;
  onOpenTable?: (tableId: string, itemId: string) => void;
  onChanged: () => Promise<void>;
}) {
  const [items, setItems] = useState<DocumentDistillationReviewItem[]>([]);
  const [progress, setProgress] = useState<DocumentDistillationReviewProgress | null>(null);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [typeFilter, setTypeFilter] = useState("all");
  const [expanded, setExpanded] = useState(initialItemId || "");
  const [details, setDetails] = useState<Record<string, DocumentDistillationEvidenceDetail>>({});
  const [busyItem, setBusyItem] = useState("");
  const [publishing, setPublishing] = useState(false);
  const [canPublish, setCanPublish] = useState(false);
  const [blockReason, setBlockReason] = useState("");
  const [sourceCoverage, setSourceCoverage] = useState<DocumentSourceCoverage | null>(null);
  const [notice, setNotice] = useState("");

  async function load() {
    const [review, nextProgress, status] = await Promise.all([
      listDocumentDistillationReviewItems(runId),
      getDocumentDistillationReviewProgress(runId),
      getDocumentDistillationStatus(runId),
    ]);
    let coverageResult = null;
    let coverageError = "";
    try {
      coverageResult = await getDocumentDistillationCoverage(runId);
    } catch (cause) {
      coverageError = cause instanceof Error ? cause.message : String(cause);
    }
    setItems(review.items);
    setProgress(nextProgress);
    const nextSourceCoverage = coverageResult?.source_coverage || null;
    setSourceCoverage(nextSourceCoverage);
    const coverageUnits = nextSourceCoverage?.units || [];
    const tableUnits = new Map(
      coverageUnits
        .filter((unit) => unit.unit_type === "table" && unit.source_ref.table_id)
        .map((unit) => [String(unit.source_ref.table_id), unit]),
    );
    const unconfirmedReferencedTables = new Set(
      coverageUnits
        .filter((unit) => unit.coverage_status === "extracted" && unit.source_ref.table_id)
        .map((unit) => String(unit.source_ref.table_id))
        .filter((tableId) => tableUnits.get(tableId)?.spot_check_decision !== "confirmed"),
    );
    const ready = nextProgress.complete
      && nextProgress.accepted_count > 0
      && status.coverage?.review_ready === true
      && nextSourceCoverage?.blocking_unit_count === 0
      && unconfirmedReferencedTables.size === 0
      && status.go_qualified === true;
    setCanPublish(ready);
    setBlockReason(!nextProgress.complete
      ? `还有 ${nextProgress.pending_count} 条候选未决定`
      : nextProgress.accepted_count === 0
        ? "至少接受一条知识后才能发布"
        : status.coverage?.review_ready !== true
          ? "文档覆盖仍有阻断"
          : !nextSourceCoverage
            ? coverageError || "源内容覆盖尚未生成，请先返回概览完成预处理"
            : nextSourceCoverage.blocking_unit_count > 0
              ? `源内容覆盖仍有 ${nextSourceCoverage.blocking_unit_count} 项阻断，请返回概览处理`
              : unconfirmedReferencedTables.size > 0
                ? `还有 ${unconfirmedReferencedTables.size} 张被引用表格未确认结构，请进入源覆盖审核`
                : status.go_qualified !== true
                  ? "蒸馏包尚未通过校验"
                  : "");
  }

  useEffect(() => {
    void load().catch((cause) => setNotice(cause instanceof Error ? cause.message : String(cause)));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  useEffect(() => {
    if (initialItemId) setExpanded(initialItemId);
  }, [initialItemId]);

  const decisionById = useMemo(() => new Map((progress?.decisions || []).map((value) => [String(value.item_id), String(value.action)])), [progress]);
  const types = useMemo(() => [...new Set(items.map((item) => item.item_type))].sort(), [items]);
  const filtered = useMemo(() => items.filter((item) => {
    const action = decisionById.get(item.item_id) || "pending";
    const text = `${item.statement_text} ${item.group_label || ""} ${item.page_numbers.join(" ")}`.toLowerCase();
    return (!query.trim() || text.includes(query.trim().toLowerCase()))
      && (statusFilter === "all" || action === statusFilter)
      && (typeFilter === "all" || item.item_type === typeFilter);
  }), [decisionById, items, query, statusFilter, typeFilter]);

  async function toggleDetail(itemId: string) {
    const next = expanded === itemId ? "" : itemId;
    setExpanded(next);
    if (next && !details[next]) {
      try {
        const detail = await getDocumentDistillationEvidenceDetail(runId, next);
        setDetails((current) => ({ ...current, [next]: detail }));
      } catch (cause) {
        setNotice(cause instanceof Error ? cause.message : String(cause));
      }
    }
  }

  async function decide(item: DocumentDistillationReviewItem, action: Action) {
    const pdfSpotCheckPassed = action === "accept"
      ? window.confirm("确认已核对原文、页码和知识陈述，证据能够直接支持这条知识？")
      : false;
    if (action === "accept" && !pdfSpotCheckPassed) return;
    setBusyItem(item.item_id);
    setNotice("");
    try {
      await saveDocumentDistillationContentDecisions(runId, [{
        item_id: item.item_id,
        action,
        pdf_spot_check_passed: pdfSpotCheckPassed,
        review_note: "document-first workbench decision",
      }]);
      await load();
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusyItem("");
    }
  }

  async function publish() {
    setPublishing(true);
    setNotice("");
    try {
      const preview = await publishReviewedDocumentVersion(documentId, runId, {
        apply: false,
        expected_current_version_id: currentVersionId,
      });
      const itemCount = Number(preview.imported_item_count || preview.item_count || progress?.accepted_count || 0);
      const regression = preview.coverage_regression as { regression?: boolean; reasons?: string[] } | undefined;
      const regressionWarning = regression?.regression
        ? `\n\n检测到覆盖缩窄：${(regression.reasons || []).join("、")}。继续将显式覆盖回归门。`
        : "";
      if (!window.confirm(`将 ${itemCount} 条已接受知识发布为新的当前版本？未采用和需修改的候选不会导入。${regressionWarning}`)) return;
      const result = await publishReviewedDocumentVersion(documentId, runId, {
        apply: true,
        expected_current_version_id: currentVersionId,
        expected_scope_hash: typeof preview.scope_hash === "string" ? preview.scope_hash : undefined,
        expected_decisions_hash: typeof preview.decisions_hash === "string" ? preview.decisions_hash : undefined,
        expected_parse_run_id: typeof preview.parse_run_id === "string" ? preview.parse_run_id : sourceCoverage?.parse_run_id,
        expected_coverage_state_hash: typeof preview.coverage_state_hash === "string" ? preview.coverage_state_hash : sourceCoverage?.coverage_state_hash,
        expected_table_asset_hash: typeof preview.table_asset_hash === "string" ? preview.table_asset_hash : sourceCoverage?.table_asset_hash || undefined,
        allow_coverage_regression: regression?.regression === true,
      });
      setNotice(result.already_applied ? "该审核结果已经发布，无需重复操作。" : "已发布为当前版本并完成知识库投影，可进入 Chat 验收。");
      await load();
      await onChanged();
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setPublishing(false);
    }
  }

  return (
    <div className="min-h-[560px]">
      <div className="sticky top-0 z-10 grid gap-3 border-b bg-background/95 px-5 py-3 backdrop-blur md:grid-cols-[minmax(220px,1fr)_170px_170px]">
        <div className="relative"><Search className="absolute left-3 top-2.5 size-4 text-muted-foreground" /><Input className="pl-9" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索知识陈述、章节或页码" /></div>
        <Select value={statusFilter} onValueChange={setStatusFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">全部审核状态</SelectItem><SelectItem value="pending">未审核</SelectItem><SelectItem value="accept">已接受</SelectItem><SelectItem value="revise">需修改</SelectItem><SelectItem value="reject">不采用</SelectItem></SelectContent></Select>
        <Select value={typeFilter} onValueChange={setTypeFilter}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">全部知识类型</SelectItem>{types.map((value) => <SelectItem key={value} value={value}>{value}</SelectItem>)}</SelectContent></Select>
      </div>

      <div className="divide-y">
        {filtered.map((item) => {
          const action = decisionById.get(item.item_id) || "pending";
          const detail = details[item.item_id];
          const detailTableId = String(
            detail?.source_refs.find((ref) => String(ref.table_id || ""))?.table_id || "",
          );
          return <section key={item.item_id} id={`review-item-${item.item_id}`} className={expanded === item.item_id ? "bg-surface-subtle/40" : ""}>
            <div className="grid gap-3 px-5 py-4 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-start">
              <button type="button" className="min-w-0 text-left" onClick={() => void toggleDetail(item.item_id)} aria-expanded={expanded === item.item_id}>
                <div className="flex items-start gap-2">
                  {expanded === item.item_id ? <ChevronDown className="mt-1 size-4 shrink-0 text-muted-foreground" /> : <ChevronRight className="mt-1 size-4 shrink-0 text-muted-foreground" />}
                  <div className="min-w-0">
                    <p className="text-sm font-medium leading-6">{item.statement_text || "该候选缺少可审核陈述"}</p>
                    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground"><span>{item.group_label || item.item_type}</span><span>第 {item.page_numbers.join(", ") || "-"} 页</span><span>{item.evidence_count} 条依据</span>{item.has_table_source ? <Badge variant="outline"><Table2 className="mr-1 size-3" />表格依据</Badge> : null}<Badge variant={action === "accept" ? "success" : action === "pending" ? "secondary" : "outline"}>{ACTION_LABELS[action] || "未审核"}</Badge></div>
                  </div>
                </div>
              </button>
              <div className="flex flex-wrap gap-2 lg:justify-end">
                <Button size="sm" variant={action === "accept" ? "default" : "outline"} disabled={busyItem === item.item_id} onClick={() => void decide(item, "accept")}><Check className="size-4" />接受</Button>
                <Button size="sm" variant={action === "revise" ? "secondary" : "ghost"} disabled={busyItem === item.item_id} onClick={() => void decide(item, "revise")}>需修改</Button>
                <Button size="sm" variant={action === "reject" ? "secondary" : "ghost"} disabled={busyItem === item.item_id} onClick={() => void decide(item, "reject")}>不采用</Button>
              </div>
            </div>
            {expanded === item.item_id ? <div className="border-t bg-background px-8 py-4">
              {!detail ? <div className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />加载完整证据</div> : <div className="space-y-5">
                <div className="flex flex-wrap items-start justify-between gap-3"><div><div className="text-xs font-medium text-muted-foreground">候选知识</div><p className="mt-1 text-sm leading-6">{detail.claim_text}</p></div>{detailTableId && onOpenTable ? <Button size="sm" variant="outline" onClick={() => onOpenTable(detailTableId, item.item_id)}><Table2 className="size-4" />查看结构化表格</Button> : null}</div>
                {detail.source_refs.map((ref, index) => <div key={index} className="border-l-2 border-foreground/20 pl-4"><div className="mb-1 text-xs text-muted-foreground">原文证据 {index + 1} · 第 {String(ref.page_no || "-")} 页</div><p className="max-h-72 overflow-auto whitespace-pre-wrap text-sm leading-6">{String(ref.quote_text || "")}</p></div>)}
              </div>}
            </div> : null}
          </section>;
        })}
        {filtered.length === 0 ? <div className="px-5 py-14 text-center text-sm text-muted-foreground">没有符合当前筛选条件的候选知识。</div> : null}
      </div>

      <div className="sticky bottom-0 z-10 flex flex-wrap items-center gap-3 border-t bg-background/95 px-5 py-3 backdrop-blur">
        <div className="text-sm"><span className="font-medium">已决定 {progress?.decided_count || 0}/{progress?.candidate_count || items.length}</span><span className="ml-3 text-muted-foreground">接受 {progress?.accepted_count || 0} · 需修改 {progress?.revise_count || 0} · 不采用 {progress?.rejected_count || 0}</span></div>
        <div className="min-w-0 flex-1 text-right text-xs text-muted-foreground">{canPublish ? "仅已接受知识进入新版本" : blockReason}</div>
        <Button data-testid="review-primary-action" disabled={!canPublish || publishing} onClick={() => void publish()}>{publishing ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}发布 {progress?.accepted_count || 0} 条已接受知识</Button>
      </div>
      {notice ? <p className="border-t px-5 py-3 text-sm text-muted-foreground">{notice}</p> : null}
    </div>
  );
}
