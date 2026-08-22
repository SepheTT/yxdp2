"use client";

import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileImage,
  FileText,
  ListTree,
  Loader2,
  MoreVertical,
  Search,
  Table2,
  Workflow,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { DocumentParsedContentDrawer } from "@/components/library/DocumentParsedContentDrawer";
import { DocumentTableMatrixEditor } from "@/components/library/DocumentTableMatrixEditor";
import {
  TABLE_INHERIT_MARKER,
  createEmptyTableMatrix,
  normalizeRepairList,
  normalizeRepairMatrix,
  validateTableMatrix,
} from "@/components/library/document-table-matrix-editor";
import { useAuth } from "@/lib/auth-context";
import {
  fetchLibraryFileBlob,
  fetchLibraryParsedFigureAsset,
  createLibraryExistingTableStructureRepair,
  getDocumentWorkspaceReviewQueue,
  getDocumentWorkspaceSearchUnits,
  getDocumentWorkspaceSummary,
  getLibraryFile,
  getLibraryParsedContent,
  getLibraryParsedFigure,
  getLibraryParsedTable,
  getLibraryStructureRepair,
  reviewLibraryParsedFigure,
  ApiRequestError,
  type DocumentWorkspaceReviewQueue,
  type DocumentWorkspaceSearchUnits,
  type LibraryDocumentWorkspaceSummary,
  type LibraryFile,
  type LibraryParsedContentItem,
  type LibraryParsedFigure,
  type LibraryParsedTable,
  type LibraryStructureRepair,
} from "@/lib/api";

import "./document-workspace.css";

const SourcePdfCanvas = lazy(() =>
  import("@/components/document-distillation/SourcePdfCanvas").then((module) => ({
    default: module.SourcePdfCanvas,
  })),
);

type WorkspaceMode = "read" | "review" | "search-units";

function useObjectUrl(loader: (() => Promise<Blob>) | null): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    let currentUrl: string | null = null;
    setUrl(null);
    if (!loader) return;
    void loader()
      .then((blob) => {
        if (cancelled) return;
        currentUrl = URL.createObjectURL(blob);
        setUrl(currentUrl);
      })
      .catch(() => setUrl(null));
    return () => {
      cancelled = true;
      if (currentUrl) URL.revokeObjectURL(currentUrl);
    };
  }, [loader]);
  return url;
}

function itemTitle(item: LibraryParsedContentItem): string {
  return item.caption?.filter(Boolean).join(" · ")
    || item.text?.split(/\n/)[0]
    || (item.kind === "table" ? "未命名表格" : item.figure_kind === "flowchart" ? "未命名流程图" : "图形对象");
}

function statusFor(item: LibraryParsedContentItem): { label: string; tone: "ok" | "warn" | "muted" } | null {
  if (item.kind === "table") {
    return item.matrix_status === "matrix_safe"
      ? { label: "已核对", tone: "ok" }
      : { label: "表格待复核", tone: "warn" };
  }
  if (item.kind === "figure") {
    if (item.figure_kind !== "flowchart" || item.graph_extraction_status === "unsupported") {
      return { label: "暂不支持结构问答", tone: "muted" };
    }
    return item.qa_eligible
      ? { label: "已核对", tone: "ok" }
      : { label: "流程图待复核", tone: "warn" };
  }
  return null;
}

function tableRepairErrorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    const detail = error.raw_detail && typeof error.raw_detail === "object"
      ? error.raw_detail as Record<string, unknown>
      : null;
    const location = detail?.location && typeof detail.location === "object"
      ? detail.location as Record<string, unknown>
      : null;
    if (error.error_code === "source_text_not_verified") {
      const row = typeof location?.row === "number" ? `第 ${location.row} 行` : "";
      const column = typeof location?.column === "number" ? `第 ${location.column} 列` : "";
      return `原页证据校验未通过${row || column ? `（${row}${column}）` : ""}，未生成新版本。`;
    }
    if (error.error_code === "parsed_content_version_changed") {
      return "文档解析版本已变化，请刷新页面后重新修改。";
    }
    if (error.error_code === "document_ingest_in_progress") {
      return "这份文档正在生成另一个版本，请等待完成后再试。";
    }
    if (error.error_code === "STRUCTURE_REPAIR_FORBIDDEN") {
      return "当前账号不是文档所有者，不能生成新版本。";
    }
  }
  return error instanceof Error ? error.message : "生成新解析版本失败";
}

