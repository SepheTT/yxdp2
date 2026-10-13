"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { FileSearch, Loader2, MessageSquareText, RefreshCw } from "lucide-react";

import {
  createDocumentDistillationRepairRevision,
  createCurrentDocumentChatSession,
  createDocumentRetestSession,
  listDocumentRelatedCandidates,
  redistillDocumentRemediationCase,
  triageDocumentDistillationRemediationCase,
  type DocumentDistillationRemediationCase,
  type DocumentRelatedCandidate,
} from "@/lib/api";
import { caseStatusLabel, DocumentRepairWorkspace } from "@/components/document-distillation/DocumentRepairWorkspace";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type Notice = { tone: "success" | "warning" | "danger"; message: string };

function categoryFor(itemType: string): "recommendation" | "dose" | "administration" | "conditional_indication" | "definition" | "policy_constraint" | "evidence_summary" | "other" {
  if (["recommendation", "dose", "administration", "conditional_indication", "definition", "policy_constraint", "evidence_summary"].includes(itemType)) {
    return itemType as ReturnType<typeof categoryFor>;
  }
  return "other";
}

function caseLabel(item: DocumentDistillationRemediationCase): string {
  if (item.case_type === "missing_knowledge") return "内容可能遗漏";
  if (item.case_type === "citation_mismatch") return "原文依据问题";
  if (item.case_type === "knowledge_claim_incorrect") return "知识结论问题";
  return "回答或检索问题";
}

