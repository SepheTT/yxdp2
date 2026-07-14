"use client";

import { useEffect, useMemo, useState } from "react";
import { Check, ChevronRight, FileSearch, RefreshCw, RotateCcw, Search, X } from "lucide-react";

import {
  approveAndActivateDocumentDistillationRepairRevision,
  createDocumentDistillationRepairRevision,
  getDocumentDistillationRepairContext,
  publishDistilledVersionToSkillKb,
  rejectDocumentDistillationRepairRevision,
  resolveDocumentDistillationRemediationCase,
  triageDocumentDistillationRemediationCase,
  type DocumentDistillationRemediationCase,
  type DocumentRepairContext,
  type DocumentRepairEvidenceSelection,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";

type Notice = { tone: "success" | "warning" | "danger"; message: string };
type TriageAction = "knowledge_repair" | "retrieval_followup" | "redistill" | "no_action";
type RepairType = "claim_correction" | "citation_replacement" | "omission" | "retraction";
type MobilePane = "repair" | "evidence";

const TRIAGE_OPTIONS: Array<{ value: TriageAction; label: string; detail: string }> = [
  { value: "knowledge_repair", label: "修复知识", detail: "结论、引用或遗漏确实需要局部修复" },
  { value: "retrieval_followup", label: "检索或回答表现问题", detail: "知识本身正确，不在这里修改知识" },
  { value: "redistill", label: "需要重新蒸馏", detail: "局部修复不足以解决结构或覆盖问题" },
  { value: "no_action", label: "反馈无效 / 无需处理", detail: "保留记录并关闭，不修改知识" },
];

const REPAIR_OPTIONS: Array<{ value: RepairType; label: string }> = [
  { value: "claim_correction", label: "修正知识" },
  { value: "citation_replacement", label: "更换原文依据" },
  { value: "omission", label: "补充遗漏知识" },
  { value: "retraction", label: "移除这条知识" },
];

const CATEGORY_OPTIONS = [
  ["recommendation", "一般推荐"],
  ["dose", "剂量"],
  ["administration", "用法"],
  ["conditional_indication", "适用或禁忌条件"],
  ["definition", "定义"],
  ["policy_constraint", "政策限制"],
  ["evidence_summary", "证据摘要"],
  ["other", "其他"],
] as const;

const NONTERMINAL = new Set(["draft", "awaiting_review", "approved", "staged"]);

function caseStatusLabel(item: DocumentDistillationRemediationCase): string {
  if (item.status === "resolved") return "已关闭";
  if (item.status === "dismissed") return "已关闭";
  if (item.triage_action === "redistill") return "待重新蒸馏";
  if (item.triage_action === "knowledge_repair") return "修复处理中";
  if (item.status === "triaged") return "已分诊";
  return "待处理";
}

function repairTypeLabel(value: string): string {
  return REPAIR_OPTIONS.find((option) => option.value === value)?.label || "局部修复";
}

function selectionKey(selection: DocumentRepairEvidenceSelection): string {
  if (selection.kind === "approved_ref") return `approved:${selection.item_id}:${selection.ref_index}`;
  if (selection.kind === "candidate_ref") return `candidate:${selection.candidate_item_id}:${selection.expected_candidate_hash}`;
  return `block:${selection.structural_block_id}`;
}

function hasSelection(selections: DocumentRepairEvidenceSelection[], candidate: DocumentRepairEvidenceSelection): boolean {
  return selections.some((selection) => selectionKey(selection) === selectionKey(candidate));
}

function SourceText({ text, page, locator }: { text: string; page?: number | null; locator?: string | null }) {
  return (
    <div className="border-l-2 border-foreground/20 pl-3">
      <div className="mb-1 text-xs text-muted-foreground">{page ? `第 ${page} 页` : "原文"}{locator ? ` · ${locator}` : ""}</div>
      <p className="whitespace-pre-wrap text-sm leading-6 text-foreground">{text}</p>
    </div>
  );
}

export function DocumentRepairWorkspace({
  runId,
  currentUserId,
  cases,
  initialCaseId,
  onChanged,
  onNotice,
}: {
  runId: string;
  currentUserId: string;
  cases: DocumentDistillationRemediationCase[];
  initialCaseId?: string;
  onChanged: () => Promise<void>;
  onNotice: (notice: Notice) => void;
}) {
  const [selectedCaseId, setSelectedCaseId] = useState(initialCaseId || "");
  const [context, setContext] = useState<DocumentRepairContext | null>(null);
  const [busy, setBusy] = useState(false);
  const [triageAction, setTriageAction] = useState<TriageAction>("knowledge_repair");
  const [triageNote, setTriageNote] = useState("");
  const [repairType, setRepairType] = useState<RepairType>("claim_correction");
  const [targetItemId, setTargetItemId] = useState("");
  const [claimText, setClaimText] = useState("");
  const [knowledgeCategory, setKnowledgeCategory] = useState<(typeof CATEGORY_OPTIONS)[number][0]>("recommendation");
  const [topic, setTopic] = useState("");
  const [repairNote, setRepairNote] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [evidenceSelections, setEvidenceSelections] = useState<DocumentRepairEvidenceSelection[]>([]);
  const [evidenceQuery, setEvidenceQuery] = useState("");
  const [draftMode, setDraftMode] = useState(false);
  const [retractionConfirmed, setRetractionConfirmed] = useState(false);
  const [mobilePane, setMobilePane] = useState<MobilePane>("repair");

  const selectedCase = cases.find((item) => item.case_id === selectedCaseId) || cases[0] || null;

  async function loadContext(caseId: string, query = "") {
    if (!caseId) return;
    try {
      const value = await getDocumentDistillationRepairContext(runId, caseId, query);
      setContext(value);
      const targets = value.target_items;
      setTargetItemId((current) => current && targets.some((item) => item.item_id === current) ? current : targets.length === 1 ? targets[0].item_id : "");
    } catch (error) {
      onNotice({ tone: "danger", message: error instanceof Error ? error.message : String(error) });
    }
  }

  useEffect(() => {
    const next = selectedCase?.case_id || "";
    if (!next) return;
    if (selectedCaseId !== next) setSelectedCaseId(next);
    setDraftMode(false);
    setEvidenceSelections([]);
    void loadContext(next);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedCase?.case_id]);

  useEffect(() => {
    if (initialCaseId && cases.some((item) => item.case_id === initialCaseId)) {
      setSelectedCaseId(initialCaseId);
      setContext(null);
    }
  }, [cases, initialCaseId]);

  const revisions = context?.repair_revisions || [];
  const activeRevision = revisions.find((revision) => NONTERMINAL.has(revision.status)) || revisions[0] || null;
  const hasActivated = revisions.some((revision) => revision.status === "activated");
  const hasUnfinished = revisions.some((revision) => NONTERMINAL.has(revision.status));
  const canComplete = context?.case.status === "deferred_for_repair" && hasActivated && !hasUnfinished;
  const projectionFailed = context?.case.projection_status === "failed";
  const showEditor = context?.case.triage_action === "knowledge_repair" && (draftMode || (!hasUnfinished && !hasActivated));
  const targetItem = context?.target_items.find((item) => item.item_id === targetItemId) || null;

  useEffect(() => {
    if (repairType === "citation_replacement" && targetItem) setClaimText(targetItem.statement_text);
    if (repairType === "retraction") setEvidenceSelections([]);
  }, [repairType, targetItem]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      onNotice({ tone: "danger", message: error instanceof Error ? error.message : String(error) });
    } finally {
      setBusy(false);
    }
  }

  async function submitTriage() {
    if (!selectedCase) return;
    await run(async () => {
      await triageDocumentDistillationRemediationCase(runId, selectedCase.case_id, { triage_action: triageAction, note: triageNote });
      await onChanged();
      await loadContext(selectedCase.case_id);
      onNotice({ tone: "success", message: triageAction === "knowledge_repair" ? "已进入局部修复流程" : "反馈已完成分诊，知识未被修改" });
    });
  }

  async function submitRepair() {
    if (!selectedCase) return;
    if (repairType !== "omission" && !targetItemId) {
      onNotice({ tone: "warning", message: "请先选择要处理的知识结论" });
      return;
    }
    if (repairType === "claim_correction" && !claimText.trim()) {
      onNotice({ tone: "warning", message: "请填写修正后的知识表述" });
      return;
    }
    if (repairType === "omission" && !claimText.trim()) {
      onNotice({ tone: "warning", message: "请填写要补充的知识" });
      return;
    }
    if (repairType !== "retraction" && evidenceSelections.length === 0) {
      onNotice({ tone: "warning", message: "请至少选择一条可核验的原文依据" });
      return;
    }
    if (repairType === "retraction" && !retractionConfirmed) {
      onNotice({ tone: "warning", message: "请确认移除后该知识将不再被使用" });
      return;
    }
    await run(async () => {
      await createDocumentDistillationRepairRevision(runId, selectedCase.case_id, {
        repair_type: repairType,
        target_item_id: repairType === "omission" ? null : targetItemId,
        claim_text: repairType === "citation_replacement" ? undefined : claimText.trim(),
        knowledge_category: repairType === "omission" ? knowledgeCategory : undefined,
        topic: repairType === "omission" ? topic.trim() : undefined,
        evidence_selections: repairType === "retraction" ? [] : evidenceSelections,
        note: repairNote.trim(),
      });
      setDraftMode(false);
      setEvidenceSelections([]);
      await onChanged();
      await loadContext(selectedCase.case_id);
      onNotice({ tone: "success", message: "修复草案已提交，等待另一位管理员复核" });
    });
  }

  async function approveRevision() {
    if (!selectedCase || !activeRevision) return;
    if (!window.confirm("确认原文依据和修复内容均正确，并立即启用这项修复？")) return;
    await run(async () => {
      const result = await approveAndActivateDocumentDistillationRepairRevision(runId, activeRevision.repair_revision_id, reviewNote.trim());
      await onChanged();
      await loadContext(selectedCase.case_id);
      onNotice({
        tone: result.projection_status === "failed" ? "warning" : "success",
        message: result.projection_status === "failed" ? "知识已生效，Skill 暂不可用" : result.projection_status === "not_published" ? "知识已生效；该版本尚未发布到 Skill" : "知识与 Skill 已更新",
      });
    });
  }

  async function rejectRevision() {
    if (!selectedCase || !activeRevision || !reviewNote.trim()) {
      onNotice({ tone: "warning", message: "退回修改前请填写原因" });
      return;
    }
    await run(async () => {
      await rejectDocumentDistillationRepairRevision(runId, activeRevision.repair_revision_id, reviewNote.trim());
      await onChanged();
      await loadContext(selectedCase.case_id);
      setDraftMode(true);
      onNotice({ tone: "warning", message: "草案已退回；修改会创建新的草案记录" });
    });
  }

  async function completeCase() {
    if (!selectedCase) return;
    await run(async () => {
      await resolveDocumentDistillationRemediationCase(runId, selectedCase.case_id);
      await onChanged();
      await loadContext(selectedCase.case_id);
      onNotice({ tone: "success", message: "反馈已完成并关闭" });
    });
  }

  async function retryProjection() {
    if (!context?.case.document_id || !context.case.version_id) return;
    await run(async () => {
      const result = await publishDistilledVersionToSkillKb(context.case.document_id!, context.case.version_id!, true);
      await loadContext(context.case.case_id);
      onNotice({ tone: result.status === "failed" ? "danger" : "success", message: result.status === "failed" ? "Skill 仍不可用，请检查索引状态后重试" : result.retrieval_mode === "hybrid" ? "Skill 已更新（混合检索）" : "Skill 已更新（关键词检索）" });
    });
  }

  function toggleEvidence(candidate: DocumentRepairEvidenceSelection) {
    setEvidenceSelections((current) => hasSelection(current, candidate)
      ? current.filter((selection) => selectionKey(selection) !== selectionKey(candidate))
      : [...current, candidate]);
  }

  if (cases.length === 0) return null;

  const primary = (() => {
    if (!context || !selectedCase || ["resolved", "dismissed"].includes(context.case.status)) return null;
    if (!context.case.triage_action) return { label: "继续处理", action: submitTriage };
    if (projectionFailed && hasActivated) return { label: "重试发布 Skill", action: retryProjection };
    if (showEditor) return { label: "提交修复草案", action: submitRepair };
    if (activeRevision && activeRevision.status === "awaiting_review" && activeRevision.created_by !== currentUserId) return { label: "批准并启用", action: approveRevision };
    if (activeRevision && ["approved", "staged"].includes(activeRevision.status)) return { label: "批准并启用", action: approveRevision };
    if (canComplete) return { label: "完成此反馈", action: completeCase };
    return null;
  })();

  return (
    <section className="border-t bg-background" aria-label="反馈与局部修复工作区">
      <div className="border-b px-5 py-3">
        <h2 className="text-sm font-semibold">反馈与局部修复</h2>
        <p className="mt-1 text-xs text-muted-foreground">先判断问题性质；只有知识错误才进入独立复核和局部启用。</p>
      </div>
      <div className="grid min-h-[560px] xl:grid-cols-[230px_minmax(360px,0.9fr)_minmax(420px,1.1fr)]">
        <aside className="border-b xl:border-b-0 xl:border-r" aria-label="反馈队列">
          <div className="border-b px-3 py-2 text-xs font-medium text-muted-foreground">反馈队列</div>
          <div className="max-h-56 overflow-auto xl:max-h-[680px]">
            {cases.map((item) => (
              <button
                key={item.case_id}
                type="button"
                className={`flex w-full items-center gap-2 border-b px-3 py-3 text-left ${selectedCase?.case_id === item.case_id ? "bg-surface-subtle" : "hover:bg-surface-subtle/60"}`}
                onClick={() => { setSelectedCaseId(item.case_id); setContext(null); }}
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">{item.case_type === "missing_knowledge" ? "内容可能遗漏" : item.case_type === "citation_mismatch" ? "原文依据问题" : item.case_type === "knowledge_claim_incorrect" ? "知识结论问题" : "回答问题"}</span>
                  <span className="mt-1 block text-xs text-muted-foreground">{caseStatusLabel(item)}</span>
                </span>
                <ChevronRight className="size-4 text-muted-foreground" />
              </button>
            ))}
          </div>
        </aside>

        <div className="border-b xl:border-b-0 xl:border-r">
          <div className="flex border-b xl:hidden">
            <button type="button" className={`flex-1 px-3 py-2 text-sm ${mobilePane === "repair" ? "border-b-2 border-foreground font-medium" : "text-muted-foreground"}`} onClick={() => setMobilePane("repair")}>修复内容</button>
            <button type="button" className={`flex-1 px-3 py-2 text-sm ${mobilePane === "evidence" ? "border-b-2 border-foreground font-medium" : "text-muted-foreground"}`} onClick={() => setMobilePane("evidence")}>原文依据</button>
          </div>
          <div className={`${mobilePane === "repair" ? "block" : "hidden"} p-4 xl:block`}>
            {!context ? <div className="flex min-h-64 items-center justify-center text-sm text-muted-foreground"><RefreshCw className="mr-2 size-4 animate-spin" />加载反馈</div> : (
              <div className="space-y-5">
                <div>
                  <div className="text-xs text-muted-foreground">用户问题</div>
                  <p className="mt-1 text-sm leading-6">{context.question_text || "未记录问题文本"}</p>
                  <div className="mt-3 text-xs text-muted-foreground">当时的回答</div>
                  <p className="mt-1 whitespace-pre-wrap text-sm leading-6">{context.answer_text || "未记录回答文本"}</p>
                  <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
                    <span>{context.case.document_title || "当前文档"}</span>
                    {context.case.version_number ? <span>版本 {context.case.version_number}</span> : null}
                    <Badge variant="secondary">{caseStatusLabel(selectedCase!)}</Badge>
                  </div>
                </div>

                {!context.case.triage_action ? (
                  <div className="space-y-3 border-t pt-4">
                    <div className="text-sm font-medium">这条反馈应该怎么处理？</div>
                    <div className="grid gap-2">
                      {TRIAGE_OPTIONS.map((option) => (
                        <button key={option.value} type="button" aria-pressed={triageAction === option.value} onClick={() => setTriageAction(option.value)} className={`border px-3 py-2 text-left ${triageAction === option.value ? "border-foreground bg-surface-subtle" : "hover:bg-surface-subtle/60"}`}>
                          <span className="block text-sm font-medium">{option.label}</span>
                          <span className="block text-xs text-muted-foreground">{option.detail}</span>
                        </button>
                      ))}
                    </div>
                    <Textarea value={triageNote} onChange={(event) => setTriageNote(event.target.value)} placeholder="处理说明（可选）" />
                  </div>
                ) : null}

                {context.case.triage_action && context.case.triage_action !== "knowledge_repair" ? (
                  <div className="border-l-2 border-foreground/20 pl-3 text-sm leading-6">
                    {context.case.triage_action === "redistill" ? "已标记为需要重新蒸馏；本工作区不会自动启动新运行。" : context.case.triage_action === "retrieval_followup" ? "已归为检索或回答表现问题；知识内容不会被修改。" : "反馈已关闭，知识内容未被修改。"}
                  </div>
                ) : null}

                {showEditor ? (
                  <div className="space-y-4 border-t pt-4">
                    <div>
                      <Label>处理方式</Label>
                      <Select value={repairType} onValueChange={(value) => { setRepairType(value as RepairType); setEvidenceSelections([]); }}>
                        <SelectTrigger className="mt-1"><SelectValue /></SelectTrigger>
                        <SelectContent>{REPAIR_OPTIONS.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
                      </Select>
                    </div>
                    {repairType !== "omission" ? (
                      <div>
                        <Label>要处理的知识结论</Label>
                        <Select value={targetItemId} onValueChange={setTargetItemId}>
                          <SelectTrigger className="mt-1"><SelectValue placeholder="选择一条结论" /></SelectTrigger>
                          <SelectContent>{context.target_items.map((item) => <SelectItem key={item.item_id} value={item.item_id}>{item.statement_text}</SelectItem>)}</SelectContent>
                        </Select>
                      </div>
                    ) : null}
                    {repairType === "citation_replacement" ? (
                      <div><Label>知识结论（保持不变）</Label><p className="mt-1 border-l-2 pl-3 text-sm leading-6">{targetItem?.statement_text || "请先选择结论"}</p></div>
                    ) : null}
                    {["claim_correction", "omission"].includes(repairType) ? (
                      <div><Label>{repairType === "omission" ? "要补充的知识" : "修正后的知识"}</Label><Textarea className="mt-1 min-h-24" value={claimText} onChange={(event) => setClaimText(event.target.value)} placeholder="使用清晰、可审核的陈述" /></div>
                    ) : null}
                    {repairType === "omission" ? (
                      <div className="grid gap-3 sm:grid-cols-2">
                        <div><Label>知识类别</Label><Select value={knowledgeCategory} onValueChange={(value) => setKnowledgeCategory(value as typeof knowledgeCategory)}><SelectTrigger className="mt-1"><SelectValue /></SelectTrigger><SelectContent>{CATEGORY_OPTIONS.map(([value, label]) => <SelectItem key={value} value={value}>{label}</SelectItem>)}</SelectContent></Select></div>
                        <div><Label>主题（可选）</Label><Input className="mt-1" value={topic} onChange={(event) => setTopic(event.target.value)} /></div>
                      </div>
                    ) : null}
                    {repairType === "retraction" ? (
                      <label className="flex items-start gap-2 border-l-2 border-danger-border pl-3 text-sm"><Checkbox checked={retractionConfirmed} onCheckedChange={(value) => setRetractionConfirmed(value === true)} /><span>确认启用后这条知识将停止被 Chat 和 Skill 使用；不会自动创建替换内容。</span></label>
                    ) : null}
                    <div><Label>修复说明</Label><Textarea className="mt-1" value={repairNote} onChange={(event) => setRepairNote(event.target.value)} placeholder="说明为什么需要这项修复" /></div>
                    {repairType !== "retraction" ? <div className="text-xs text-muted-foreground">已选择 {evidenceSelections.length} 条原文依据。请在右侧逐条核对。</div> : null}
                  </div>
                ) : null}

                {activeRevision && !showEditor ? (
                  <div className="space-y-4 border-t pt-4">
                    <div className="flex items-center justify-between gap-3"><div><div className="text-xs text-muted-foreground">{repairTypeLabel(activeRevision.repair_type)}</div><div className="text-sm font-medium">{activeRevision.status === "activated" ? "已生效" : activeRevision.status === "rejected" ? "已退回" : "草案待复核"}</div></div>{activeRevision.created_by === currentUserId && activeRevision.status === "awaiting_review" ? <Badge variant="secondary">等待另一位管理员复核</Badge> : null}</div>
                    {activeRevision.statement_text ? <div><div className="text-xs text-muted-foreground">修复后</div><p className="mt-1 border-l-2 pl-3 text-sm leading-6">{activeRevision.statement_text}</p></div> : null}
                    {activeRevision.repair_note ? <div><div className="text-xs text-muted-foreground">修复说明</div><p className="mt-1 text-sm leading-6">{activeRevision.repair_note}</p></div> : null}
                    {activeRevision.status === "awaiting_review" && activeRevision.created_by !== currentUserId ? <div><Label>复核意见</Label><Textarea className="mt-1" value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} placeholder="退回修改时必须填写原因" /></div> : null}
                    {activeRevision.status === "awaiting_review" && activeRevision.created_by !== currentUserId ? <Button variant="outline" size="sm" onClick={() => void rejectRevision()} disabled={busy}><X className="mr-2 size-4" />退回修改</Button> : null}
                    {activeRevision.status === "awaiting_review" && activeRevision.created_by === currentUserId ? <p className="text-sm text-muted-foreground">创建人不能批准自己的草案。</p> : null}
                  </div>
                ) : null}

                {hasActivated && context.case.status === "deferred_for_repair" && !showEditor && !hasUnfinished ? <Button variant="outline" size="sm" onClick={() => { setDraftMode(true); setClaimText(""); setEvidenceSelections([]); }} disabled={busy}><RotateCcw className="mr-2 size-4" />再处理一个问题</Button> : null}
                {projectionFailed && hasActivated ? <p className="border-l-2 border-danger-border pl-3 text-sm text-danger-fg">知识修复已生效，Skill 暂不可用。修复索引后可重试发布。</p> : null}
                {primary ? <Button data-testid="repair-primary-action" className="w-full sm:w-auto" onClick={() => void primary.action()} disabled={busy}>{busy ? <RefreshCw className="mr-2 size-4 animate-spin" /> : <Check className="mr-2 size-4" />}{primary.label}</Button> : null}
                {projectionFailed && canComplete ? <Button variant="ghost" size="sm" onClick={() => void completeCase()} disabled={busy}>完成此反馈</Button> : null}
              </div>
            )}
          </div>
        </div>

        <div className={`${mobilePane === "evidence" ? "block" : "hidden"} xl:block`}>
          <div className="flex items-center gap-2 border-b px-4 py-2">
            <FileSearch className="size-4 text-muted-foreground" />
            <span className="text-sm font-medium">原文依据</span>
          </div>
          <div className="max-h-[680px] space-y-5 overflow-auto p-4">
            {!context ? <p className="text-sm text-muted-foreground">选择反馈后查看原文</p> : null}
            {activeRevision && !showEditor ? activeRevision.evidence_sources.map((source, index) => <SourceText key={`${source.page_no || 0}-${index}`} text={source.source_text} page={source.page_no} locator={source.locator} />) : null}
            {showEditor && repairType !== "retraction" ? (
              <>
                <div>
                  <div className="mb-2 text-xs font-medium text-muted-foreground">已审核引用</div>
                  <div className="space-y-4">
                    {context?.target_items.flatMap((item) => item.source_refs.map((ref) => {
                      const candidate: DocumentRepairEvidenceSelection = { kind: "approved_ref", item_id: item.item_id, ref_index: ref.ref_index };
                      return <label key={selectionKey(candidate)} className="flex items-start gap-3"><Checkbox checked={hasSelection(evidenceSelections, candidate)} onCheckedChange={() => toggleEvidence(candidate)} /><div className="min-w-0 flex-1"><SourceText text={ref.source_text} page={ref.page_no} locator={ref.locator} /></div></label>;
                    }))}
                  </div>
                </div>
                <div className="border-t pt-4">
                  <Label>搜索当前文档</Label>
                  <div className="mt-1 flex gap-2"><Input value={evidenceQuery} onChange={(event) => setEvidenceQuery(event.target.value)} placeholder="输入药物、风险或处理关键词" /><Button type="button" variant="outline" size="icon" title="搜索原文" onClick={() => selectedCase && void loadContext(selectedCase.case_id, evidenceQuery)} disabled={!evidenceQuery.trim() || busy}><Search className="size-4" /></Button></div>
                  <div className="mt-4 space-y-4">
                    {context?.structural_candidates.map((source) => {
                      const candidate: DocumentRepairEvidenceSelection = { kind: "structural_block", structural_block_id: source.structural_block_id };
                      return <label key={selectionKey(candidate)} className="flex items-start gap-3"><Checkbox checked={hasSelection(evidenceSelections, candidate)} onCheckedChange={() => toggleEvidence(candidate)} /><div className="min-w-0 flex-1"><SourceText text={source.source_text} page={source.page_no} locator={source.locator} /></div></label>;
                    })}
                    {evidenceQuery && context?.structural_candidates.length === 0 ? <p className="text-sm text-muted-foreground">没有找到可安全用于局部修复的同质原文段落。</p> : null}
                  </div>
                </div>
              </>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  );
}
