"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import {
  Download,
  FileText,
  Loader2,
  Printer,
  RotateCcw,
  Save,
  Sparkles,
  ChevronDown,
} from "lucide-react";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

import {
  PlateMarkdownRenderer,
  type PlateArtifactApi,
} from "@/components/chat/PlateMarkdownRenderer";
import {
  sanitizePlateHtmlForExport,
  wrapWordHtml,
  wrapPrintHtml,
  downloadBlob,
  printHtmlInIframe,
} from "@/lib/artifact-export";
import {
  API_BASE,
  getWritingDraft,
  updateWritingDraft,
  deleteWritingDraft,
  streamWritingCompose,
  userHeaders,
} from "@/lib/api";

type SaveStatus = "saved" | "saving" | "dirty" | "error";

export default function WritingPage() {
  // ── State ──────────────────────────────────────────────────
  const [loading, setLoading] = useState(true);
  const [title, setTitle] = useState("");
  const [editorSeedContent, setEditorSeedContent] = useState("");
  const [lastSavedTitle, setLastSavedTitle] = useState("");
  const [lastSavedContent, setLastSavedContent] = useState("");
  const [draftGeneration, setDraftGeneration] = useState(0);
  const [saveStatus, setSaveStatus] = useState<SaveStatus>("saved");
  const [charCount, setCharCount] = useState(0);

  // AI compose
  const [prompt, setPrompt] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [streamingPreview, setStreamingPreview] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const composeSaveTimerRef = useRef<ReturnType<typeof setTimeout>>();

  const apiRef = useRef<PlateArtifactApi | null>(null);
  const titleDebounceRef = useRef<ReturnType<typeof setTimeout>>();
  const contentDebounceRef = useRef<ReturnType<typeof setTimeout>>();
  const contentDirtyRef = useRef(false);
  const titleDirtyRef = useRef(false);

  // Save generation counter — incremented on every edit, used to detect
  // stale save responses that arrive after newer edits have been made.
  const saveGenRef = useRef(0);

  // ── Load draft ─────────────────────────────────────────────
  const loadDraft = useCallback(async () => {
    try {
      setLoading(true);
      const draft = await getWritingDraft();
      setTitle(draft.title);
      setEditorSeedContent(draft.content);
      setLastSavedTitle(draft.title);
      setLastSavedContent(draft.content);
      setDraftGeneration(draft.generation);
      setCharCount(draft.character_count);
      contentDirtyRef.current = false;
      titleDirtyRef.current = false;
      setSaveStatus("saved");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "加载草稿失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDraft();
  }, [loadDraft]);

  // ── Save helpers ───────────────────────────────────────────
  const saveTitle = useCallback(
    async (newTitle: string) => {
      if (newTitle === lastSavedTitle) return;
      const gen = saveGenRef.current;
      setSaveStatus("saving");
      try {
        const draft = await updateWritingDraft({
          title: newTitle,
          expected_generation: draftGeneration,
        });
        if (saveGenRef.current === gen) {
          setLastSavedTitle(draft.title);
          setDraftGeneration(draft.generation);
          setCharCount(draft.character_count);
          titleDirtyRef.current = false;
          if (!contentDirtyRef.current) setSaveStatus("saved");
        }
      } catch (err) {
        if (saveGenRef.current !== gen) return;
        setSaveStatus("error");
        toast.error("标题保存失败");
      }
    },
    [lastSavedTitle, draftGeneration],
  );

  const saveContent = useCallback(async () => {
    const md = apiRef.current?.serializeToMarkdown() ?? "";
    if (md === lastSavedContent) {
      if (!contentDirtyRef.current && !titleDirtyRef.current) setSaveStatus("saved");
      return;
    }
    const gen = saveGenRef.current;
    setSaveStatus("saving");
    try {
      const draft = await updateWritingDraft({
        content: md,
        expected_generation: draftGeneration,
      });
      if (saveGenRef.current === gen) {
        setLastSavedContent(draft.content);
        setDraftGeneration(draft.generation);
        setCharCount(draft.character_count);
        contentDirtyRef.current = false;
        if (!titleDirtyRef.current) setSaveStatus("saved");
      }
    } catch (err) {
      if (saveGenRef.current !== gen) return;
      setSaveStatus("error");
      toast.error("正文保存失败");
    }
  }, [lastSavedContent, draftGeneration]);

  // ── Title change ───────────────────────────────────────────
  const handleTitleChange = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const val = e.target.value;
      setTitle(val);
      titleDirtyRef.current = true;
      saveGenRef.current++;
      setSaveStatus("dirty");
      clearTimeout(titleDebounceRef.current);
      titleDebounceRef.current = setTimeout(() => saveTitle(val), 800);
    },
    [saveTitle],
  );

  // ── Content dirty callback ─────────────────────────────────
  const debouncedSaveContent = useCallback(() => {
    clearTimeout(contentDebounceRef.current);
    contentDebounceRef.current = setTimeout(() => saveContent(), 1500);
  }, [saveContent]);

  const handleContentDirty = useCallback(() => {
    contentDirtyRef.current = true;
    saveGenRef.current++;
    setSaveStatus("dirty");
    debouncedSaveContent();
  }, [debouncedSaveContent]);

  // ── Manual save ────────────────────────────────────────────
  const handleManualSave = useCallback(async () => {
    clearTimeout(titleDebounceRef.current);
    clearTimeout(contentDebounceRef.current);
    const md = apiRef.current?.serializeToMarkdown() ?? "";
    const needTitle = title !== lastSavedTitle;
    const needContent = md !== lastSavedContent;
    if (!needTitle && !needContent) return;

    const gen = saveGenRef.current;
    setSaveStatus("saving");
    try {
      const body: Record<string, string> = {};
      if (needTitle) body.title = title;
      if (needContent) body.content = md;
      const draft = await updateWritingDraft({
        ...body,
        expected_generation: draftGeneration,
      });
      if (saveGenRef.current === gen) {
        setLastSavedTitle(draft.title);
        setLastSavedContent(draft.content);
        setDraftGeneration(draft.generation);
        setCharCount(draft.character_count);
        contentDirtyRef.current = false;
        titleDirtyRef.current = false;
        setSaveStatus("saved");
        toast.success("已保存");
      }
    } catch (err) {
      if (saveGenRef.current !== gen) return;
      setSaveStatus("error");
      toast.error("保存失败");
    }
  }, [title, lastSavedTitle, lastSavedContent, draftGeneration]);

  // ── beforeunload / pagehide ────────────────────────────────
  useEffect(() => {
    const handleBeforeUnload = (e: BeforeUnloadEvent) => {
      if (contentDirtyRef.current || titleDirtyRef.current || saveStatus === "dirty") {
        e.preventDefault();
      }
    };
    const handlePageHide = () => {
      const hasDirtyContent = contentDirtyRef.current;
      const hasDirtyTitle = titleDirtyRef.current;
      if (!hasDirtyContent && !hasDirtyTitle) return;

      const body: Record<string, string> = {};
      if (hasDirtyContent) {
        const md = apiRef.current?.serializeToMarkdown() ?? "";
        if (md !== lastSavedContent) body.content = md;
      }
      if (hasDirtyTitle && title !== lastSavedTitle) {
        body.title = title;
      }
      if (Object.keys(body).length === 0) return;

      // best-effort flush via fetch keepalive (supports auth headers + PATCH)
      try {
        fetch(
          `${API_BASE}/writing/draft`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json", ...userHeaders() },
            body: JSON.stringify({
              ...body,
              expected_generation: draftGeneration,
            }),
            keepalive: true,
          },
        );
      } catch {
        // fire-and-forget: ignore errors on page teardown
      }
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    window.addEventListener("pagehide", handlePageHide);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
      window.removeEventListener("pagehide", handlePageHide);
    };
  }, [saveStatus, lastSavedContent, title, lastSavedTitle, draftGeneration]);

  // ── AI Compose ─────────────────────────────────────────────
  const handleCompose = useCallback(
    async (mode: "generate" | "continue") => {
      if (!prompt.trim()) {
        toast.error("请输入写作要求");
        return;
      }

      const currentContent = apiRef.current?.serializeToMarkdown() ?? "";

      // If generating and there is existing content, we already confirmed via AlertDialog
      setStreaming(true);
      setStreamingPreview("");
      const controller = new AbortController();
      abortRef.current = controller;

      try {
        const resp = await streamWritingCompose(
          {
            prompt: prompt.trim(),
            current_content: mode === "continue" ? currentContent : undefined,
            title: title || undefined,
            mode,
          },
          controller.signal,
        );

        if (!resp.ok) {
          const text = await resp.text();
          toast.error(`AI 生成失败: ${text || resp.statusText}`);
          return;
        }

        const reader = resp.body?.getReader();
        if (!reader) return;
        const decoder = new TextDecoder();
        let accumulated = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          accumulated += decoder.decode(value, { stream: true });
          setStreamingPreview(accumulated);
        }

        // Detect backend error sentinel — do NOT write error text into the draft
        const ERROR_SENTINEL = "[__COMPOSE_ERROR__]";
        if (accumulated.includes(ERROR_SENTINEL)) {
          const errMsg = accumulated.split(ERROR_SENTINEL).pop()?.trim() || "生成失败";
          toast.error(`AI 生成失败: ${errMsg}`);
          return;
        }

        // Write result back to editor
        if (accumulated.trim()) {
          const newContent =
            mode === "continue" && currentContent.trim()
              ? currentContent + "\n\n" + accumulated
              : accumulated;
          setEditorSeedContent(newContent);
          setLastSavedContent(""); // force diff against new content
          contentDirtyRef.current = true;
          saveGenRef.current++;
          setSaveStatus("dirty");

          // Flush through the same generation-guarded save path
          // (short delay lets React commit the new editorSeedContent first)
          composeSaveTimerRef.current = setTimeout(() => {
            composeSaveTimerRef.current = undefined;
            void saveContent();
          }, 100);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        toast.error(`AI 生成出错: ${String(err)}`);
      } finally {
        setStreaming(false);
        setStreamingPreview("");
        abortRef.current = null;
      }
    },
    [prompt, title, saveContent],
  );

  const handleStopStreaming = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  // ── Reset draft ────────────────────────────────────────────
  const handleClearDraft = useCallback(async () => {
    // Cancel all pending work: autosaves, in-flight compose, post-compose save
    clearTimeout(titleDebounceRef.current);
    clearTimeout(contentDebounceRef.current);
    clearTimeout(composeSaveTimerRef.current);
    composeSaveTimerRef.current = undefined;
    abortRef.current?.abort();
    abortRef.current = null;
    contentDirtyRef.current = false;
    titleDirtyRef.current = false;
    saveGenRef.current++;
    setStreaming(false);
    setStreamingPreview("");
    try {
      await deleteWritingDraft();
      await loadDraft();
      toast.success("已清空草稿");
    } catch (err) {
      toast.error("清空失败");
    }
  }, [loadDraft]);

  // ── Export ─────────────────────────────────────────────────
  const handleExportWord = useCallback(async () => {
    const html = await apiRef.current?.serializeToHtml();
    if (!html) return;
    const clean = sanitizePlateHtmlForExport(html);
    const doc = wrapWordHtml(clean, title);
    const blob = new Blob([doc], { type: "application/msword" });
    downloadBlob(blob, `${title || "文档"}.doc`);
  }, [title]);

  const handleExportMarkdown = useCallback(() => {
    const md = apiRef.current?.serializeToMarkdown() ?? "";
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    downloadBlob(blob, `${title || "文档"}.md`);
  }, [title]);

  const handlePrint = useCallback(async () => {
    const html = await apiRef.current?.serializeToHtml();
    if (!html) return;
    const clean = sanitizePlateHtmlForExport(html);
    const doc = wrapPrintHtml(clean, title);
    printHtmlInIframe(doc);
  }, [title]);

  // ── Save status label ─────────────────────────────────────
  const saveStatusLabel = {
    saved: "已保存",
    saving: "保存中...",
    dirty: "未保存",
    error: "保存失败",
  }[saveStatus];

  const saveStatusColor = {
    saved: "text-muted-foreground",
    saving: "text-muted-foreground",
    dirty: "text-amber-500",
    error: "text-destructive",
  }[saveStatus];

  // ── Render ─────────────────────────────────────────────────
  if (loading) {
    return (
      <>
        <Header breadcrumbs={[{ label: "AI 创作" }]} />
        <Main>
          <div className="flex items-center justify-center py-20">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        </Main>
      </>
    );
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "AI 创作" }]} />
      <Main fixed className="p-0">
        <div className="mx-auto flex w-full max-w-[980px] flex-1 flex-col overflow-hidden">
          {/* AI Compose Bar */}
          <div className="shrink-0 border-b border-border bg-card p-4">
            <div className="flex flex-col gap-3">
              <div className="flex items-center gap-2 text-sm font-medium text-foreground">
                <Sparkles className="h-4 w-4" />
                AI 写作助手
              </div>
              <Textarea
                placeholder="描述你想写的内容，如：写一篇关于人工智能在医疗领域应用的综述..."
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                disabled={streaming}
                className="min-h-[72px] resize-none"
                rows={2}
              />
              <div className="flex gap-2">
                {/* Generate button — confirm if content exists */}
                {(apiRef.current?.serializeToMarkdown() ?? "").trim() ? (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button size="sm" disabled={streaming || !prompt.trim()}>
                        <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                        生成初稿
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>生成初稿</AlertDialogTitle>
                        <AlertDialogDescription>
                          当前正文不为空，生成初稿将替换全部内容。确认继续？
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={() => handleCompose("generate")}>
                          确认生成
                        </AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                ) : (
                  <Button
                    size="sm"
                    disabled={streaming || !prompt.trim()}
                    onClick={() => handleCompose("generate")}
                  >
                    <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                    生成初稿
                  </Button>
                )}

                <Button
                  size="sm"
                  variant="outline"
                  disabled={streaming || !prompt.trim()}
                  onClick={() => handleCompose("continue")}
                >
                  基于当前内容续写
                </Button>

                {streaming && (
                  <Button size="sm" variant="ghost" onClick={handleStopStreaming}>
                    停止生成
                  </Button>
                )}
              </div>
            </div>
          </div>

          {/* Title + Reset */}
          <div className="flex shrink-0 items-center gap-3 px-4 pt-3 pb-1">
            <Input
              value={title}
              onChange={handleTitleChange}
              placeholder="无标题草稿"
              className="flex-1 border-0 bg-transparent text-xl font-semibold shadow-none focus-visible:ring-0 px-0"
              maxLength={120}
            />
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <Button size="sm" variant="ghost" className="text-muted-foreground">
                  <RotateCcw className="mr-1.5 h-3.5 w-3.5" />
                  重新开始
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogHeader>
                  <AlertDialogTitle>重新开始</AlertDialogTitle>
                  <AlertDialogDescription>
                    确认清空当前草稿并开始新写作？此操作不可撤销。
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel>取消</AlertDialogCancel>
                  <AlertDialogAction onClick={handleClearDraft}>
                    确认清空
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          </div>

          {/* Editor — fills all remaining space */}
          <div className="flex-1 overflow-auto px-4 pb-2">
            <div className="rounded-lg border border-border bg-card p-6 shadow-sm min-h-full">
              <PlateMarkdownRenderer
                markdown={editorSeedContent}
                readOnly={false}
                enableAI={true}
                apiRef={apiRef}
                onContentDirty={handleContentDirty}
              />
            </div>
            {/* Streaming Preview */}
            {streaming && streamingPreview && (
              <div className="mt-2 rounded-lg border border-dashed border-primary/30 bg-primary/5 p-4">
                <div className="mb-2 flex items-center gap-2 text-sm font-medium text-primary">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  AI 正在生成...
                </div>
                <div className="prose prose-sm max-w-none dark:prose-invert whitespace-pre-wrap text-sm">
                  {streamingPreview}
                </div>
              </div>
            )}
          </div>

          {/* Footer — pinned to bottom */}
          <div className="flex shrink-0 items-center justify-between border-t border-border bg-card px-4 py-2.5">
            <div className="flex items-center gap-4 text-sm">
              <span className={saveStatusColor}>
                {saveStatus === "saving" && (
                  <Loader2 className="mr-1 inline h-3 w-3 animate-spin" />
                )}
                {saveStatusLabel}
              </span>
              <span className="text-muted-foreground">{charCount} 字</span>
            </div>
            <div className="flex items-center gap-2">
              {/* Export dropdown */}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button size="sm" variant="outline">
                    <Download className="mr-1.5 h-3.5 w-3.5" />
                    导出
                    <ChevronDown className="ml-1 h-3 w-3" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onClick={handleExportWord}>
                    <FileText className="mr-2 h-4 w-4" />
                    导出 Word (.doc)
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={handleExportMarkdown}>
                    <Download className="mr-2 h-4 w-4" />
                    导出 Markdown (.md)
                  </DropdownMenuItem>
                  <DropdownMenuItem onClick={handlePrint}>
                    <Printer className="mr-2 h-4 w-4" />
                    打印 / PDF
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>

              {/* Manual save */}
              <Button size="sm" onClick={handleManualSave} disabled={saveStatus === "saving"}>
                <Save className="mr-1.5 h-3.5 w-3.5" />
                保存
              </Button>
            </div>
          </div>
        </div>
      </Main>
    </>
  );
}