function TableObject({ fileId, item, onSource }: { fileId: string; item: LibraryParsedContentItem; onSource: () => void }) {
  const [table, setTable] = useState<LibraryParsedTable | null>(null);
  useEffect(() => {
    let cancelled = false;
    void getLibraryParsedTable(fileId, item.id)
      .then((value) => { if (!cancelled) setTable(value); })
      .catch(() => { if (!cancelled) setTable(null); });
    return () => { cancelled = true; };
  }, [fileId, item.id]);
  const rows = useMemo(() => {
    const slots = table?.slot_map || [];
    const byRow = new Map<number, typeof slots>();
    slots.forEach((slot) => byRow.set(slot.row_index, [...(byRow.get(slot.row_index) || []), slot]));
    return [...byRow.entries()].sort(([a], [b]) => a - b).map(([, row]) => row.sort((a, b) => a.column_index - b.column_index));
  }, [table]);
  const status = statusFor(item);
  return (
    <section className="dw-structure-object" data-testid={`document-workspace-table-${item.id}`}>
      <div className="dw-object-heading">
        <h3>{itemTitle(item)}</h3>
        {status ? <button className={`dw-status dw-status-${status.tone}`} onClick={onSource}><CheckCircle2 />{status.label}<span>第 {item.page_no ?? "?"} 页</span></button> : null}
      </div>
      {rows.length ? (
        <div className="dw-table-wrap">
          <table>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell) => (
                    <td key={cell.slot_id} className={cell.cell_value_state === "parse_unknown" ? "dw-cell-unknown" : ""}>
                      {cell.text || (cell.slot_kind === "merged_inherited" ? "↳" : "—")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className="dw-object-loading">正在还原表格结构…</div>}
      {item.footnote?.length ? <p className="dw-note">注：{item.footnote.join("；")}</p> : null}
    </section>
  );
}

function FigureObject({ fileId, item, onSource }: { fileId: string; item: LibraryParsedContentItem; onSource: () => void }) {
  const loader = useCallback(() => fetchLibraryParsedFigureAsset(fileId, item.id), [fileId, item.id]);
  const imageUrl = useObjectUrl(loader);
  const status = statusFor(item);
  return (
    <section className="dw-structure-object dw-figure-object">
      <div className="dw-object-heading">
        <h3>{itemTitle(item)}</h3>
        {status ? <button className={`dw-status dw-status-${status.tone}`} onClick={onSource}><AlertCircle />{status.label}<span>第 {item.page_no ?? "?"} 页</span></button> : null}
      </div>
      {imageUrl ? <img src={imageUrl} alt={itemTitle(item)} /> : <div className="dw-object-loading">正在载入原图…</div>}
      {item.figure_kind !== "flowchart" || item.graph_extraction_status === "unsupported" ? (
        <p className="dw-capability-note">该图目前保留原图和来源定位，不生成可能失真的结构或检索描述。</p>
      ) : null}
    </section>
  );
}

function SourceDrawer({ fileId, item, onClose }: { fileId: string; item: LibraryParsedContentItem; onClose: () => void }) {
  const pdfLoader = useCallback(() => fetchLibraryFileBlob(fileId, { inline: true }), [fileId]);
  const pdfUrl = useObjectUrl(pdfLoader);
  return (
    <aside className="dw-source-drawer" aria-label="证据来源" data-testid="document-workspace-source-drawer">
      <div className="dw-source-title"><h2>证据来源</h2><button onClick={onClose} aria-label="关闭证据来源"><X /></button></div>
      <p>第 {item.page_no ?? "?"} 页 · <button onClick={() => pdfUrl && window.open(`${pdfUrl}#page=${item.page_no || 1}`, "_blank")}>查看原页</button></p>
      <div className="dw-source-preview">
        {pdfUrl ? (
          <Suspense fallback={<div>正在渲染原页…</div>}>
            <SourcePdfCanvas
              url={pdfUrl}
              pageNumber={item.page_no || 1}
              fitHeight={330}
              zoom={1}
              title={`第 ${item.page_no || 1} 页原始页面`}
              onLoadSuccess={() => undefined}
              onLoadError={(error) => toast.error(error.message || "原页载入失败")}
            />
          </Suspense>
        ) : <div>正在载入原页…</div>}
      </div>
      <h3>检索描述</h3>
      <p className="dw-search-description">{item.text || item.caption?.join("；") || "该对象通过结构化自然语言检索，返回时仍使用原始证据。"}</p>
      <details><summary>结构原文</summary><pre>{item.structure_html || "结构原文仅在对象已通过核对时提供。"}</pre></details>
      <div className="dw-source-actions"><Button variant="outline">结构原文</Button><Button onClick={() => pdfUrl && window.open(`${pdfUrl}#page=${item.page_no || 1}`, "_blank")}><ExternalLink />定位到原文</Button></div>
    </aside>
  );
}

function ReadingWorkspace({
  fileId,
  summary,
  items,
  pageNo,
  query,
  loading,
  onPage,
  onSource,
  onMode,
}: {
  fileId: string;
  summary: LibraryDocumentWorkspaceSummary;
  items: LibraryParsedContentItem[];
  pageNo: number;
  query: string;
  loading: boolean;
  onPage: (page: number) => void;
  onSource: (item: LibraryParsedContentItem) => void;
  onMode: (mode: WorkspaceMode) => void;
}) {
  const outline = summary.outline;
  return (
    <div className="dw-reading-shell">
      <aside className="dw-outline" aria-label="文档目录">
        <div className="dw-mode-tabs">
          <button className="active">阅读</button>
          {summary.capabilities.can_review ? <button onClick={() => onMode("review")}>待复核 {summary.review_count ? <b>{summary.review_count}</b> : null}</button> : null}
        </div>
        <nav>
          {outline.map((node) => (
            <button
              key={node.id}
              className={pageNo >= (node.page_start || 0) && pageNo <= (node.page_end || Number.MAX_SAFE_INTEGER) ? "active" : ""}
              style={{ paddingLeft: `${18 + Math.min(3, Math.max(0, Number(node.level || 1) - 1)) * 18}px` }}
              onClick={() => node.page_start && onPage(node.page_start)}
            >
              {node.level === 1 ? <ChevronDown /> : null}<span>{node.label}</span>
            </button>
          ))}
        </nav>
      </aside>
      <main className="dw-reader">
        <div className="dw-reader-toolbar">
          <span>{outline.find((node) => pageNo >= (node.page_start || 0) && pageNo <= (node.page_end || Number.MAX_SAFE_INTEGER))?.label || `第 ${pageNo} 页`}</span>
          <div><button disabled={pageNo <= 1} onClick={() => onPage(pageNo - 1)}><ChevronLeft /></button><strong>{pageNo}</strong><span>/ {summary.page_count}</span><button disabled={pageNo >= summary.page_count} onClick={() => onPage(pageNo + 1)}><ChevronRight /></button></div>
        </div>
        <article className={`dw-document-flow${loading ? " is-loading" : ""}`}>
          {items.map((item) => {
            if (item.kind === "text") {
              const text = item.text || "";
              const isHeading = item.role_hint === "heading" || /^\d+(?:\.\d+)*\s/.test(text);
              return isHeading
                ? <h2 key={item.id} className={query && text.includes(query) ? "dw-match" : ""}>{text}</h2>
                : <p key={item.id} className={query && text.includes(query) ? "dw-match" : ""}>{text}</p>;
            }
            if (item.kind === "table") return <TableObject key={item.id} fileId={fileId} item={item} onSource={() => onSource(item)} />;
            return <FigureObject key={item.id} fileId={fileId} item={item} onSource={() => onSource(item)} />;
          })}
          {!loading && !items.length ? <div className="dw-empty">本页没有可显示的正文或结构对象。</div> : null}
        </article>
        <div className="dw-page-slider"><input aria-label="页码" type="range" min={1} max={Math.max(1, summary.page_count)} value={pageNo} onChange={(event) => onPage(Number(event.target.value))} /><span>第 {pageNo} 页，共 {summary.page_count} 页</span></div>
      </main>
    </div>
  );
}

function editableTableMatrix(table: LibraryParsedTable | null): string[][] | null {
  const rowCount = Number(table?.row_count || 0);
  const columnCount = Number(table?.column_count || 0);
  if (rowCount < 2 || columnCount < 2) return null;
  const slots = table?.slot_map || [];
  if (slots.length !== rowCount * columnCount) return null;
  const matrix = Array.from({ length: rowCount }, () => Array.from({ length: columnCount }, () => ""));
  const covered = new Set<string>();
  for (const slot of slots) {
    const row = Number(slot.row_index) - 1;
    const column = Number(slot.column_index) - 1;
    if (row < 0 || row >= rowCount || column < 0 || column >= columnCount) return null;
    const key = `${row}:${column}`;
    if (covered.has(key)) return null;
    covered.add(key);
    matrix[row][column] = slot.slot_kind === "merged_inherited" ? TABLE_INHERIT_MARKER : slot.text || "";
  }
  return covered.size === rowCount * columnCount ? matrix : null;
}

function ReviewWorkspace({ fileId, summary, queue, searchUnits, onMode, onRepaired }: { fileId: string; summary: LibraryDocumentWorkspaceSummary; queue: DocumentWorkspaceReviewQueue; searchUnits: DocumentWorkspaceSearchUnits | null; onMode: (mode: WorkspaceMode) => void; onRepaired: () => void }) {
  const [selectedId, setSelectedId] = useState(queue.items[0]?.object_id || "");
  const selected = queue.items.find((item) => item.object_id === selectedId) || queue.items[0];
  const [table, setTable] = useState<LibraryParsedTable | null>(null);
  const [figure, setFigure] = useState<LibraryParsedFigure | null>(null);
  const [busy, setBusy] = useState(false);
  const [resultTab, setResultTab] = useState<"preview" | "source">("preview");
  const [editorFile, setEditorFile] = useState<LibraryFile | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingTable, setEditingTable] = useState(false);
  const [editCaption, setEditCaption] = useState("");
  const [editMatrix, setEditMatrix] = useState<string[][]>(() => createEmptyTableMatrix());
  const [editFootnote, setEditFootnote] = useState("");
  const [repair, setRepair] = useState<LibraryStructureRepair | null>(null);
  const [repairError, setRepairError] = useState<string | null>(null);
  const pollGeneration = useRef(0);
  const pdfLoader = useCallback(() => fetchLibraryFileBlob(fileId, { inline: true }), [fileId]);
  const pdfUrl = useObjectUrl(pdfLoader);
  useEffect(() => {
    pollGeneration.current += 1;
    setEditingTable(false);
    setRepair(null);
    setRepairError(null);
    setTable(null); setFigure(null);
    if (!selected) return;
    if (selected.kind === "table") void getLibraryParsedTable(fileId, selected.object_id).then(setTable).catch(() => setTable(null));
    if (selected.kind === "figure") void getLibraryParsedFigure(fileId, selected.object_id).then(setFigure).catch(() => setFigure(null));
  }, [fileId, selected?.kind, selected?.object_id]);
  useEffect(() => () => { pollGeneration.current += 1; }, []);
  const rows = useMemo(() => {
    const grouped = new Map<number, NonNullable<LibraryParsedTable["slot_map"]>>();
    (table?.slot_map || []).forEach((slot) => grouped.set(slot.row_index, [...(grouped.get(slot.row_index) || []), slot]));
    return [...grouped.values()].map((row) => row.sort((a, b) => a.column_index - b.column_index));
  }, [table]);
  const matchedUnits = useMemo(
    () => selected
      ? (searchUnits?.items || []).filter((unit) => unit.object_ids.includes(selected.object_id))
      : [],
    [searchUnits, selected],
  );
  const retrievalDescription = matchedUnits.map((unit) => unit.search_text).join("\n\n");
  const unknownCellCount = (table?.slot_map || []).filter((cell) => cell.cell_value_state === "parse_unknown").length;
  const structureVerified = selected?.kind === "table"
    ? table?.matrix_status === "matrix_safe"
    : Boolean(figure?.qa_eligible);
  const structureActionBlockedMessage = summary.capabilities.modify_structure_block_reason === "owner_required"
    ? "当前账号不是这份文档的所有者，只能查看复核结果；请使用文档所有者账号操作。"
    : summary.capabilities.modify_structure_block_reason === "admin_required"
      ? "只有文档所有者中的管理员可以修改结构并生成新版本。"
      : null;
  const matrixValidation = useMemo(() => validateTableMatrix(editMatrix), [editMatrix]);
  const footerError = repairError || (editingTable ? matrixValidation.error : null);
  const beginTableEdit = () => {
    if (!selected || selected.kind !== "table" || !table) {
      toast.error("表格结构仍在加载，请稍后重试。");
      return;
    }
    if (!summary.capabilities.can_modify_structure) {
      toast.error(structureActionBlockedMessage || "你没有修改该文档结构的权限。");
      return;
    }
    if (!table.parse_run_id || !table.document_ir_hash || !table.table_source_identity_hash) {
      toast.error("当前表格缺少可验证的版本标识，无法安全生成新版本。");
      return;
    }
    const matrix = editableTableMatrix(table);
    if (!matrix) {
      toast.error("当前表格没有完整的行列槽位，无法安全预填；原结构保持不变。");
      return;
    }
    setEditCaption((table.caption || []).join("\n"));
    setEditMatrix(matrix);
    setEditFootnote((table.footnote || []).join("\n"));
    setRepair(null);
    setRepairError(null);
    setEditingTable(true);
  };
  const submitTableEdit = async () => {
    if (!selected || selected.kind !== "table" || !table || matrixValidation.error || busy) return;
    if (!table.parse_run_id || !table.document_ir_hash || !table.table_source_identity_hash) {
      setRepairError("当前表格缺少可验证的版本标识，请刷新后重试。");
      return;
    }
    if (!window.confirm("将基于当前核对内容生成新的解析和检索版本。原 PDF、MinerU 原始结果和旧版本不会被修改，是否继续？")) return;
    const generation = ++pollGeneration.current;
    setBusy(true);
    setRepairError(null);
    try {
      let current = await createLibraryExistingTableStructureRepair(fileId, selected.object_id, {
        expected_parse_run_id: table.parse_run_id,
        expected_document_ir_hash: table.document_ir_hash,
        expected_table_source_identity_hash: table.table_source_identity_hash,
        caption: normalizeRepairList(editCaption),
        matrix: normalizeRepairMatrix(editMatrix),
        footnote: normalizeRepairList(editFootnote),
      });
      setRepair(current);
      for (let attempt = 0; attempt < 120 && ["queued", "running"].includes(current.status); attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        if (pollGeneration.current !== generation) return;
        current = await getLibraryStructureRepair(fileId, current.repair_id);
        setRepair(current);
      }
      if (pollGeneration.current !== generation) return;
      if (current.status === "active") {
        toast.success("新解析版本已激活，表格结构和检索内容已更新。");
        setEditingTable(false);
        onRepaired();
      } else if (["failed", "stale", "blocked"].includes(current.status)) {
        setRepairError(current.failure_code ? `生成新版本失败：${current.failure_code}` : "新版本未通过校验，旧版本仍保持活动。");
      } else {
        setRepairError("处理仍在继续，请稍后刷新查看状态。");
      }
    } catch (error) {
      const message = tableRepairErrorMessage(error);
      setRepairError(message);
      toast.error(message);
    } finally { setBusy(false); }
  };
  const confirm = async () => {
    if (selected?.kind === "table") {
      beginTableEdit();
      return;
    }
    if (!selected || selected.kind !== "figure" || !figure?.graph_hash || selected.figure_kind !== "flowchart") {
      await openEditor();
      return;
    }
    if (!summary.capabilities.can_modify_structure) {
      toast.error("你可以查看复核状态，但没有修改该文档结构的权限。");
      return;
    }
    setBusy(true);
    try {
      await reviewLibraryParsedFigure(fileId, selected.object_id, {
        expected_parse_run_id: queue.parse_run_id,
        expected_graph_hash: figure.graph_hash,
        decision: "accepted",
      });
      toast.success("结构已核对，新的检索投影将按活动版本生成。");
      onMode("read");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "核对失败");
    } finally { setBusy(false); }
  };
  const openEditor = async () => {
    if (!selected?.editable || !summary.capabilities.can_modify_structure) {
      toast.error("该对象当前不可编辑，或你没有修改该文档结构的权限。");
      return;
    }
    if (selected.kind === "table") {
      beginTableEdit();
      return;
    }
    try {
      const file = editorFile || await getLibraryFile(fileId);
      setEditorFile(file);
      setEditorOpen(true);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "结构编辑器不可用");
    }
  };
  return (
    <div className="dw-review-shell" data-testid="document-workspace-review">
      <aside className="dw-review-queue">
        <h2>待复核 <span>{queue.total}</span></h2>
        {queue.items.map((item) => (
          <button key={item.object_id} disabled={busy} className={selected?.object_id === item.object_id ? "active" : ""} onClick={() => setSelectedId(item.object_id)}>
            {item.kind === "table" ? <Table2 /> : item.figure_kind === "flowchart" ? <Workflow /> : <FileImage />}
            <span><strong>{item.caption.join(" ") || (item.kind === "table" ? "表格" : "图形")}</strong><small>第 {item.page_no ?? "?"} 页 · {item.reason}</small></span>
            <ChevronRight />
          </button>
        ))}
        {!queue.items.length ? <div className="dw-empty">当前没有需要处理的结构对象。</div> : null}
      </aside>
      <section className="dw-review-source">
        <header>原始页面 <span>第 {selected?.page_no ?? "?"} 页</span></header>
        <div className="dw-review-pdf-surface">
          {pdfUrl && selected ? (
            <Suspense fallback={<div className="dw-object-loading">正在渲染原始页面…</div>}>
              <SourcePdfCanvas
                url={pdfUrl}
                pageNumber={selected.page_no || 1}
                fitHeight={620}
                zoom={1}
                title={`第 ${selected.page_no || 1} 页原始页面`}
                onLoadSuccess={() => undefined}
                onLoadError={(error) => toast.error(error.message || "原始页面载入失败")}
              />
            </Suspense>
          ) : <div className="dw-object-loading">正在载入原始页面…</div>}
        </div>
      </section>
      <section className="dw-review-result">
        <header><button className={resultTab === "preview" ? "active" : ""} onClick={() => setResultTab("preview")}>预览</button><button className={resultTab === "source" ? "active" : ""} onClick={() => setResultTab("source")}>结构原文</button></header>
        <div className="dw-review-result-body">
          <h2>{selected?.caption.join(" ") || (selected?.kind === "table" ? "表格结构" : "图形结构")}</h2>
          {resultTab === "preview" && selected?.kind === "table" && editingTable ? <div className="dw-inline-table-editor"><label>表题（可选，每行一项）<textarea value={editCaption} onChange={(event) => setEditCaption(event.target.value)} rows={2} /></label><DocumentTableMatrixEditor matrix={editMatrix} onChange={(next) => { setEditMatrix(next); setRepairError(null); }} />{matrixValidation.error ? <p className="dw-inline-error">{matrixValidation.error}</p> : null}<label>表下注释（可选，每行一项）<textarea value={editFootnote} onChange={(event) => setEditFootnote(event.target.value)} rows={3} /></label>{repair ? <p className="dw-inline-status">状态：{repair.status} · {repair.last_completed_stage || "等待处理"}</p> : null}{repairError ? <p className="dw-inline-error">{repairError}</p> : null}</div> : null}
          {resultTab === "preview" && selected?.kind === "table" && !editingTable && rows.length ? <div className="dw-table-wrap"><table><tbody>{rows.map((row, index) => <tr key={index}>{row.map((cell) => <td key={cell.slot_id}>{cell.text || "—"}</td>)}</tr>)}</tbody></table></div> : null}
          {resultTab === "preview" && selected?.kind === "figure" ? <div className="dw-flow-summary"><Workflow /><p>{figure?.natural_language_paths?.join("；") || "该图尚未形成可核对的完整路径。"}</p></div> : null}
          {resultTab === "source" ? <pre className="dw-structure-source">{selected?.kind === "table" ? table?.structure_html || "尚无安全的 HTML 结构原文。" : figure?.structure_mermaid || "尚无已核对的 Mermaid 结构原文。"}</pre> : null}
          <div className={`dw-validation-strip ${structureVerified ? "is-verified" : "is-pending"}`}>
            <span>{structureVerified ? <Check /> : <AlertCircle />}{table ? `${table.row_count || rows.length} 行 ${table.column_count || rows[0]?.length || 0} 列 · ${structureVerified ? "结构已核对" : "待对照原页"}` : structureVerified ? "流程路径已核对" : "流程路径待核对"}</span>
            <span>{unknownCellCount === 0 && structureVerified ? <Check /> : <AlertCircle />}{table ? unknownCellCount ? `${unknownCellCount} 个单元格未解析` : structureVerified ? "数值与单位已核对" : "数值与单位待核对" : "节点与箭头待核对"}</span>
            <span>{matchedUnits.length ? <Check /> : <AlertCircle />}{matchedUnits.length ? `已生成 ${matchedUnits.length} 个检索单元` : "尚未生成检索单元"}</span>
          </div>
          <h3>用于检索的描述 <small>由结构自动生成</small></h3>
          <div className="dw-generated-description">{retrievalDescription || "该对象尚未生成可用的自然语言检索单元。完成核对并生成新版本后再进入检索。"}</div>
        </div>
        <footer>
          <span className={footerError ? "is-error" : structureActionBlockedMessage ? "is-blocked" : undefined} role={footerError ? "alert" : undefined}>
            {busy ? <Loader2 className="animate-spin" /> : footerError ? <AlertCircle /> : structureActionBlockedMessage ? <AlertCircle /> : structureVerified ? <CheckCircle2 /> : <AlertCircle />}
            {busy ? "正在校验并生成新版本，请勿关闭页面…" : footerError || structureActionBlockedMessage || (structureVerified ? "当前结构已通过核对" : "当前对象仍需人工对照原页")}
          </span>
          <Button variant="outline" disabled={busy} onClick={() => editingTable ? setEditingTable(false) : toast.info("已保留在待复核队列中")}>{editingTable ? "取消编辑" : "稍后处理"}</Button>
          {editingTable ? <Button disabled={Boolean(matrixValidation.error) || busy} onClick={() => void submitTableEdit()}>{busy ? <Loader2 className="animate-spin" /> : null}{busy ? "正在生成新版本…" : "确认修改并生成新版本"}</Button> : <>
          <Button
            variant="outline"
            disabled={busy || !selected?.editable}
            aria-disabled={!summary.capabilities.can_modify_structure}
            title={structureActionBlockedMessage || undefined}
            onClick={() => void openEditor()}
          >编辑结构</Button>
          <Button
            disabled={busy || !selected}
            aria-disabled={!summary.capabilities.can_modify_structure}
            title={structureActionBlockedMessage || undefined}
            onClick={() => void confirm()}
          >{busy ? "正在确认…" : selected?.kind === "figure" && selected.figure_kind === "flowchart" ? "确认正确" : "编辑并生成新版本"}</Button>
          </>}
        </footer>
      </section>
      {editorFile ? <DocumentParsedContentDrawer open={editorOpen} onOpenChange={setEditorOpen} file={editorFile} /> : null}
    </div>
  );
}