export function DocumentFeedbackWorkspace({
  documentId,
  currentUserId,
  hasCurrentVersion,
  cases,
  initialCaseId,
  onChanged,
}: {
  documentId: string;
  currentUserId: string;
  hasCurrentVersion: boolean;
  cases: DocumentDistillationRemediationCase[];
  initialCaseId?: string;
  onChanged: () => Promise<void>;
}) {
  const router = useRouter();
  const [selectedCaseId, setSelectedCaseId] = useState(initialCaseId || cases[0]?.case_id || "");
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<DocumentRelatedCandidate[]>([]);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const selectedCase = cases.find((item) => item.case_id === selectedCaseId) || cases[0] || null;

  useEffect(() => {
    if (initialCaseId && cases.some((item) => item.case_id === initialCaseId)) setSelectedCaseId(initialCaseId);
    else if (!selectedCaseId && cases[0]) setSelectedCaseId(cases[0].case_id);
  }, [cases, initialCaseId, selectedCaseId]);

  async function loadCandidates(search = query) {
    if (!selectedCase) return;
    setLoadingCandidates(true);
    try {
      const result = await listDocumentRelatedCandidates(documentId, selectedCase.case_id, search);
      setCandidates(result.items);
    } catch (cause) {
      setNotice({ tone: "danger", message: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setLoadingCandidates(false);
    }
  }

  useEffect(() => {
    setCandidates([]);
    if (selectedCase) void loadCandidates("");
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedCase?.case_id]);

  async function ensureTriage(action: "knowledge_repair" | "retrieval_followup" | "redistill") {
    if (!selectedCase) return;
    if (selectedCase.triage_action === action) return;
    if (selectedCase.triage_action && selectedCase.triage_action !== action) {
      const confirmed = window.confirm("该反馈已经进入其他处理路径。改道会冻结尚未生效的旧修复草案，是否继续？");
      if (!confirmed) throw new Error("已取消变更处理路径。");
    }
    await triageDocumentDistillationRemediationCase(selectedCase.run_id, selectedCase.case_id, { triage_action: action, note: "document-first workbench triage" });
  }

  async function useCandidate(candidate: DocumentRelatedCandidate) {
    if (!selectedCase || !candidate.can_create_omission) return;
    if (!window.confirm("用这条未采用候选创建补充草案？草案不会直接生效，仍需另一位管理员复核。")) return;
    setBusy(candidate.candidate_item_id);
    try {
      await ensureTriage("knowledge_repair");
      await createDocumentDistillationRepairRevision(selectedCase.run_id, selectedCase.case_id, {
        repair_type: "omission",
        claim_text: candidate.statement_text,
        knowledge_category: categoryFor(candidate.item_type),
        evidence_selections: [{
          kind: "candidate_ref",
          candidate_item_id: candidate.candidate_item_id,
          expected_candidate_hash: candidate.candidate_hash,
        }],
        note: "candidate-assisted omission draft",
      });
      setNotice({ tone: "success", message: "补充草案已创建，等待另一位管理员复核。" });
      await onChanged();
    } catch (cause) {
      setNotice({ tone: "danger", message: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusy("");
    }
  }

  async function markRetrievalFollowup() {
    if (!selectedCase) return;
    setBusy("retrieval");
    try {
      await ensureTriage("retrieval_followup");
      setNotice({ tone: "success", message: "已记录为检索或回答表现问题，知识内容未被修改。" });
      await onChanged();
    } catch (cause) {
      setNotice({ tone: "danger", message: cause instanceof Error ? cause.message : String(cause) });
    } finally { setBusy(""); }
  }

  async function redistill(mode: "related" | "full") {
    if (!selectedCase) return;
    if (!window.confirm(mode === "related" ? "创建一个只处理相关章节的新蒸馏任务？它不会自动启动或发布。" : "创建一个全文重蒸馏任务？它不会自动启动或发布。")) return;
    setBusy(`redistill-${mode}`);
    try {
      await ensureTriage("redistill");
      await redistillDocumentRemediationCase(documentId, selectedCase.case_id, { mode });
      setNotice({ tone: "success", message: mode === "related" ? "相关章节任务已创建，请先确认范围。" : "全文重蒸馏任务已创建，请先确认范围。" });
      await onChanged();
    } catch (cause) {
      setNotice({ tone: "danger", message: cause instanceof Error ? cause.message : String(cause) });
    } finally { setBusy(""); }
  }

  async function retest() {
    if (!selectedCase) return;
    setBusy("retest");
    try {
      const session = await createDocumentRetestSession(documentId, selectedCase.case_id);
      sessionStorage.setItem(`document-retest-draft:${session.session_id}`, session.question_text || "");
      router.push(`/chat/${session.session_id}`);
    } catch (cause) {
      setNotice({ tone: "danger", message: cause instanceof Error ? cause.message : String(cause) });
      setBusy("");
    }
  }

  async function openCurrentChat() {
    setBusy("open-chat"); setNotice(null);
    try {
      const next = await createCurrentDocumentChatSession(documentId);
      router.push(`/chat/${next.session_id}`);
    } catch {
      setNotice({ tone: "danger", message: "创建文档问答失败，原文状态或权限可能已变化。请刷新文档后重试。" });
    } finally { setBusy(""); }
  }

  if (cases.length === 0) return <div className="flex flex-col items-center gap-3 px-5 py-14 text-center text-sm text-muted-foreground"><p>尚未收到问答反馈。</p>{hasCurrentVersion ? <Button variant="outline" disabled={busy === "open-chat"} onClick={() => void openCurrentChat()}><MessageSquareText className="size-4" />测试问答</Button> : null}{notice ? <p role="alert" className="text-danger-fg">{notice.message}</p> : null}</div>;

  return <div>
    <div className="grid gap-3 border-b px-5 py-4 lg:grid-cols-[minmax(220px,0.7fr)_minmax(260px,1fr)_auto] lg:items-end">
      <div><div className="mb-1 text-xs text-muted-foreground">当前反馈</div><Select value={selectedCase?.case_id || ""} onValueChange={setSelectedCaseId}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>{cases.map((item) => <SelectItem key={item.case_id} value={item.case_id}>{caseLabel(item)} · {caseStatusLabel(item)}</SelectItem>)}</SelectContent></Select></div>
      <div><div className="mb-1 text-xs text-muted-foreground">在本次蒸馏候选中查找</div><div className="flex gap-2"><Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="药物、风险、监测或处置" onKeyDown={(event) => { if (event.key === "Enter") void loadCandidates(); }} /><Button variant="outline" size="icon" title="查找相关候选" onClick={() => void loadCandidates()}><FileSearch className="size-4" /></Button></div></div>
      <Button variant="outline" onClick={() => void retest()} disabled={busy === "retest"}>{busy === "retest" ? <Loader2 className="size-4 animate-spin" /> : <MessageSquareText className="size-4" />}用原问题重测</Button>
    </div>

    {notice ? <div className={`border-b px-5 py-3 text-sm ${notice.tone === "danger" ? "text-danger-fg" : notice.tone === "warning" ? "text-warning-fg" : "text-success-fg"}`}>{notice.message}</div> : null}

    <section className="border-b px-5 py-4">
      <div className="mb-3 flex flex-wrap items-center gap-2"><h3 className="text-sm font-semibold">相关候选</h3><span className="text-xs text-muted-foreground">先检查是否已经蒸馏过，避免无意义重跑。</span></div>
      {loadingCandidates ? <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground"><RefreshCw className="size-4 animate-spin" />查找候选</div> : <div className="divide-y border">
        {candidates.map((candidate) => <div key={candidate.candidate_item_id} className="grid gap-3 px-3 py-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
          <div className="min-w-0"><p className="text-sm font-medium leading-6">{candidate.statement_text}</p><div className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground"><Badge variant="outline">{candidate.review_bucket === "approved" ? "已发布" : candidate.review_bucket === "accept" ? "已通过但未发布" : candidate.review_bucket === "revise" ? "稍后处理" : candidate.review_bucket === "reject" ? "不采用" : "未审核"}</Badge><span>第 {candidate.page_numbers.join(", ") || "-"} 页</span><span>{candidate.evidence_count} 条依据</span></div></div>
          {candidate.can_create_omission ? <Button size="sm" variant="outline" disabled={busy === candidate.candidate_item_id} onClick={() => void useCandidate(candidate)}>用此候选补充</Button> : candidate.review_bucket === "approved" ? <Button size="sm" variant="ghost" disabled={busy === "retrieval"} onClick={() => void markRetrievalFollowup()}>标记为检索问题</Button> : null}
        </div>)}
        {candidates.length === 0 ? <div className="px-3 py-8 text-center text-sm text-muted-foreground">没有找到相关候选。可在下方局部修复，或创建相关章节重蒸馏任务。</div> : null}
      </div>}
      <div className="mt-3 flex flex-wrap gap-2"><Button variant="outline" size="sm" disabled={Boolean(busy)} onClick={() => void redistill("related")}>重蒸馏相关章节</Button><Button variant="ghost" size="sm" disabled={Boolean(busy)} onClick={() => void redistill("full")}>全文重蒸馏</Button></div>
    </section>

    {selectedCase ? <DocumentRepairWorkspace key={selectedCase.case_id} runId={selectedCase.run_id} currentUserId={currentUserId} cases={[selectedCase]} initialCaseId={selectedCase.case_id} onChanged={onChanged} onNotice={setNotice} /> : null}
  </div>;
}
