"use client";
import { ReferenceSourceContext } from "../ReferenceSourceContext";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  getSupplementTrace,
  listTextSupplements,
  type LibraryFile,
  type SupplementTrace,
  type SupplementListing,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu";
import { TextSupplementEditor } from "./TextSupplementEditor";
import { BodyVersionsDialog } from "./BodyVersionsDialog";
import { SupplementDetail } from "./TextSupplementShared";

type Context = {
  doc: string;
  enabled: boolean;
  canWrite: boolean;
  traces: Record<number, SupplementTrace>;
  ensurePage: (p: number) => void;
  openEditor: (p: number, u?: string, mode?: "correct" | "gap") => void;
};
const C = createContext<Context | null>(null);
export function LibrarySupplements({
  file,
  children,
  onChanged,
}: {
  file: LibraryFile;
  children: ReactNode;
  onChanged?: () => void;
}) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [listing, setListing] = useState<SupplementListing | null>(null),
    [enabled, setEnabled] = useState(true),
    [traces, setTraces] = useState<Record<number, SupplementTrace>>({}),
    [editor, setEditor] = useState(false),
    [page, setPage] = useState(1),
    [unit, setUnit] = useState<string>(),
    [mode, setMode] = useState<"correct" | "gap">(),
    [versions, setVersions] = useState(false),
    [error, setError] = useState("");
  const requests = useRef(new Set<number>());
  const load = useCallback(() => {
    if (file.doc_id)
      void listTextSupplements(file.doc_id, undefined, referenceSource)
        .then(async (r) => {
          let cursor = r.next_cursor;
          while (cursor) {
            const next = await listTextSupplements(file.doc_id!, cursor, referenceSource);
            r = { ...r, items: [...r.items, ...next.items] };
            cursor = next.next_cursor;
          }
          setListing(r);
          requests.current.clear();
          setTraces({});
        })
        .catch((e) => setError(e.message));
  }, [file.doc_id, referenceSource]);
  useEffect(load, [load]);
  const openEditor = (p: number, u?: string, intent?: "correct" | "gap") => {
    setMode(intent);
    setPage(p);
    setUnit(u);
    setEditor(true);
  };
  const ensurePage = useCallback(
    (p: number) => {
      if (!enabled || !listing || !file.doc_id || requests.current.has(p)) return;
      requests.current.add(p);
      void getSupplementTrace(file.doc_id, p, listing.expected_active_pair, referenceSource)
        .then((r) => setTraces((old) => ({ ...old, [p]: r })))
        .catch((e) => {
          requests.current.delete(p);
          setError(e.message);
        });
    },
    [listing, enabled, file.doc_id, referenceSource],
  );
  return (
    <C.Provider
      value={{
        doc: file.doc_id || "",
        enabled,
        canWrite: !!listing?.summary.can_write,
        traces,
        ensurePage,
        openEditor,
      }}
    >
      {file.doc_id ? (
        <div className="border-b px-4 py-2 text-sm">
          <details>
            <summary className="w-fit cursor-pointer text-primary">更多</summary>
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
                显示补录痕迹
              </label>
              <Button size="sm" variant="outline" onClick={() => setVersions(true)}>正文版本记录</Button>
            </div>
          </details>
          {error ? <span className="text-xs text-danger-fg">{error}</span> : null}
        </div>
      ) : null}
      {listing?.summary.counts.pending ? (
        <div className="mx-4 my-2 rounded-lg border border-warning-border bg-warning-bg p-3 text-sm text-warning-fg">
          <strong>部分内容需核对</strong>
          {Object.entries(
            listing.items
              .filter((d) => d.ui_state === "pending")
              .reduce<Record<number, number>>((r, d) => {
                r[d.payload.page_no] = (r[d.payload.page_no] || 0) + 1;
                return r;
              }, {}),
          ).map(([p, n]) => (
            <button className="ml-3 underline" key={p} onClick={() => openEditor(Number(p))}>
              第 {p} 页正文补录 {n} 处待确认
            </button>
          ))}
        </div>
      ) : null}
      {children}
      {file.doc_id ? (
        <>
          <TextSupplementEditor
            file={file}
            open={editor}
            onOpenChange={setEditor}
            initialPage={page}
            initialUnit={unit}
            initialMode={mode}
            onChanged={() => {
              load();
              onChanged?.();
            }}
          />
          <BodyVersionsDialog
            file={{ ...file, text_supplement_summary: listing?.summary }}
            open={versions}
            onOpenChange={setVersions}
            onChanged={() => {
              load();
              onChanged?.();
            }}
          />
        </>
      ) : null}
    </C.Provider>
  );
}
export function SupplementPageTools({ page }: { page: number }) {
  const c = useContext(C);
  useEffect(() => {
    c?.ensurePage(page);
  }, [c?.ensurePage, page]);
  return c?.canWrite ? (
    <Button size="sm" variant="outline" onClick={() => c.openEditor(page)}>
      对照原图补录这一页
    </Button>
  ) : null;
}
export function SupplementUnitTools({ page, unit }: { page: number; unit: string }) {
  const c = useContext(C);
  useEffect(() => {
    c?.ensurePage(page);
  }, [c?.ensurePage, page]);
  if (!c) return null;
  const ops = c.enabled
    ? (c.traces[page]?.items || []).filter((op) =>
        op.effective_ranges?.some((r) => r.block_id === unit),
      )
    : [];
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      {ops.map((op) => (
        <SupplementDetail key={op.operation_id} doc={c.doc} item={op} />
      ))}
      {c.canWrite ? (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="sm" aria-label="正文补录操作">
              ⋯
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem onSelect={() => c.openEditor(page, unit, "correct")}>
              这段有错字 / 标题不对
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => c.openEditor(page, unit, "gap")}>
              这段前后漏了内容
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </span>
  );
}
export function SupplementText({ page, unit, text }: { page: number; unit: string; text: string }) {
  const c = useContext(C);
  if (!c?.enabled) return <>{text}</>;
  const ranges = (c.traces[page]?.items || [])
    .flatMap((op) =>
      (op.effective_ranges || []).filter((r) => r.block_id === unit).map((r) => ({ ...r, op })),
    )
    .sort((a, b) => a.start - b.start);
  if (!ranges.length) return <>{text}</>;
  const points = Array.from(text),
    parts: ReactNode[] = [];
  let end = 0;
  ranges.forEach((r, i) => {
    if (r.start < end) return;
    parts.push(points.slice(end, r.start).join(""));
    parts.push(
      <span
        key={i}
        className={
          r.op.operation_kind === "correct_text"
            ? "underline decoration-dotted decoration-primary underline-offset-4"
            : "border-l-2 border-info-border bg-info-bg pl-1"
        }
      >
        {points.slice(r.start, r.end).join("")}
      </span>,
    );
    end = r.end;
  });
  parts.push(points.slice(end).join(""));
  return <>{parts}</>;
}
export function LibraryPreviewSupplements({ docId, onJump }: { docId: string; onJump: (page: number) => void }) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [trace, setTrace] = useState<SupplementTrace | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let live = true;
    setTrace(null);
    setError("");
    void (async () => {
      try {
        const listing = await listTextSupplements(docId, undefined, referenceSource);
        if (!live) return;
        const result = await getSupplementTrace(docId, 0, listing.expected_active_pair, referenceSource);
        if (live) setTrace(result);
      } catch (failure) {
        if (live) setError((failure as { status?: number })?.status === 403
          ? "你没有权限查看这份资料的正文补录。"
          : "正文补录暂时无法加载，请重试。");
      }
    })();
    return () => { live = false; };
  }, [docId, retry, referenceSource]);

  if (!error && !trace?.items.length) return null;

  const pages = new Map<number, SupplementTrace["items"]>();
  for (const item of trace?.items ?? []) {
    const group = pages.get(item.page_no);
    if (group) group.push(item);
    else pages.set(item.page_no, [item]);
  }

  return (
    <aside aria-label="正文补录" className="w-64 shrink-0 space-y-3 overflow-auto border-l p-4">
      <h3 className="text-sm font-semibold">正文补录</h3>
      {error && <div className="space-y-2">
        <p role="alert" className="text-xs text-danger-fg">{error}</p>
        <Button size="sm" variant="outline" onClick={() => setRetry(n => n + 1)}>重试</Button>
      </div>}
      {[...pages.entries()].sort(([a], [b]) => a - b).map(([page, operations]) => (
        <section className="space-y-2 border-t pt-2" key={page}>
          <Button variant="link" className="h-auto p-0" onClick={() => onJump(page)}>查看第 {page} 页原件</Button>
          {operations.map(operation => (
            <div className="rounded border p-2 text-sm" key={operation.operation_id}>
              <p>{operation.effective_text ?? operation.text}</p>
              <SupplementDetail doc={docId} item={operation} />
            </div>
          ))}
        </section>
      ))}
    </aside>
  );
}
export function TextSupplementAttention({ showMaintenance = true, ...props }: {
  file: LibraryFile;
  onChanged: () => void;
  children?: ReactNode;
  showMaintenance?: boolean;
}) {
  if (!showMaintenance) {
    return props.children ? <section data-testid="file-detail-attention"
      className="file-detail-section rounded-lg border border-warning-border bg-warning-bg p-3 text-sm">
      {props.children}
    </section> : null;
  }
  return <EditableSupplementAttention {...props} />;
}

