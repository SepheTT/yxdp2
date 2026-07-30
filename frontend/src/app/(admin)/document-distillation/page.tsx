"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { FileSearch } from "lucide-react";

import {
  createCurrentDocumentChatSession,
  getDocumentDistillationWorkspace,
  type DocumentWorkspaceRun,
  type DocumentWorkspaceSummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { DocumentDistillationIntakeDialog } from "@/components/document-distillation/DocumentDistillationIntakeDialog";
import {
  buildDocumentWorkbenchDocumentUrl,
  countDocumentWorkspaceListFilters,
  DOCUMENT_WORKSPACE_LIST_FILTERS,
  hasRunningDocumentTargets,
  matchesDocumentWorkspaceListFilter,
  parseDocumentWorkspaceListFilter,
  sortDocumentWorkspaceListByUpdatedAt,
  type DocumentWorkspaceListFilter,
} from "@/lib/document-distillation-workbench";

/** Everything reached from this list returns to this list. */
const WORKSPACE_SOURCE = { entry: "workspace" as const, libraryFileId: null };
import { DocumentDistillationWorkspaceList } from "@/components/document-distillation/DocumentDistillationWorkspaceList";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";

const LIST_POLL_INTERVAL_MS = 5000;

export default function DocumentDistillationPage() {
  const { user } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [documents, setDocuments] = useState<DocumentWorkspaceSummary[]>([]);
  const [unregistered, setUnregistered] = useState<DocumentWorkspaceRun[]>([]);
  // The URL owns the filter, so 资料库's activity count can deep-link into
  // `?filter=running` and a shared link replays the same view.
  const filter: DocumentWorkspaceListFilter = parseDocumentWorkspaceListFilter(searchParams.get("filter"));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  const refresh = useCallback(async (options?: { silent?: boolean }) => {
    // A silent pass is what background polling uses: the rows already on screen
    // stay in the DOM instead of flashing back to a full-table loading state.
    if (!options?.silent) setLoading(true);
    setError("");
    try {
      const result = await getDocumentDistillationWorkspace();
      setDocuments(result.documents);
      setUnregistered(result.unregistered_runs);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (!options?.silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  // Only a target the pipeline is actually advancing keeps the list polling;
  // `prepared` waits for a person, so it must not spin.
  const hasRunningTargets = useMemo(() => hasRunningDocumentTargets(documents), [documents]);
  useEffect(() => {
    if (user?.role !== "admin" || !hasRunningTargets) return;
    const timer = window.setInterval(() => void refresh({ silent: true }), LIST_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [hasRunningTargets, refresh, user?.role]);

  function selectFilter(next: DocumentWorkspaceListFilter) {
    const query = new URLSearchParams(searchParams.toString());
    if (next === "all") query.delete("filter");
    else query.set("filter", next);
    const suffix = query.toString();
    router.replace(suffix ? `/document-distillation?${suffix}` : "/document-distillation");
  }

  async function askDocument(documentId: string) {
    setError("");
    try {
      const next = await createCurrentDocumentChatSession(documentId);
      router.push(`/chat/${next.session_id}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }

  const filterCounts = useMemo(() => countDocumentWorkspaceListFilters(documents), [documents]);
  const visible = useMemo(
    () => sortDocumentWorkspaceListByUpdatedAt(
      documents.filter((item) => matchesDocumentWorkspaceListFilter(item, filter)),
    ),
    [documents, filter],
  );

  if (!user || user.role !== "admin") return null;

  return <>
    <Header fixed><div className="flex min-w-0 items-center gap-3"><FileSearch className="size-5 text-muted-foreground" /><h1 className="truncate text-base font-semibold">文档知识</h1></div></Header>
    <Main className="gap-0 px-0 py-0">
      <section className="flex flex-wrap items-center gap-3 border-b px-5 py-4 border-faint">
        <div className="mr-auto"><h2 className="text-lg font-semibold">文档知识</h2><p className="mt-1 text-sm text-muted-foreground">上传后即可检索和问答；需要时再按目标整理信息。</p></div>
        <DocumentDistillationIntakeDialog documents={documents} onCreated={(result) => router.push(buildDocumentWorkbenchDocumentUrl(result.document_id, WORKSPACE_SOURCE))} />
      </section>
      {/* Chips count *document rows*; each row also shows its own target counts,
          so this number and 资料库's target count cannot be mistaken for each other. */}
      <div className="flex flex-wrap gap-1 border-b px-5 py-2 border-faint" role="tablist" aria-label="待办筛选">
        {DOCUMENT_WORKSPACE_LIST_FILTERS.map(([value, label]) => <Button key={value} role="tab" aria-selected={filter === value} variant={filter === value ? "secondary" : "ghost"} size="sm" data-testid={`document-workspace-filter-${value}`} onClick={() => selectFilter(value)}>{label} {filterCounts[value]}</Button>)}
      </div>
      {error ? <div className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</div> : null}
      {loading ? <div className="px-5 py-12 text-center text-sm text-muted-foreground">正在加载文档…</div> : <DocumentDistillationWorkspaceList documents={visible} unregisteredRuns={unregistered} onRefresh={() => void refresh()} onRegistered={(documentId) => router.push(`/document-distillation/documents/${documentId}`)} onAskDocument={(documentId) => void askDocument(documentId)} />}
    </Main>
  </>;
}
