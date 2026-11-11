"use client";
import { useCallback, useEffect, useState } from "react";
import { useLibrarySearch, useLatestLibraryRequest } from "@/hooks/use-library-search";
import {
  getLibraryFile,
  getSupplementQueue,
  type LibraryFile,
  type SupplementQueue,
  type TextSupplementState,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { TextSupplementEditor } from "./TextSupplementEditor";
import {
  SupplementStatus,
  ConfirmationLine,
  DraftSource,
  supplementSummary,
} from "./TextSupplementShared";
const stateLabels: Record<TextSupplementState, string> = {
  pending: "待确认",
  confirmed: "已确认未应用",
  applying: "正在生效",
  active: "已生效",
  failed: "没有生效",
  needs_reanchor: "需要重新选位置",
  superseded: "已被替代",
  rejected: "已拒绝",
};
export function TextSupplementQueue({
  open,
  onOpenChange,
  onChanged,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onChanged?: () => void;
}) {
  const [data, setData] = useState<SupplementQueue | null>(null),
    [state, setState] = useState("pending"),
    [mine, setMine] = useState(false),
    [error, setError] = useState(""),
    [file, setFile] = useState<LibraryFile | null>(null),
    [page, setPage] = useState(1),
    [editorOpen, setEditorOpen] = useState(false);
  const { query: q, searchText, pending: searchPending, inputProps: searchInputProps } = useLibrarySearch();
  const beginRequest = useLatestLibraryRequest([open, state, mine, searchText.trim(), searchPending]);
  const load = useCallback(async (cursor?: string) => {
    if (!open || searchPending) return;
    const isCurrent = beginRequest();
    if (!cursor) setData(null);
    try {
      const r = await getSupplementQueue(
        new URLSearchParams({
          ui_state: state,
          only_mine: String(mine),
          q,
          limit: "20",
          ...(cursor ? { cursor } : {}),
        }),
      );
      if (!isCurrent()) return;
      setData((old) => (cursor && old ? { ...r, groups: [...old.groups, ...r.groups] } : r));
      setError("");
    } catch (e) {
      if (isCurrent()) setError(e instanceof Error ? e.message : "加载失败。");
    }
  }, [open, state, mine, q, searchPending, beginRequest]);
  useEffect(() => {
    void load();
  }, [load]);
  const openEditor = async (id: string, p: number) => {
    try {
      setFile(await getLibraryFile(id));
      setPage(p);
      setEditorOpen(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "打开失败。");
    }
  };
  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-h-[90vh] sm:max-w-[840px] overflow-auto">
          <DialogHeader>
            <DialogTitle>正文补录</DialogTitle>
            <DialogDescription>
              清单里不能直接确认：请打开编辑器，对照原图逐条核对。
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-wrap gap-2">
            {Object.entries(stateLabels).map(([key, label]) => (
              <Button
                key={key}
                variant={state === key ? "default" : "outline"}
                size="sm"
                onClick={() => setState(key)}
              >
                {label} {data?.counts_by_state[key as TextSupplementState] || 0}
              </Button>
            ))}
          </div>
          <div className="flex items-center gap-3">
            <Input placeholder="搜索资料名" {...searchInputProps} />
            <label className="shrink-0 text-sm">
              <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} />{" "}
              只看我的
            </label>
          </div>
          {error ? (
            <p role="alert" className="text-danger-fg">
              {error}
            </p>
          ) : null}
          {data?.groups.map((g) => (
            <details key={g.doc_id} open className="rounded-lg border p-3">
              <summary className="flex cursor-pointer items-center justify-between gap-3 text-sm font-semibold">
                <span>
                  {g.title} ·{" "}
                  {Object.entries(g.counts)
                    .filter(([, n]) => n)
                    .map(([s, n]) => `${stateLabels[s as TextSupplementState]} ${n}`)
                    .join(" · ")}
                </span>
                {g.can_write ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={(e) => {
                      e.preventDefault();
                      void openEditor(g.file_id, g.items[0]?.payload.page_no || 1);
                    }}
                  >
                    打开核对
                  </Button>
                ) : null}
              </summary>
              <div className="space-y-3 pt-3">
                {g.unavailable ? (
                  <p role="alert" className="text-danger-fg">
                    {g.message || "这份资料的正文暂不可用。"}
                  </p>
                ) : null}
                {g.items.map((d) => (
                  <div key={d.draft_id} className="border-t py-3">
                    <div
                      data-testid="supplement-queue-row"
                      className="grid grid-cols-[60px_100px_minmax(0,1fr)_120px] items-start gap-3 text-sm"
                    >
                      <span>第 {d.payload.page_no} 页</span>
                      <span>
                        {(
                          {
                            correct_text: "改错字",
                            restore_heading: "补/修标题",
                            revert: "撤销",
                          } as Record<string, string>
                        )[d.payload.operation_kind] || "补文字"}
                      </span>
                      <p className="whitespace-pre-wrap break-words">
                        {supplementSummary(d.payload, [], d.display_change)}
                      </p>
                      <SupplementStatus draft={d} />
                    </div>
                    <DraftSource draft={d} />
                    <ConfirmationLine value={d.confirmation} />
                  </div>
                ))}
                {!g.can_write ? (
                  <p className="text-xs text-muted-foreground">仅文档所有者中的管理员可处理</p>
                ) : null}
                {g.next_item_cursor ? (
                  <Button
                    variant="link"
                    onClick={() => void openEditor(g.file_id, g.items[0]?.payload.page_no || 1)}
                  >
                    查看本文档全部补录
                  </Button>
                ) : null}
              </div>
            </details>
          ))}
          {data && !data.groups.length ? (
            <p className="py-8 text-center text-sm text-muted-foreground">
              没有待处理的正文补录。在资料详情的“查看系统识别的内容”里，可以对照原图补录漏掉的文字。
            </p>
          ) : null}
          {data?.next_cursor ? (
            <Button variant="outline" disabled={searchPending} onClick={() => void load(data.next_cursor!)}>
              加载更多
            </Button>
          ) : null}
        </DialogContent>
      </Dialog>
      {file ? (
        <TextSupplementEditor
          file={file}
          open={editorOpen}
          onOpenChange={(v) => {
            setEditorOpen(v);
            if (!v) {
              void load();
              onChanged?.();
            }
          }}
          initialPage={page}
          onChanged={() => {
            void load();
            onChanged?.();
          }}
        />
      ) : null}
    </>
  );
}