function SearchUnitsWorkspace({ data, onMode }: { data: DocumentWorkspaceSearchUnits | null; onMode: (mode: WorkspaceMode) => void }) {
  return <div className="dw-search-units"><div className="dw-search-unit-head"><div><h2>检索单元</h2><p>系统搜索这份自然语言描述，命中后返回其下方的精确原文证据。</p></div><Button variant="outline" onClick={() => onMode("read")}>返回阅读</Button></div>{data?.items.map((unit) => <article key={unit.search_unit_id}><div><span>{unit.unit_kind}</span><span>第 {unit.page_start ?? "?"}–{unit.page_end ?? "?"} 页</span><span>{unit.member_count} 条证据</span></div><p>{unit.search_text}</p><details><summary>查看返回的原文证据</summary>{unit.members.map((member) => <blockquote key={member.chunk_id}>第 {member.page_no ?? "?"} 页 · {member.evidence_preview}</blockquote>)}</details></article>)}{data && !data.items.length ? <div className="dw-empty">当前活动投影尚未生成检索单元，请执行受控重建。</div> : null}</div>;
}

export function DocumentWorkspace({ fileId }: { fileId: string }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const requestedMode = searchParams.get("mode");
  const [mode, setModeState] = useState<WorkspaceMode>(requestedMode === "review" ? "review" : requestedMode === "search-units" ? "search-units" : "read");
  const [summary, setSummary] = useState<LibraryDocumentWorkspaceSummary | null>(null);
  const [pageNo, setPageNo] = useState(1);
  const [items, setItems] = useState<LibraryParsedContentItem[]>([]);
  const [queue, setQueue] = useState<DocumentWorkspaceReviewQueue | null>(null);
  const [searchUnits, setSearchUnits] = useState<DocumentWorkspaceSearchUnits | null>(null);
  const [sourceItem, setSourceItem] = useState<LibraryParsedContentItem | null>(null);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const screenRef = useRef<HTMLDivElement>(null);
  const isAdmin = user?.role === "admin";

  const setMode = useCallback((next: WorkspaceMode) => {
    if (next !== "read" && !isAdmin) return;
    setModeState(next);
    const params = new URLSearchParams(searchParams.toString());
    if (next === "read") params.delete("mode"); else params.set("mode", next);
    router.replace(`/library/files/${encodeURIComponent(fileId)}/document${params.size ? `?${params}` : ""}`);
  }, [fileId, isAdmin, router, searchParams]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    void getDocumentWorkspaceSummary(fileId)
      .then((value) => {
        if (cancelled) return;
        setSummary(value);
        setPageNo(value.pages[0] || 1);
      })
      .catch((error) => toast.error(error instanceof Error ? error.message : "文档工作台不可用"))
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [fileId, refreshVersion]);

  useEffect(() => {
    if (!summary || mode !== "read") return;
    let cancelled = false;
    setLoading(true);
    void getLibraryParsedContent(fileId, { pageNo, limit: 500 })
      .then((page) => { if (!cancelled) setItems(page.items); })
      .catch((error) => toast.error(error instanceof Error ? error.message : "页面载入失败"))
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [fileId, mode, pageNo, summary]);

  useEffect(() => {
    if (!isAdmin || mode !== "review") return;
    void Promise.all([
      getDocumentWorkspaceReviewQueue(fileId),
      getDocumentWorkspaceSearchUnits(fileId),
    ]).then(([nextQueue, nextUnits]) => {
      setQueue(nextQueue);
      setSearchUnits(nextUnits);
    }).catch((error) => toast.error(error instanceof Error ? error.message : "待复核队列不可用"));
  }, [fileId, isAdmin, mode, refreshVersion]);
  useEffect(() => {
    if (!isAdmin || mode !== "search-units") return;
    void getDocumentWorkspaceSearchUnits(fileId).then(setSearchUnits).catch((error) => toast.error(error instanceof Error ? error.message : "检索单元不可用"));
  }, [fileId, isAdmin, mode]);

  useEffect(() => {
    setSourceItem(null);
    screenRef.current?.scrollTo({ top: 0, left: 0 });
  }, [mode]);

  useEffect(() => {
    if (user && !isAdmin && mode !== "read") {
      setModeState("read");
      router.replace(`/library/files/${encodeURIComponent(fileId)}/document`);
    }
  }, [fileId, isAdmin, mode, router, user]);

  if (!summary) return <div className="dw-screen dw-loading"><FileText /><p>{loading ? "正在打开文档工作台…" : "文档工作台不可用"}</p></div>;
  return (
    <div ref={screenRef} className="dw-screen" data-testid="document-workspace">
      <header className="dw-topbar">
        <button onClick={() => router.push(`/library?file_id=${encodeURIComponent(fileId)}`)} aria-label="返回资料库"><ArrowLeft /></button>
        <div className="dw-document-title"><strong>{summary.title}</strong><span>{summary.page_count} 页 · {summary.state === "ready" ? "已发布" : "可阅读"}</span></div>
        <label className="dw-search"><Search /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索当前页面内容" /></label>
        {isAdmin ? <button onClick={() => setMode(mode === "review" ? "read" : "review")}><ListTree /><span>{mode === "review" ? "返回阅读" : "待复核"}</span></button> : <button><ListTree /><span>目录</span></button>}
        {isAdmin ? <button onClick={() => setMode("search-units")} aria-label="查看检索单元"><MoreVertical /></button> : null}
      </header>
      {mode === "read" ? <ReadingWorkspace fileId={fileId} summary={summary} items={items} pageNo={pageNo} query={query} loading={loading} onPage={(page) => setPageNo(Math.max(1, Math.min(summary.page_count || 1, page)))} onSource={setSourceItem} onMode={setMode} /> : null}
      {mode === "review" && queue ? <ReviewWorkspace fileId={fileId} summary={summary} queue={queue} searchUnits={searchUnits} onMode={setMode} onRepaired={() => setRefreshVersion((value) => value + 1)} /> : null}
      {mode === "search-units" ? <SearchUnitsWorkspace data={searchUnits} onMode={setMode} /> : null}
      {sourceItem ? <SourceDrawer fileId={fileId} item={sourceItem} onClose={() => setSourceItem(null)} /> : null}
    </div>
  );
}