function EditableSupplementAttention({
  file,
  onChanged,
  children,
}: {
  file: LibraryFile;
  onChanged: () => void;
  children?: ReactNode;
}) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [listing, setListing] = useState<SupplementListing | null>(null),
    [open, setOpen] = useState(false),
    [page, setPage] = useState(1);
  const load = useCallback(() => {
    if (file.doc_id && file.active_parse_run_id)
      void listTextSupplements(file.doc_id, undefined, referenceSource)
        .then(async (listing) => {
          let items = listing.items,
            cursor = listing.next_cursor;
          while (cursor) {
            const next = await listTextSupplements(file.doc_id!, cursor, referenceSource);
            items = [...items, ...next.items];
            cursor = next.next_cursor;
          }
          setListing({ ...listing, items });
        })
        .catch(() => {});
  }, [file.doc_id, file.active_parse_run_id]);
  useEffect(load, [load]);
  const s = listing?.summary || file.text_supplement_summary;
  const counts = s?.can_write
    ? s.counts
    : { pending: 0, applying: 0, failed: 0, needs_reanchor: 0 };
  const openFor = (state: string) => {
    setPage(listing?.items.find((d) => d.ui_state === state)?.payload.page_no || 1);
    setOpen(true);
  };
  return (
    <>
      {children || counts.pending || counts.applying || counts.failed || counts.needs_reanchor ? (
        <section
          data-testid="file-detail-attention"
          className="file-detail-section rounded-lg border border-warning-border bg-warning-bg p-3 text-sm"
        >
          <div className="file-detail-section-title">需要注意</div>
          {children}
          {Array.from(
            new Set(
              (s?.can_write ? listing?.items || [] : [])
                .filter((d) => d.ui_state === "pending")
                .map((d) => d.payload.page_no),
            ),
          )
            .sort((a, b) => a - b)
            .map((p) => (
              <p key={p}>
                <Button
                  variant="link"
                  size="sm"
                  onClick={() => {
                    setPage(p);
                    setOpen(true);
                  }}
                >
                  第 {p} 页 · 正文补录{" "}
                  {
                    (listing?.items || []).filter(
                      (d) => d.ui_state === "pending" && d.payload.page_no === p,
                    ).length
                  }{" "}
                  处待确认
                </Button>
              </p>
            ))}
          {counts.pending && !listing ? (
            <p>
              有 {counts.pending} 处正文补录等你确认。
              <Button variant="link" size="sm" onClick={() => openFor("pending")}>
                去确认 ›
              </Button>
            </p>
          ) : null}
          {counts.applying ? <p>正文补录正在生效，期间仍用原来的内容。</p> : null}
          {counts.failed ? (
            <p>
              {counts.failed} 处正文补录没有生效，原来的内容照常可用。
              <Button variant="link" size="sm" onClick={() => openFor("failed")}>
                查看原因 ›
              </Button>
            </p>
          ) : null}
          {counts.needs_reanchor ? (
            <p>
              {counts.needs_reanchor} 处需要重新选位置。
              <Button variant="link" size="sm" onClick={() => openFor("needs_reanchor")}>
                去处理 ›
              </Button>
            </p>
          ) : null}
        </section>
      ) : null}
      <TextSupplementEditor
        file={file}
        open={open}
        onOpenChange={setOpen}
        initialPage={page}
        onChanged={() => {
          load();
          onChanged();
        }}
      />
    </>
  );
}
