"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Archive, BookOpenCheck, CheckCircle2, History, Loader2, MessageSquareText, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { createCurrentDocumentChatSession, DistilledDocument, DistilledDocumentVersion, listDistilledDocuments, listDistilledDocumentVersions, publishDistilledVersionToSkillKb, transitionDistilledDocumentVersion } from "@/lib/api";

const labels: Record<string, string> = { staged: "待进入审核", in_review: "审核中", current: "当前版本", superseded: "历史版本", archived: "已归档", blocked: "已阻塞" };
const projectionLabels: Record<string, string> = { not_published: "未发布到技能", publishing: "发布中", failed: "发布失败", superseded: "已失效" };

function projectionLabel(version: DistilledDocumentVersion): string {
  if (version.projection_status === "searchable") {
    return version.retrieval_mode === "hybrid" ? "混合检索" : "关键词检索";
  }
  return projectionLabels[version.projection_status || "not_published"];
}

export function DocumentVersionPanel({ documentId: fixedDocumentId }: { documentId?: string } = {}) {
  const router = useRouter();
  const [documents, setDocuments] = useState<DistilledDocument[]>([]);
  const [documentId, setDocumentId] = useState(fixedDocumentId || "");
  const [versions, setVersions] = useState<DistilledDocumentVersion[]>([]);
  const [busy, setBusy] = useState(false);
  const [publishingVersionId, setPublishingVersionId] = useState("");
  const [notice, setNotice] = useState("");
  const selected = useMemo(() => documents.find((item) => item.document_id === documentId), [documents, documentId]);

  async function refresh(target = documentId) {
    const docs = await listDistilledDocuments();
    setDocuments(docs.documents);
    const next = fixedDocumentId || target || docs.documents[0]?.document_id || "";
    setDocumentId(next);
    setVersions(next ? (await listDistilledDocumentVersions(next)).versions : []);
  }
  useEffect(() => { void refresh(fixedDocumentId || ""); }, [fixedDocumentId]); // eslint-disable-line react-hooks/exhaustive-deps

  const primary = versions.find((v) => v.lifecycle_status === "staged") || versions.find((v) => v.lifecycle_status === "in_review");
  async function runPrimary() {
    if (!primary || !documentId) return;
    const action = primary.lifecycle_status === "staged" ? "mark-in-review" : "activate";
    if (action === "activate" && !window.confirm(`确认将版本 ${primary.version_number} 设为当前版本？`)) return;
    setBusy(true); setNotice("");
    try { await transitionDistilledDocumentVersion(documentId, primary.version_id, action, { apply: true, reason: "admin workbench lifecycle action", expected_current_version_id: selected?.current_version_id }); await refresh(documentId); }
    catch (error) { setNotice(error instanceof Error ? error.message : "操作失败"); }
    finally { setBusy(false); }
  }

  async function publishToSkillKb(version: DistilledDocumentVersion) {
    if (!documentId || version.lifecycle_status !== "current") return;
    setPublishingVersionId(version.version_id); setNotice("");
    try {
      const preview = await publishDistilledVersionToSkillKb(documentId, version.version_id, false);
      if (!window.confirm(`将 ${preview.item_count} 条已审核知识发布为 ${preview.chunk_count} 个技能引用片段？`)) return;
      const result = await publishDistilledVersionToSkillKb(documentId, version.version_id, true);
      setNotice(result.status === "searchable"
        ? result.retrieval_mode === "hybrid"
          ? "已发布到技能知识库，混合检索可用。"
          : "已发布到技能知识库，当前使用关键词检索。"
        : `发布失败：${result.error_code || "projection_failed"}`);
      await refresh(documentId);
    } catch (error) { setNotice(error instanceof Error ? error.message : "发布失败"); }
    finally { setPublishingVersionId(""); }
  }

  return <section className="border-b bg-surface px-5 py-4" data-testid="document-version-panel">
    <div className="flex flex-wrap items-end gap-3">
      {!fixedDocumentId ? <label className="min-w-64 text-xs text-muted-foreground">知识文档
        <select className="mt-1 h-9 w-full rounded-md border bg-background px-3 text-sm text-foreground" value={documentId} onChange={(e) => { setDocumentId(e.target.value); void refresh(e.target.value); }}>
          <option value="">尚无已登记文档</option>{documents.map((doc) => <option key={doc.document_id} value={doc.document_id}>{doc.title}</option>)}
        </select>
      </label> : <div><div className="text-xs text-muted-foreground">版本生命周期</div><div className="mt-1 text-sm font-medium">{selected?.title || "当前文档"}</div></div>}
      <div className="flex-1" />
      {primary ? <Button data-testid="version-primary-action" onClick={() => void runPrimary()} disabled={busy}>{primary.lifecycle_status === "staged" ? <CheckCircle2 className="mr-2 size-4" /> : <History className="mr-2 size-4" />}{primary.lifecycle_status === "staged" ? "进入审核" : "启用此版本"}</Button> : null}
    </div>
    {documentId ? <div className="mt-3 overflow-x-auto"><table className="w-full text-left text-sm"><thead className="text-xs text-muted-foreground"><tr><th className="py-2">版本</th><th>状态</th><th>技能知识库</th><th>创建时间</th><th className="text-right">操作</th></tr></thead><tbody>{versions.map((version) => <tr key={version.version_id} className="border-t"><td className="py-2 font-medium">v{version.version_number}</td><td><Badge variant="outline">{labels[version.lifecycle_status] || version.lifecycle_status}</Badge></td><td><Badge variant="outline">{projectionLabel(version)}</Badge></td><td className="text-muted-foreground">{new Date(version.created_at).toLocaleString()}</td><td className="text-right">{version.lifecycle_status === "current" ? <><Button variant="ghost" size="sm" title="在 Chat 中验收当前版本" onClick={async () => { const next = await createCurrentDocumentChatSession(documentId); router.push(`/chat/${next.session_id}`); }}><MessageSquareText className="mr-1.5 size-4" />Chat 验收</Button><Button variant="outline" size="sm" title="发布到技能知识库" disabled={publishingVersionId === version.version_id} onClick={() => void publishToSkillKb(version)}>{publishingVersionId === version.version_id ? <Loader2 className="mr-2 size-4 animate-spin" /> : <BookOpenCheck className="mr-2 size-4" />}{version.projection_status === "searchable" ? "重新校验" : "发布到技能"}</Button></> : null}{version.lifecycle_status === "superseded" ? <Button variant="ghost" size="sm" title="恢复该版本" onClick={async () => { if (!window.confirm(`确认恢复版本 ${version.version_number}？`)) return; await transitionDistilledDocumentVersion(documentId, version.version_id, "rollback", { apply: true, reason: "admin rollback", expected_current_version_id: selected?.current_version_id }); await refresh(documentId); }}><RotateCcw className="size-4" /></Button> : null}{version.lifecycle_status !== "current" && version.lifecycle_status !== "archived" ? <Button variant="ghost" size="sm" title="归档" onClick={async () => { await transitionDistilledDocumentVersion(documentId, version.version_id, "archive", { apply: true, reason: "admin archive" }); await refresh(documentId); }}><Archive className="size-4" /></Button> : null}</td></tr>)}</tbody></table></div> : <p className="mt-2 text-sm text-muted-foreground">完成一次蒸馏和入库后，可将其登记为可审计版本。</p>}
    {notice ? <p className={`mt-2 text-sm ${notice.startsWith("已发布") ? "text-success-fg" : "text-danger-fg"}`}>{notice}</p> : null}
  </section>;
}
