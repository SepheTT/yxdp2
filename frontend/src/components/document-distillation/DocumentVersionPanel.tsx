"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Archive, BookOpenCheck, CheckCircle2, History, Loader2, MessageSquareText, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { createCurrentDocumentChatSession, DistilledDocument, DistilledDocumentVersion, listDistilledDocuments, listDistilledDocumentVersions, publishDistilledVersionToSkillKb, transitionDistilledDocumentVersion } from "@/lib/api";

const labels: Record<string, string> = { staged: "待审核", in_review: "审核中", current: "当前发布", superseded: "历史版本", archived: "已归档", blocked: "需要处理" };
const projectionLabels: Record<string, string> = { not_published: "尚未用于问答", publishing: "正在发布", failed: "发布失败", superseded: "历史版本" };

function projectionLabel(version: DistilledDocumentVersion): string {
  if (version.projection_status === "searchable") {
    return "已用于智能问答";
  }
  return projectionLabels[version.projection_status || "not_published"] || "需要检查";
}

export function DocumentVersionPanel({ documentId: fixedDocumentId }: { documentId?: string } = {}) {
  const router = useRouter();
  const [documents, setDocuments] = useState<DistilledDocument[]>([]);
  const [documentId, setDocumentId] = useState(fixedDocumentId || "");
  const [versions, setVersions] = useState<DistilledDocumentVersion[]>([]);
  const [busy, setBusy] = useState(false);
  const [publishingVersionId, setPublishingVersionId] = useState("");
  const [notice, setNotice] = useState("");
  const [loadFailed, setLoadFailed] = useState(false);
  const [loadingVersions, setLoadingVersions] = useState(false);
  const selected = useMemo(() => documents.find((item) => item.document_id === documentId), [documents, documentId]);

  async function refresh(target = documentId, completed = "") {
    setLoadingVersions(true);
    try {
      const docs = await listDistilledDocuments();
      const next = fixedDocumentId || target || docs.documents[0]?.document_id || "";
      const nextVersions = next ? (await listDistilledDocumentVersions(next)).versions : [];
      setDocuments(docs.documents); setDocumentId(next); setVersions(nextVersions);
      setLoadFailed(false);
      setNotice(completed);
    } catch {
      setLoadFailed(true);
      setNotice(completed ? `${completed}但刷新版本记录失败，请刷新列表确认，勿重复操作。` : "加载发布版本记录失败，可能是权限已变化或网络异常，请重试。");
    } finally { setLoadingVersions(false); }
  }

  async function transition(version: DistilledDocumentVersion, action: "mark-in-review" | "activate" | "rollback" | "archive", label: string) {
    setBusy(true); setNotice("");
    try {
      await transitionDistilledDocumentVersion(documentId, version.version_id, action, {
        apply: true, reason: `admin ${action}`, expected_current_version_id: selected?.current_version_id,
      });
      await refresh(documentId, `${label}已完成。`);
    } catch { setNotice(`${label}失败，可能是权限或版本状态已变化，请刷新后重试。`); }
    finally { setBusy(false); }
  }

  async function openCurrentChat() {
    setBusy(true); setNotice("");
    try {
      const next = await createCurrentDocumentChatSession(documentId);
      router.push(`/chat/${next.session_id}`);
    } catch { setNotice("创建文档问答失败，原文状态或权限可能已变化。请刷新文档后重试。"); }
    finally { setBusy(false); }
  }

  useEffect(() => { void refresh(fixedDocumentId || ""); }, [fixedDocumentId]); // eslint-disable-line react-hooks/exhaustive-deps

  const primary = versions.find((v) => v.lifecycle_status === "staged") || versions.find((v) => v.lifecycle_status === "in_review");
  async function runPrimary() {
    if (!primary || !documentId) return;
    const action = primary.lifecycle_status === "staged" ? "mark-in-review" : "activate";
    if (action === "activate" && !window.confirm(`确认将版本 ${primary.version_number} 设为当前版本？`)) return;
    await transition(primary, action, action === "activate" ? "设为当前版本" : "进入审核");
  }

  async function publishToSkillKb(version: DistilledDocumentVersion) {
    if (!documentId || version.lifecycle_status !== "current") return;
    setPublishingVersionId(version.version_id); setNotice("");
    try {
      const preview = await publishDistilledVersionToSkillKb(documentId, version.version_id, false);
      if (!window.confirm(`确认将 ${preview.item_count} 条已审核知识发布到智能问答？`)) return;
      const result = await publishDistilledVersionToSkillKb(documentId, version.version_id, true);
      await refresh(documentId, result.status === "searchable" ? "已发布到智能问答。" : "发布失败，请稍后重试。");
    } catch { setNotice("发布到问答失败，可能是权限或版本状态已变化，请刷新后重试。"); }
    finally { setPublishingVersionId(""); }
  }

  return <section className="border-b bg-surface px-5 py-4" data-testid="document-version-panel">
    <div className="flex flex-wrap items-end gap-3">
      {!fixedDocumentId ? <label className="min-w-64 text-xs text-muted-foreground">知识文档
        <select className="mt-1 h-9 w-full rounded-md border bg-background px-3 text-sm text-foreground" value={documentId} onChange={(e) => { setDocumentId(e.target.value); setVersions([]); void refresh(e.target.value); }}>
          <option value="">尚无已登记文档</option>{documents.map((doc) => <option key={doc.document_id} value={doc.document_id}>{doc.title}</option>)}
        </select>
      </label> : <div><div className="text-xs text-muted-foreground">发布版本</div><div className="mt-1 text-sm font-medium">{selected?.title || "当前文档"}</div></div>}
      <div className="flex-1" />
      <Button variant="outline" size="sm" disabled={busy || loadingVersions || Boolean(publishingVersionId)} onClick={() => void refresh(documentId)}>刷新版本记录</Button>
      {primary ? <Button data-testid="version-primary-action" onClick={() => void runPrimary()} disabled={busy || loadingVersions || loadFailed}>{primary.lifecycle_status === "staged" ? <CheckCircle2 className="mr-2 size-4" /> : <History className="mr-2 size-4" />}{primary.lifecycle_status === "staged" ? "进入审核" : "设为当前版本"}</Button> : null}
    </div>
    {documentId ? <div className="mt-3 overflow-x-auto"><table className="w-full text-left text-sm"><thead className="text-xs text-muted-foreground"><tr><th className="py-2">版本</th><th>状态</th><th>问答状态</th><th>创建时间</th><th className="text-right">操作</th></tr></thead><tbody>{versions.map((version) => <tr key={version.version_id} className="border-t"><td className="py-2 font-medium">v{version.version_number}</td><td><Badge variant="outline">{labels[version.lifecycle_status] || "需要检查"}</Badge></td><td><Badge variant="outline">{projectionLabel(version)}</Badge></td><td className="text-muted-foreground">{new Date(version.created_at).toLocaleString("zh-CN", { hour12: false })}</td><td className="text-right">{version.lifecycle_status === "current" ? <><Button variant="ghost" size="sm" title="测试当前版本的问答效果" disabled={busy || loadingVersions || loadFailed} onClick={() => void openCurrentChat()}><MessageSquareText className="mr-1.5 size-4" />测试问答</Button><Button variant="outline" size="sm" title="发布到智能问答" disabled={Boolean(publishingVersionId) || busy || loadingVersions || loadFailed} onClick={() => void publishToSkillKb(version)}>{publishingVersionId === version.version_id ? <Loader2 className="mr-2 size-4 animate-spin" /> : <BookOpenCheck className="mr-2 size-4" />}{version.projection_status === "searchable" ? "重新发布到问答" : "发布到问答"}</Button></> : null}{version.lifecycle_status === "superseded" ? <Button variant="ghost" size="sm" title="恢复该版本" disabled={busy || loadingVersions || loadFailed} onClick={() => { if (window.confirm(`确认恢复版本 ${version.version_number}？`)) void transition(version, "rollback", "恢复版本"); }}><RotateCcw className="size-4" /></Button> : null}{version.lifecycle_status !== "current" && version.lifecycle_status !== "archived" ? <Button variant="ghost" size="sm" title="归档" disabled={busy || loadingVersions || loadFailed} onClick={() => void transition(version, "archive", "归档版本")}><Archive className="size-4" /></Button> : null}</td></tr>)}</tbody></table></div> : <p className="mt-2 text-sm text-muted-foreground">完成知识审核并发布后，会在这里保留版本。</p>}
    {notice ? <p className={`mt-2 text-sm ${!loadFailed && (notice.startsWith("已发布") || notice.includes("已完成")) ? "text-success-fg" : "text-danger-fg"}`}>{notice}</p> : null}
  </section>;
}
