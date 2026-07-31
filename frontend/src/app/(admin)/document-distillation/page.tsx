"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { FileSearch } from "lucide-react";

import {
  getDocumentDistillationWorkspace,
  type DocumentKnowledgeTask,
  type DocumentKnowledgeTaskTab,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { DocumentDistillationIntakeDialog } from "@/components/document-distillation/DocumentDistillationIntakeDialog";
import {
  buildDocumentWorkbenchDocumentUrl,
  DOCUMENT_KNOWLEDGE_TASK_TABS,
  hasPollableDocumentKnowledgeTasks,
  parseDocumentKnowledgeTaskTab,
  tasksForTab,
} from "@/lib/document-distillation-workbench";
import { DocumentKnowledgeTaskList } from "@/components/document-distillation/DocumentKnowledgeTaskList";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";

/** Everything reached from this list returns to this list. */
const WORKSPACE_SOURCE = { entry: "workspace" as const, libraryFileId: null };
const LIST_POLL_INTERVAL_MS = 5000;

/**
 * 文档知识任务 — unfinished work only.
 *
 * This page is deliberately not a document index: there is no filename search,
 * no source filter, no completed tab and no 问答 entry. A document whose 原文 is
 * answerable and whose targets are all saved has nothing to do here and lives in
 * 资料库 instead. Keeping both surfaces listing the same documents is what made
 * "已完成" mean four different things depending on which page you were on.
 */
export default function DocumentDistillationPage() {
  const { user } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [tasks, setTasks] = useState<DocumentKnowledgeTask[]>([]);
  const [counts, setCounts] = useState<Record<DocumentKnowledgeTaskTab, number>>({
    running: 0,
    review: 0,
    attention: 0,
  });
  // The URL owns the tab so 资料库's activity chip can deep-link into it and a
  // shared link replays the same view. `filter=running` from the old
  // document-list contract still lands on the running tab.
  const tab = parseDocumentKnowledgeTaskTab(
    searchParams.get("tab") ?? searchParams.get("filter"),
  );
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  const refresh = useCallback(async (options?: { silent?: boolean }) => {
    // A silent pass is what background polling uses: rows already on screen stay
    // in the DOM instead of flashing back to a full-table loading state, and the
    // selected task is not reset underneath the user.
    if (!options?.silent) setLoading(true);
    setError("");
    try {
      const result = await getDocumentDistillationWorkspace();
      setTasks(result.tasks);
      setCounts(result.counts);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (!options?.silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  // Only work the pipeline is actually advancing keeps the queue polling;
  // a target waiting for a person must not spin.
  const pollable = useMemo(() => hasPollableDocumentKnowledgeTasks(tasks, tab), [tasks, tab]);
  useEffect(() => {
    if (user?.role !== "admin" || !pollable) return;
    const timer = window.setInterval(() => void refresh({ silent: true }), LIST_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [pollable, refresh, user?.role]);

  function selectTab(next: DocumentKnowledgeTaskTab) {
    const query = new URLSearchParams(searchParams.toString());
    query.delete("filter");
    query.set("tab", next);
    router.replace(`/document-distillation?${query.toString()}`);
  }

  const visible = useMemo(() => tasksForTab(tasks, tab), [tasks, tab]);

  if (!user || user.role !== "admin") return null;

  return <>
    <Header fixed><div className="flex min-w-0 items-center gap-3"><FileSearch className="size-5 text-muted-foreground" /><h1 className="truncate text-base font-semibold">文档知识任务</h1></div></Header>
    <Main className="gap-0 px-0 py-0">
      <section className="flex flex-wrap items-center gap-3 border-b px-5 py-4 border-faint">
        <div className="mr-auto">
          <h2 className="text-lg font-semibold">文档知识任务</h2>
          <p className="mt-1 text-sm text-muted-foreground">只显示未完成的工作；已完成的文档在资料库中查看和使用。</p>
        </div>
        <DocumentDistillationIntakeDialog documents={[]} onCreated={(result) => router.push(buildDocumentWorkbenchDocumentUrl(result.document_id, WORKSPACE_SOURCE))} />
      </section>
      <div className="flex flex-wrap gap-1 border-b px-5 py-2 border-faint" role="tablist" aria-label="任务筛选">
        {DOCUMENT_KNOWLEDGE_TASK_TABS.map(([value, label]) => (
          <Button
            key={value}
            role="tab"
            aria-selected={tab === value}
            variant={tab === value ? "secondary" : "ghost"}
            size="sm"
            data-testid={`document-task-tab-${value}`}
            onClick={() => selectTab(value)}
          >
            {label} {counts[value] ?? 0}
          </Button>
        ))}
      </div>
      {error ? <div className="border-b border-danger-border bg-danger-bg px-5 py-3 text-sm text-danger-fg">{error}</div> : null}
      {loading ? (
        <div className="px-5 py-12 text-center text-sm text-muted-foreground">正在加载任务…</div>
      ) : (
        <DocumentKnowledgeTaskList
          tasks={visible}
          selectedRunId={selectedRunId}
          onSelect={(runId: string | null) => setSelectedRunId(runId)}
          onOpen={(task: DocumentKnowledgeTask) => router.push(
            buildDocumentWorkbenchDocumentUrl(task.document_id, WORKSPACE_SOURCE, {
              run: task.run_id ?? undefined,
            }),
          )}
        />
      )}
    </Main>
  </>;
}
