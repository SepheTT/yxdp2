"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";

import {
  getDocumentDistillationWorkspace,
  type DocumentKnowledgeTask,
  type DocumentKnowledgeTaskTab,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  DOCUMENT_KNOWLEDGE_TASK_DEFAULT_PAGE_SIZE,
  buildDocumentWorkbenchDocumentUrl,
  clampDocumentKnowledgeTaskPage,
  documentKnowledgeTaskKey,
  documentKnowledgeTaskPageOf,
  hasPollableDocumentKnowledgeTasks,
  parseDocumentKnowledgeTaskTab,
  tasksForTab,
} from "@/lib/document-distillation-workbench";
import { DocumentKnowledgeTaskDetail } from "@/components/document-distillation/DocumentKnowledgeTaskDetail";
import { DocumentKnowledgeTaskList } from "@/components/document-distillation/DocumentKnowledgeTaskList";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import "./tasks.css";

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
 *
 * There is also no upload entry any more: creating a new file is a long-term
 * asset operation and belongs to 资料库.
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
  // The URL owns the tab so 资料库's activity badge can deep-link into it and a
  // shared link replays the same view. `filter=running` from the old
  // document-list contract still lands on the running tab.
  const tab = parseDocumentKnowledgeTaskTab(
    searchParams.get("tab") ?? searchParams.get("filter"),
  );
  // Composite identity, never a bare run id: a 原文 task may have no run, and one
  // document can hold a 原文 task and a target task at the same time.
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(DOCUMENT_KNOWLEDGE_TASK_DEFAULT_PAGE_SIZE);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  const refresh = useCallback(async (options?: { silent?: boolean }) => {
    // A silent pass is what background polling uses: rows already on screen stay
    // in the DOM instead of flashing back to a full-table loading state, and the
    // selected task is not reset underneath the user.
    if (!options?.silent) setLoading(true);
    setRefreshing(true);
    setError("");
    try {
      const result = await getDocumentDistillationWorkspace();
      setTasks(result.tasks);
      setCounts(result.counts);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (!options?.silent) setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") void refresh();
  }, [refresh, user?.role]);

  const visible = useMemo(() => tasksForTab(tasks, tab), [tasks, tab]);

  // Only work the pipeline is actually advancing keeps the queue polling;
  // a target waiting for a person must not spin.
  const pollable = useMemo(() => hasPollableDocumentKnowledgeTasks(tasks, tab), [tasks, tab]);
  useEffect(() => {
    if (user?.role !== "admin" || !pollable) return;
    const timer = window.setInterval(() => void refresh({ silent: true }), LIST_POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [pollable, refresh, user?.role]);

  // Switching tabs is a new table: page 1, and a selection from the previous tab
  // must not survive into it.
  const previousTab = useRef(tab);
  useEffect(() => {
    if (previousTab.current === tab) return;
    previousTab.current = tab;
    setPage(1);
    setSelectedKey(null);
  }, [tab]);

  // Reconcile the selection and the page with the rows that exist *now*.
  //
  // Keyed on the row set, deliberately not on `page`: a user who clicks 下一页
  // must not be dragged back by their own selection. This runs on first load and
  // whenever a refresh changes the table:
  //   * the selected task moved to another page → follow it;
  //   * the selected task finished → clamp the page, take its first row;
  //   * nothing selected yet → take the first row of the current page.
  const rowSignature = useMemo(() => visible.map(documentKnowledgeTaskKey).join("|"), [visible]);
  const selectionRef = useRef<{ key: string | null; page: number; pageSize: number }>({
    key: null,
    page: 1,
    pageSize: DOCUMENT_KNOWLEDGE_TASK_DEFAULT_PAGE_SIZE,
  });
  selectionRef.current = { key: selectedKey, page, pageSize };
  useEffect(() => {
    const { key, page: currentPage, pageSize: currentSize } = selectionRef.current;
    const rows = rowSignature ? rowSignature.split("|") : [];
    if (!rows.length) {
      setSelectedKey(null);
      setPage(1);
      return;
    }
    const index = key ? rows.indexOf(key) : -1;
    if (index >= 0) {
      const followed = Math.floor(index / currentSize) + 1;
      if (followed !== currentPage) setPage(followed);
      return;
    }
    const clamped = clampDocumentKnowledgeTaskPage(currentPage, rows.length, currentSize);
    if (clamped !== currentPage) setPage(clamped);
    setSelectedKey(rows[(clamped - 1) * currentSize] ?? rows[0]);
  }, [rowSignature]);

  const selectedTask = useMemo(
    () => visible.find((task) => documentKnowledgeTaskKey(task) === selectedKey) ?? null,
    [visible, selectedKey],
  );

  function selectTab(next: DocumentKnowledgeTaskTab) {
    const query = new URLSearchParams(searchParams.toString());
    query.delete("filter");
    query.set("tab", next);
    router.replace(`/document-distillation?${query.toString()}`);
  }

  const openTask = useCallback(
    (task: DocumentKnowledgeTask) =>
      router.push(
        buildDocumentWorkbenchDocumentUrl(task.document_id, WORKSPACE_SOURCE, {
          run: task.run_id ?? undefined,
        }),
      ),
    [router],
  );

  if (!user || user.role !== "admin") return null;

  return <>
    <Header fixed />
    <Main fixed className="max-w-none gap-4 px-5 py-4 xl:px-6 [&>*+*]:mt-4">
      <PageHeader title="文档知识任务" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
      <section className="task-topbar" data-testid="document-task-topbar">
        <div className="task-topbar-lead">
          <Tabs value={tab} onValueChange={(value) => selectTab(value as DocumentKnowledgeTaskTab)}>
            <TabsList className="h-9">
              <TabsTrigger value="running">进行中{counts.running > 0 && (" " + counts.running)}</TabsTrigger>
              <TabsTrigger value="review">等待审核{counts.review > 0 && (" " + counts.review)}</TabsTrigger>
              <TabsTrigger value="attention">需要处理{counts.attention > 0 && (" " + counts.attention)}</TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
        <div className="flex gap-2">
          <Button variant="ghost" data-testid="document-task-library-link" onClick={() => router.push("/library?document_knowledge=available")}>查看可用资料</Button>
          <Button variant="outline" className="h-9 px-4" data-testid="document-task-back-to-library" onClick={() => router.push("/library")}>
          <ArrowLeft className="mr-2 size-4" />
          返回资料库
          </Button>
        </div>
      </section>

      <div className={loading || error || visible.length === 0 ? "task-workspace task-workspace--single" : "task-workspace"}>
        {loading ? (
          <section className="task-pane task-pane--main">
            <div className="task-empty">正在加载任务…</div>
          </section>
        ) : error ? (
          <section className="task-pane task-pane--main">
            <div className="task-pane-header">
              <div className="task-pane-title">任务列表</div>
            </div>
            <div className="task-empty flex-col gap-3" data-testid="document-task-error">
              <span className="text-danger-fg">{error}</span>
              <Button variant="outline" size="sm" onClick={() => void refresh()} data-testid="document-task-retry">
                重试
              </Button>
            </div>
          </section>
        ) : visible.length === 0 ? (
          <section className="task-pane task-pane--main">
            <p className="task-empty" data-testid="document-task-empty">
              {tab === "running" ? "暂无进行中的任务。" : tab === "review" ? "暂无等待审核的任务。" : "暂无需要处理的任务。"}
            </p>
          </section>
        ) : (
          <DocumentKnowledgeTaskList
            tab={tab}
            tasks={visible}
            page={page}
            pageSize={pageSize}
            selectedKey={selectedKey}
            refreshing={refreshing}
            onSelect={(task) => setSelectedKey(documentKnowledgeTaskKey(task))}
            onOpen={openTask}
            onPageChange={setPage}
            onPageSizeChange={(next) => {
              setPageSize(next);
              setPage(1);
            }}
            onRefresh={() => void refresh()}
          />
        )}
        {!loading && !error && selectedTask && <DocumentKnowledgeTaskDetail task={selectedTask} onOpen={openTask} />}
      </div>
    </Main>
  </>;
}
