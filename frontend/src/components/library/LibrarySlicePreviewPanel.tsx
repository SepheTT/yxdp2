"use client";

/**
 * 窄屏/宽屏共用的「切片预览」面板（用户口径 2026-09-30）。
 *
 * 本轮（同日）三条口径：
 *   1. "原文要做『左 PDF + 右切片』双栏 + 双向联动" —— 左栏渲染原 PDF（react-pdf，一页一页），
 *      页面上按切片的 bbox 画高亮框；点右栏切片 → 左栏翻到那一页并高亮它的框；
 *      点左栏页面 → 命中哪个切片的框，右栏就选中哪条并滚到可见处。
 *      bbox 的坐标空间是 `mineru_normalized_1000`（0..1000，按页归一化），
 *      所以换算成百分比就是 v/10，不依赖渲染尺寸；其它空间（如 crop_normalized_1000）
 *      不能直接落在整页上，就不画框、只翻页。
 *   2. "详情要照『按单元 + 矩阵表』重做" —— 详情页签按解析单元逐条列：类型（正文/表格/图/
 *      页眉页脚）+ 页码 + 内容（表格渲染成真矩阵表）+ 每条一个「元数据」按钮展开技术字段。
 *   3. "面板形态：保持『整屏遮罩弹窗』" —— 仍是模态 Sheet（点遮罩/×/Esc 关闭，带退场动画）。
 *
 * 数据：`getLibraryParsedContent(file_id)` 取当前活动版本的解析单元；表格矩阵按需
 * `getLibraryParsedTable(file_id, table_id)`；原件按需 `fetchLibraryFileBlob(file_id)`。
 */

import { memo, useCallback, useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  FileText,
  Info,
  Loader2,
  Minus,
  Plus,
  X,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Switch } from "@/components/ui/switch";
import { FileFormatIcon } from "@/components/library/file-format-icon";
import { DocumentKnowledgePrimaryChip } from "@/components/library/document-knowledge-chip";
import type { LibraryDocumentKnowledgeCell } from "@/lib/library-document-knowledge-column";
import { visualTableSuggestionPrefill, rawOcrTableDraftPrefill, structureCandidateOriginalText, TableStructureRepairSheet, FigureItem } from "@/components/library/DocumentParsedContentDrawer";
import { TABLE_INHERIT_MARKER } from "@/components/library/document-table-matrix-editor";
import { availabilityBadge } from "@/lib/document-availability";
import { useAuth } from "@/lib/auth-context";
import {
  fetchLibraryFileBlob,
  fetchLibraryParsedFigureAsset,
  getLibraryParsedContent,
  getLibraryParsedFigure,
  getLibraryParsedTable,
} from "@/lib/api";
import type {
  LibraryFile,
  LibraryParsedContentItem,
  LibraryParsedContentPage,
  LibraryParsedFigure,
  LibraryParsedTable,
} from "@/lib/api";

/**
 * react-pdf / pdfjs-dist **不能静态 import**：pdfjs 在模块求值时就摸 `DOMMatrix`，
 * 而客户端组件在 App Router 下也会被服务端求值一次 —— 结果是 `/library` 直接 500
 * （本地实测：`ReferenceError: DOMMatrix is not defined`，堆栈指到本文件）。
 * 所以这里改成"进了浏览器再动态加载"：SSR 阶段这个模块根本不会被求值。
 * 参考仓库里已有的做法：`SourcePdfCanvas` 由 `DocumentSourceWorkspace` 用 lazy() 挂载。
 */
type PdfLib = typeof import("react-pdf");

/** 每批取的切片条数（与「查看解析内容」同一个接口，同样按 cursor 翻页）。 */
const SLICE_PAGE_SIZE = 50;
/** 上限：一页的单元数不会超过它。 */
const PAGE_UNIT_LIMIT = 100;
/** 表格矩阵一次取几张（并发上限：后端每取一张都要过一遍文档 IR）。 */
const TABLE_FETCH_CONCURRENCY = 4;
/** 切片类型 → PDF 高亮框配色（照抄曜智云 `PdfSyncViewer.tsx` 的 KIND_STYLES：
 *  文本蓝 / 表格绿 / 图形橙，一眼能分出"这框是什么东西"）。 */
const KIND_BORDER: Record<string, { idle: string; active: string }> = {
  text: { idle: "border-[#7FA9EE]/60 bg-[#7FA9EE]/10", active: "border-[#2F6FE4] bg-[#2F6FE4]/20" },
  table: { idle: "border-[#5FBF9B]/70 bg-[#5FBF9B]/10", active: "border-[#12996B] bg-[#12996B]/20" },
  figure: { idle: "border-[#E8A33D]/70 bg-[#E8A33D]/10", active: "border-[#D97706] bg-[#D97706]/20" },
};

/**
 * 右栏行的高亮配色，**和左栏框一一对应**。
 *
 * 用户口径（2026-09-30）："高亮颜色统一一下吧，我看左边的表格呀、图片的颜色都不是蓝色，
 * 那右侧是不是也应该对应一下" —— 所以右栏的类型标签（正文/表格/图）和选中/悬停底色都按
 * 同一套色走：正文蓝 `#2F6FE4`、表格绿 `#12996B`、图形橙 `#D97706`，
 * 左边框（inset shadow，不加边框宽度、不引起位移）也用同色，扫一眼就知道两边说的是同一条。
 */
const KIND_ROW: Record<string, { chip: string; highlight: string; active: string; accent: string }> = {
  text: {
    chip: "bg-[#EEF4FF] text-[#2F6FE4]",
    highlight: "bg-[#EAF2FF]",
    active: "bg-[#F1F6FF]",
    accent: "shadow-[inset_3px_0_0_#2F6FE4]",
  },
  table: {
    chip: "bg-[#E3F5EE] text-[#0F7A56]",
    highlight: "bg-[#E6F6F0]",
    active: "bg-[#F0FAF6]",
    accent: "shadow-[inset_3px_0_0_#12996B]",
  },
  figure: {
    chip: "bg-[#FDF0DC] text-[#B45309]",
    highlight: "bg-[#FDF0DC]",
    active: "bg-[#FEF6E9]",
    accent: "shadow-[inset_3px_0_0_#D97706]",
  },
};

/**
 * 简单节流：第一次立刻执行，之后的请求按最小间隔合并（尾部一定补一次最新的）。
 *
 * 用户口径（2026-09-30）："右侧快速滚动，左侧会发现颤抖" —— 快速扫列表/滚 PDF 时，
 * 每经过一条都会请求"把另一边带过去"，如果没有节流，平滑滚动会被反复打断重启，
 * 结果就是原地抖。用节流把它们合并成"隔一小段时间滚到最新目标"。
 */
function createThrottle(minGapMs: number) {
  let last = 0;
  let timer: number | null = null;
  let pending: (() => void) | null = null;
  const run = () => {
    timer = null;
    last = Date.now();
    const fn = pending;
    pending = null;
    fn?.();
  };
  return {
    schedule(fn: () => void) {
      pending = fn;
      const gap = Date.now() - last;
      if (timer != null) return;
      if (gap >= minGapMs) run();
      else timer = window.setTimeout(run, minGapMs - gap);
    },
    cancel() {
      if (timer != null) window.clearTimeout(timer);
      timer = null;
      pending = null;
    },
  };
}
const ZOOM_STEPS = [0.6, 0.8, 1, 1.25, 1.5, 2] as const;

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes)) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** 参考稿写的是 `2026-09-17 23:00`（短横线），所以不用 toLocaleString 的斜杠格式。 */
function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return "-";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** 单元类型的中文标签（正文 / 表格 / 图 / 页眉页脚 / 页码）。 */
function unitKindLabel(item: LibraryParsedContentItem): string {
  if (item.kind === "table") return "表格";
  if (item.kind === "figure") return "图";
  const role = item.role_hint || "";
  if (role === "header") return "页眉";
  if (role === "footer") return "页脚";
  if (role === "page_number") return "页码";
  return "正文";
}

/**
 * 切片在原件页上的框（0..1000、按页归一化，原点左上）。
 *
 * 注意：解析接口目前**不回 `bbox_space`**（实测 50 条全是 undefined），但坐标本身就是
 * 0..1000 那一档（实测 max x = 907、max y = 978、min 28/39，与页面点数的 595×842 不符）。
 * 所以这里不再要求字段存在；只有当它明确是别的一档（例如相对裁剪框的
 * `crop_normalized_1000`）时才不画框 —— 那类坐标必须先换算，暂时只翻页不画。
 */
function pageBbox(item: LibraryParsedContentItem): [number, number, number, number] | null {
  if (item.bbox_space && item.bbox_space !== "mineru_normalized_1000") return null;
  const bbox = item.bbox;
  if (!Array.isArray(bbox) || bbox.length < 4) return null;
  const [x0, y0, x1, y1] = bbox.map((v) => Number(v));
  if (![x0, y0, x1, y1].every((v) => Number.isFinite(v))) return null;
  if (x1 <= x0 || y1 <= y0) return null;
  return [x0, y0, x1, y1];
}

function bboxStyle(bbox: [number, number, number, number]) {
  return {
    left: `${bbox[0] / 10}%`,
    top: `${bbox[1] / 10}%`,
    width: `${(bbox[2] - bbox[0]) / 10}%`,
    height: `${(bbox[3] - bbox[1]) / 10}%`,
  };
}

/** 表格：从 cells 还原成矩阵（有 rowspan/colspan 时用占位跳过被合并的格子）。 */
function MatrixTable({ table }: { table: LibraryParsedTable }) {
  const { grid, columns } = useMemo(() => {
    const rows = Math.max(table.row_count ?? 0, ...table.cells.map((c) => c.row_index + 1), 0);
    const cols = Math.max(table.column_count ?? 0, ...table.cells.map((c) => c.column_index + 1), 0);
    const cells: Array<Array<{ text: string; header: boolean; rowSpan: number; colSpan: number } | null>> = Array.from(
      { length: rows },
      () => Array.from({ length: cols }, () => null),
    );
    for (const cell of table.cells) {
      const r = cell.row_index;
      const c = cell.column_index;
      if (r < 0 || c < 0 || r >= rows || c >= cols) continue;
      cells[r][c] = {
        text: cell.text ?? "",
        header: !!cell.is_header,
        rowSpan: Math.max(1, cell.rowspan || 1),
        colSpan: Math.max(1, cell.colspan || 1),
      };
    }
    return { grid: cells, columns: cols };
  }, [table]);

  if (!grid.length || !columns) {
    return <p className="text-[12px] text-[#7C8A9E]">这张表还没有可展示的矩阵。</p>;
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[12px] text-[#1B2A4A]">
        <tbody>
          {grid.map((row, rIndex) => (
            <tr key={rIndex}>
              {row.map((cell, cIndex) =>
                cell === null ? null : (
                  <td
                    key={cIndex}
                    rowSpan={cell.rowSpan}
                    colSpan={cell.colSpan}
                    className={`border border-[#E3E9F3] px-2 py-1.5 align-top ${
                      cell.header ? "bg-[#F4F8FE] font-medium" : "bg-white"
                    }`}
                  >
                    {cell.text}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * 用字符串矩阵直接渲染表格（"疑似漏识别/校验未过"的表格候选走这条路：
 * 它没有 `dtable_` 表 id，取详情接口会 404，但结构候选自带建议矩阵）。
 */
function MatrixGrid({ matrix, headerRows = 1 }: { matrix: string[][]; headerRows?: number }) {
  if (!matrix.length) return null;
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-[12px] text-[#1B2A4A]">
        <tbody>
          {matrix.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((cell, columnIndex) => (
                <td
                  key={columnIndex}
                  className={`border border-[#E3E9F3] px-2 py-1.5 align-top ${
                    rowIndex < headerRows ? "bg-[#F4F8FE] font-medium" : "bg-white"
                  }`}
                >
                  {cell === TABLE_INHERIT_MARKER ? "" : cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** 「元数据」展开块：技术字段（用户口径："详情要照『按单元 + 矩阵表』重做"）。 */
function UnitMeta({ item, table }: { item: LibraryParsedContentItem; table: LibraryParsedTable | null }) {
  const rows: Array<[string, string]> = [
    ["单元 ID", item.id],
    ["类型", `${unitKindLabel(item)}（${item.kind}）`],
    ["页码", item.page_no != null ? `第 ${item.page_no} 页` : "未知"],
    ["页内序号", item.page_order_index != null ? String(item.page_order_index) : "—"],
    ["全局序号", item.order_index != null ? String(item.order_index) : "—"],
    ["bbox", pageBbox(item) ? pageBbox(item)!.map((v) => Math.round(v)).join(", ") : (item.bbox ? item.bbox.join(", ") : "—")],
    ["bbox 空间", item.bbox_space || "—"],
    ["来源", item.source_kind || "—"],
    ["角色", item.role_hint || "—"],
    ["原文边界", item.source_boundary_status || "—"],
    ["片段覆盖", item.source_fragment_coverage_status || "—"],
    ["可问答", item.qa_eligible === true ? "是" : item.qa_eligible === false ? "否" : "—"],
  ];
  if (item.kind === "table") {
    rows.push(
      ["矩阵状态", item.matrix_status || table?.matrix_status || "—"],
      ["行 × 列", `${item.row_count ?? table?.row_count ?? "?"} × ${item.column_count ?? table?.column_count ?? "?"}`],
      ["结构状态", item.structure_status || table?.structure_status || "—"],
      ["矩阵哈希", (item.slot_map_hash || table?.slot_map_hash || "").slice(0, 24) || "—"],
    );
    const reasons = item.slot_map_unknown_reasons ?? table?.slot_map_unknown_reasons ?? [];
    if (reasons.length) rows.push(["待核对原因", reasons.join("；")]);
  }
  if (item.kind === "figure") {
    rows.push(
      ["图形类型", item.figure_kind || "—"],
      ["图结构", item.graph_extraction_status || "—"],
      ["人工复核", item.graph_review_status || "—"],
      ["节点 / 边", `${item.node_count ?? "?"} / ${item.edge_count ?? "?"}`],
    );
  }

  return (
    <dl className="mt-2 grid gap-x-4 gap-y-1.5 rounded-lg bg-[#F7FAFF] px-3 py-2 text-[12px] sm:grid-cols-2" data-testid="library-slice-unit-meta">
      {rows.map(([label, value]) => (
        <div key={label} className="flex min-w-0 gap-2">
          <dt className="w-[68px] shrink-0 text-[#7C8A9E]">{label}</dt>
          <dd className="min-w-0 flex-1 break-words text-[#1B2A4A]">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * 表格条目自带的矩阵 → 直接当 `LibraryParsedTable` 用（形状一致）。
 *
 * 列表请求带了 `include_table_cells=true` 时，矩阵就跟条目一起回来了，
 * 第一遍渲染就能出表格，不用等任何二次请求。
 */
function tableFromItem(item: LibraryParsedContentItem): LibraryParsedTable | null {
  if (!item.cells || !item.cells.length) return null;
  return {
    table_id: item.id,
    page_no: item.page_no ?? null,
    page_numbers: item.page_no != null ? [item.page_no] : [],
    caption: item.caption ?? [],
    footnote: item.footnote ?? [],
    headers: item.header_rows ?? [],
    structure_status: item.structure_status ?? null,
    row_count: item.row_count ?? null,
    column_count: item.column_count ?? null,
    matrix_status: item.matrix_status ?? null,
    slot_map_hash: item.slot_map_hash ?? null,
    slot_map_unknown_reasons: item.slot_map_unknown_reasons ?? [],
    cells: item.cells,
  };
}

/**
 * 右栏的一条切片。
 *
 * 单独抽出来 + `memo`，是因为它**跟左栏的高亮/翻页状态无关**：
 * 用户口径（2026-09-30）："我左侧快速滚动的时候鼠标会经过好几个节点，右侧会偶尔有颤抖"
 * —— 鼠标扫过 PDF 上的框时 `hoverPdfId` 每个框变一次，整个面板就重渲染一次；
 * 右栏那时候可能已经装了几百行、几十张矩阵，全部跟着重算，看上去就是右栏在抖。
 * 现在只有"这一行自己的状态变了"（选中/悬停/元数据展开/矩阵到了）才会重渲染，
 * 左栏滚动不再牵动右栏。
 */
type SliceUnitRowProps = {
  item: LibraryParsedContentItem;
  index: number;
  /** 原文对比开着时行内间距小一半（左栏占了半屏）。 */
  compact: boolean;
  active: boolean;
  hovered: boolean;
  highlighted: boolean;
  table: LibraryParsedTable | null;
  tableLoading: boolean;
  metaOpen: boolean;
  onHover: (item: LibraryParsedContentItem) => void;
  onLeave: () => void;
  onSelect: (item: LibraryParsedContentItem) => void;
  onOpenMeta: (item: LibraryParsedContentItem) => void;
  /** 图形原图裁剪的加载结果（`kind === "figure"` 时才用；state 在面板那一层）。 */
  figure: { url?: string; error?: string } | null;
  /** 有没有人工核对/修复的权限（文件所有者本人且是管理员）；没有就只给一句提示。 */
  canRepair: boolean;
  /** 打开这一条的人工核对/修复（用户口径 2026-10-12：入口挂在切片自己那行，不做头部的总按钮）。 */
  onRepair: (item: LibraryParsedContentItem) => void;
};

const SliceUnitRow = memo(function SliceUnitRow({
  item,
  index,
  compact,
  active,
  hovered,
  highlighted,
  table,
  tableLoading,
  metaOpen,
  onHover,
  onLeave,
  onSelect,
  onOpenMeta,
  figure,
  canRepair,
  onRepair,
}: SliceUnitRowProps) {
  const figureUrl = figure?.url ?? null;
  const figureError = figure?.error ?? null;
  /** 这一行的配色（和左栏同一条切片的框同色）。 */
  const kindRow = KIND_ROW[item.kind] ?? KIND_ROW.text;
  /** 表格候选（疑似漏识别 / 校验未过）：先试"结构建议矩阵"，再试"原始 OCR 草稿矩阵"，
   *  两者都没有就退化成展示它的原文文本 + 说明（绝不显示"正在加载矩阵…"）。 */
  const candidatePrefill = item.structure_candidate
    ? visualTableSuggestionPrefill(item.structure_candidate) ?? rawOcrTableDraftPrefill(item.structure_candidate)
    : null;
  return (
    <div
      /* 行自己带左右内间距（外间距改内间距）：底色/选中能整条铺满。
         悬停（鼠标经过）也高亮 —— 参考曜智云"鼠标经过就联动"。
         选中/高亮底色按类型走（正文蓝 / 表格绿 / 图橙），与左栏框同色。 */
      className={`py-3 ${compact ? "px-4" : "px-8"} ${
        highlighted
          ? `${kindRow.highlight} ${kindRow.accent}`
          : active
            ? kindRow.active
            : "hover:bg-[#F7FAFF]"
      }`}
      data-testid="library-slice-unit"
      data-unit-id={item.id}
      data-active={active ? "true" : "false"}
      data-hovered={hovered ? "true" : "false"}
      data-table-unit={item.kind === "table" ? item.id : undefined}
      data-figure-state={item.kind === "figure" ? (figureUrl ? "ready" : figureError ? "error" : "loading") : undefined}
      onMouseEnter={() => onHover(item)}
      onMouseLeave={onLeave}
      onClick={() => onSelect(item)}
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          {/* 用户口径（2026-09-30）："正文 第 15 条 · 第 1 页 这几个应该在一行"，
              随后"正文 第 35 条 · 第 2 页 元数据 应该在一行，然后元数据居右" ——
              所以类型标签、序号/页码、元数据按钮同处一行，按钮靠右（ms-auto）。 */}
          <div className="mb-1 flex flex-wrap items-center gap-2 text-[11px] text-[#7C8A9E]">
            <span className={`rounded-md px-2 py-0.5 text-[11px] font-medium ${kindRow.chip}`}>
              {unitKindLabel(item)}
            </span>
            <span>
              第 {index + 1} 条
              {item.page_no != null ? ` · 第 ${item.page_no} 页` : ""}
            </span>
            <button
              type="button"
              className="ms-auto flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 text-[12px] text-[#5B6B84] hover:bg-[#EEF4FF]"
              data-testid="library-slice-unit-meta-toggle"
              onClick={(event) => {
                event.stopPropagation();
                onOpenMeta(item);
              }}
            >
              <Info className="size-3.5" />
              元数据
            </button>
          </div>
          {item.kind === "table" ? (
            <div className="space-y-2">
              {(item.caption || []).length ? (
                <p className="text-[12.5px] font-medium text-[#1B2A4A]">{(item.caption || []).join("；")}</p>
              ) : null}
              {/* 用户口径（2026-09-30）："这个表格没有加载出来" ——
                  那条是"疑似漏识别 / 校验未过"的表格候选（状态 待原图确认），
                  它没有 dtable_ 表 id，取详情接口必然 404，所以原来只显示"矩阵暂不可用"。
                  它自带结构候选的建议矩阵，这里直接渲染，并说明"待原图确认、未进入检索"。 */}
              {item.structure_candidate ? (
                <>
                  <p className="rounded-md bg-[#FEF2DF] px-2 py-1 text-[12px] text-[#B45309]">
                    这张表未通过校验（{item.matrix_status || "待原图确认"}）
                    {candidatePrefill ? "：下面是候选矩阵，" : "，候选里也没有可用矩阵。"}
                    人工确认前不进入检索。
                  </p>
                  {/* 用户口径（2026-10-12）："哪个切片儿，这个按钮就应该在那个切片儿那里，
                      应该是在那行提示的后面加" —— 所以人工核对/修复的入口就挂在这一条自己身上，
                      不再在面板头部做一个总的。文案与抽屉里那套一致（修不了的给原因、没权限的给提示）。 */}
                  {item.structure_candidate.repair_unavailable_reason ? (
                    <span className="text-[11.5px] text-[#7C8A9E]">缺少可靠定位，暂不能修复</span>
                  ) : canRepair ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      className="h-[26px] w-fit rounded-full px-3 text-[12px]"
                      data-testid={`library-slice-repair-${item.id}`}
                      onClick={(event) => {
                        event.stopPropagation();
                        onRepair(item);
                      }}
                    >
                      核对并修复
                    </Button>
                  ) : (
                    <span className="text-[11.5px] text-[#7C8A9E]">仅文档所有者中的管理员可修复</span>
                  )}
                  {candidatePrefill && candidatePrefill.matrix.length ? (
                    <MatrixGrid matrix={candidatePrefill.matrix} />
                  ) : (item.text || "").trim() ? (
                    <p className="whitespace-pre-wrap break-words text-[13px] leading-6 text-[#1B2A4A]">{item.text}</p>
                  ) : null}
                </>
              ) : table ? (
                <MatrixTable table={table} />
              ) : !tableLoading ? (
                <p className="text-[12px] text-[#7C8A9E]">
                  矩阵暂不可用；{item.row_count ?? "?"} 行 × {item.column_count ?? "?"} 列 · 状态 {item.matrix_status || "未知"}
                </p>
              ) : (
                <div className="flex items-center gap-2 text-[12px] text-[#7C8A9E]">
                  <Loader2 className="size-3.5 animate-spin" />
                  正在加载矩阵…
                </div>
              )}
              {/* 用户口径（2026-09-30）："表格它应该还有表注是吧？表注没显示出来，
                  应该在表格的下方" —— 表注（footnote）渲染在矩阵下面；
                  矩阵还在路上时先不显示表注（不然会出现"只有注释没有表"）。 */}
              {!tableLoading && (item.footnote?.length || table?.footnote?.length) ? (
                <p
                  className="whitespace-pre-wrap break-words text-[11.5px] leading-5 text-[#7C8A9E]"
                  data-testid="library-slice-table-footnote"
                >
                  {((item.footnote?.length ? item.footnote : table?.footnote) || []).join(" ")}
                </p>
              ) : null}
            </div>
          ) : item.kind === "figure" ? (
            /* 用户口径（2026-09-30）："这些图片加载不出来" —— 图形单元原来只显示一句
               "该图形已结构化。"，看不到原图。这里按「查看解析内容」里 FigureItem 的做法，
               去拉这张图的裁剪资源（`/parsed-content/figures/{id}/asset`）并显示出来；
               没有资源/取失败就退回文字说明。 */
            <div className="space-y-2">
              {(item.caption || []).length ? (
                <p className="text-[12.5px] text-[#1B2A4A]">{(item.caption || []).join("；")}</p>
              ) : null}
              {figureUrl ? (
                <img
                  src={figureUrl}
                  alt={`${item.figure_kind || "图形"} 原图裁剪`}
                  data-testid="library-slice-figure-image"
                  className="max-h-80 w-full rounded-md border border-faint bg-white object-contain"
                />
              ) : (
                <p className="text-[12.5px] text-[#1B2A4A]">
                  {figureError ? `原图裁剪暂不可用（${figureError}）` : "正在加载原图…"}
                </p>
              )}
              <p className="text-[11.5px] text-[#7C8A9E]">
                节点 {item.node_count ?? 0} · 边 {item.edge_count ?? 0} ·{" "}
                {item.qa_eligible ? "整图结构已通过核对" : "仅可展示，尚未具备结构问答资格"}
              </p>
              {/* 同上：图形的核对入口也挂在这一条自己身上（判据与抽屉 reviewItems 一致：
                  已抽结构或待人工核对、有 graph_hash、且还没通过核对）。 */}
              {["structured", "needs_human_review"].includes(item.graph_extraction_status || "")
                && item.graph_hash
                && !item.qa_eligible
                && canRepair ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-[26px] w-fit rounded-full px-3 text-[12px]"
                  data-testid={`library-slice-repair-${item.id}`}
                  onClick={(event) => {
                    event.stopPropagation();
                    onRepair(item);
                  }}
                >
                  人工核对
                </Button>
              ) : null}
            </div>
          ) : (
            /* 用户口径（2026-09-30）："怎么显示不全？" —— 原来是 line-clamp-3 只画三行，
               正文被省略号截断。切片就是"要给全"的东西，这里不再截断，整段显示。 */
            <p className="whitespace-pre-wrap break-words text-[13px] leading-6 text-[#1B2A4A]">{item.text}</p>
          )}
        </div>
      </div>
      {metaOpen ? <UnitMeta item={item} table={table} /> : null}
    </div>
  );
});

type Props = {
  file: LibraryFile;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /**
   * 这一行在文件列表「文档知识」列里的那枚标签（用户口径 2026-10-12：
   * "文档知识的标签可不可以放到点开后的切片预览的对比原文的左边"）。
   * 由 FileTable 在选中行时一并交出；深链等拿不到的场景为 null，此时不渲染这枚标签。
   */
  knowledgeCell?: LibraryDocumentKnowledgeCell | null;
};

export function LibrarySlicePreviewPanel({ file, open, onOpenChange, knowledgeCell = null }: Props) {
  /**
   * 用户口径（2026-09-30）："原文和详情是两个开关，各自默认关"，随后
   * "去掉详情开关，默认打开详情模式" —— 所以现在只剩一个「原文」开关（默认关），
   * 右侧内容**恒为按单元+矩阵的详情视图**；打开「原文」时左边多一栏 PDF 原件，
   * 与单元行双向联动（点单元 → 原件翻到那一页并高亮；点原件 → 反选单元）。
   */
  const [showOriginal, setShowOriginal] = useState(false);
  const [page, setPage] = useState<LibraryParsedContentPage | null>(null);
  /**
   * 「可问答，需核对 N」的 N（用户口径 2026-10-12："就是有几个切片需要核对的"）以及
   * 点它时逐条跳转用的清单。
   * 单独一个 state 而不是从 `page` 里读：这份全文待核对清单只有首页响应里是全的，
   * 翻页会把 `page` 覆盖成只带当前批 items 的那份，跟着 `page` 走数字会消失。
   */
  const [reviewItems, setReviewItems] = useState<LibraryParsedContentItem[]>([]);
  /** 已经跳到第几个（0 = 还没点过）；用户口径：点一下跳第一个、再点跳第二个……到最后一个再点回到第一个。 */
  const [reviewStep, setReviewStep] = useState(0);
  /**
   * 人工核对/修复（用户口径 2026-10-12："既然有核对了，那核对之后有没有修改或审核的接口"）：
   * 跳到某条待核对切片后，面板头部给一个「去处理」，打开的就是「查看解析内容」里那套组件
   * （`ParsedItem` —— 表格走 TableStructureRepairSheet、图形走 FigureItem 的通过/驳回与结构修正），
   * 一行实现都没重写。权限沿用抽屉那条：文件所有者本人且是管理员。
   */
  const [repairTarget, setRepairTarget] = useState<LibraryParsedContentItem | null>(null);
  const { user } = useAuth();
  const canRepairStructure = user?.role === "admin" && user.user_id === file.owner_user_id;
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [metaOpenId, setMetaOpenId] = useState<string | null>(null);
  const [tables, setTables] = useState<Record<string, LibraryParsedTable | null>>({});

  // 原件（PDF）一侧
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [pdfState, setPdfState] = useState<"idle" | "loading" | "ready" | "unavailable">("idle");
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [pdfPages, setPdfPages] = useState<number | null>(null);
  const [pdfPageNo, setPdfPageNo] = useState(1);
  /** 页高/页宽（首屏量一次）：未渲染的页按它占位，滚动条长度才是对的。 */
  const [pdfRatio, setPdfRatio] = useState(1.414);
  const [zoomIndex, setZoomIndex] = useState(2); // 1.0
  const zoom = ZOOM_STEPS[zoomIndex];

  const requestIdRef = useRef(0);
  /** 已下载原件的 object URL（来回切「原文」不重复下载；关面板/换文件才回收）。 */
  const pdfUrlRef = useRef<string | null>(null);
  /** 单元列表的滚动容器（滚到底自动翻页 + 判断哪些表格在视口里）。 */
  const listRef = useRef<HTMLDivElement | null>(null);
  const itemsRef = useRef<LibraryParsedContentItem[]>([]);
  const pageRef = useRef<LibraryParsedContentPage | null>(null);
  const tablesRef = useRef<Record<string, LibraryParsedTable | null>>({});
  const pendingTablesRef = useRef<Set<string>>(new Set());
  /** 正在取的图形原图（并发控制用）。 */
  const pendingFiguresRef = useRef<Set<string>>(new Set());
  /** 每页 PDF 的切片（画 bbox 标记用）。
   *  用户口径（2026-09-30）："往下多翻几页之后，PDF 的那个标记就没了" ——
   *  因为原来标记只从**列表已加载的那几批**里取，翻到第 6 页以后列表还没拉到那些页，
   *  标记自然就空了。现在按"当前页"单独取一次该页的全部单元（接口支持 page_no 过滤），
   *  缓存下来，翻到哪页标记就补到哪页。 */
  const [pageUnits, setPageUnits] = useState<Record<number, LibraryParsedContentItem[]>>({});
  const pendingPagesRef = useRef<Set<number>>(new Set());
  /** 该页取失败过几次：失败**不写空数组**（否则一次网络抖动就把这页的定位框永久丢掉，
   *  用户口径 2026-09-30："右边选中了，但左边完全没有"），改成退避重试。 */
  const pageRetryRef = useRef<Record<number, number>>({});
  const [pageRetryTick, setPageRetryTick] = useState(0);
  /** 正在"往下翻批、把右栏滚到某条单元"时置成该单元 id（顶部显示定位提示）。 */
  const [revealingId, setRevealingId] = useState<string | null>(null);
  /**
   * 鼠标悬停联动。
   *
   * 用户口径（2026-09-30）先要"鼠标经过就会联动"（参考耀智云 `PdfSyncViewer.tsx`：
   * 右侧 hover 分段 → activeChunkId → 左侧高亮对应块；鼠标在 PDF 里时一律不自动滚；
   * 用户滚动 PDF 时清掉高亮），随后收窄了这一条：
   * **"左侧的 PDF…鼠标经过高亮，右侧不联动"** —— 左栏的框自己亮就够了，
   * 不要反过来把右栏某一行点亮（扫过 PDF 时右栏跟着闪，反而干扰阅读）。
   *
   * 所以拆成两个互不干扰的悬停态：
   *   hoverListId：右栏行悬停 → 行高亮 + 左栏对应框高亮（保留双向里的这一向）
   *   hoverPdfId ：左栏框悬停 → 只高亮这个框，右栏完全不动
   */
  const [hoverListId, setHoverListId] = useState<string | null>(null);
  const [hoverPdfId, setHoverPdfId] = useState<string | null>(null);
  const mouseInPdfRef = useRef(false);
  /**
   * 程序性滚动（悬停/点选右栏 → 左栏跟过去）的时间窗与动画句柄。
   *
   * 用户口径（2026-09-30）：先是"右侧滚动高亮，左侧…直接蹦到对应位置"，
   * 随后明确"左侧是瞬时移动，那能改成滚动吗？不用瞬时移动" —— 所以这里改成
   * rAF 自己做的缓动滚动（`animatePdfScroll`）：既能看到"滚过去"的过程，
   * 又能精确控制整段动画都算"我们自己滚的"（否则 onScroll 里那条
   * "用户滚动 PDF 就清空高亮"会在动画中途把高亮抹掉，看起来就是闪一下）。
   */
  const programmaticTargetRef = useRef<number | null>(null);
  const programmaticSetAtRef = useRef(0);
  /** 左栏"滚到目标"的节流器（140ms）：快速扫列表时不反复重启平滑滚动。 */
  const pdfScrollThrottle = useMemo(() => createThrottle(140), []);
  /** 右栏"跟到当前页"的节流器（200ms）：滚左栏时右栏分段跟上，而不是每帧都动。 */
  const listFollowThrottle = useMemo(() => createThrottle(200), []);
  /** 最近一次右栏悬停的时间：用来区分"快速扫列表"和"停下来看某一条"。 */
  const lastHoverAtRef = useRef(0);
  /** 最近一次左栏框悬停的"停留计时器"：扫过去就重置，停住 200ms 才让右栏跟过去。 */
  const pdfHoverDwellRef = useRef<number | null>(null);
  /** 指针是否在右栏里（镜像曜智云的 `mouseInPdfRef`：用户在场时不自动滚他正在操作的那一栏）。 */
  const listHoveringRef = useRef(false);
  /** 最近一次右栏用户自己滚动的时间（曜智云 `lastUserScrollRef` 同款护栏）。 */
  const lastListScrollAtRef = useRef(0);
  /** 最近一次"我们主动滚右栏"的时间：这段窗口内忽略右栏悬停对左栏的反推，避免两边互相推。 */
  const listSyncAtRef = useRef(0);
  /** 上一回左栏跟随带到右栏的页号：同一页不重复带（曜智云 `lastScrolledChunkRef` 同款去重）。 */
  const lastFollowedPageRef = useRef<number | null>(null);
  /** 右栏行的高亮：右栏悬停 > 左栏框悬停 > 点选（左栏悬停也算"有反应"，只是不选中）。 */
  const highlightId = hoverListId ?? hoverPdfId ?? activeId;
  /** 加载中标记的 ref 版：滚动回调里要读最新值，不能依赖闭包里的旧 state。 */
  const loadingRef = useRef(false);
  /** 左栏可视宽度：页面按它「适应宽度」渲染，100% 就是正好铺满这一栏。 */
  const pdfViewportRef = useRef<HTMLDivElement | null>(null);
  /** react-pdf 模块（浏览器里才加载，见文件头注释：静态 import 会让 /library 500）。 */
  const [pdfLib, setPdfLib] = useState<PdfLib | null>(null);
  useEffect(() => {
    let alive = true;
    void import("react-pdf").then((mod) => {
      if (!alive) return;
      const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
      mod.pdfjs.GlobalWorkerOptions.workerSrc = `${basePath}/pdfjs/pdf.worker.min.mjs`;
      setPdfLib(mod);
    });
    return () => {
      alive = false;
    };
  }, []);
  const PdfDocument = pdfLib?.Document;
  const PdfPage = pdfLib?.Page;
  /** 连续滚动时"当前看到第几页"的最新值（滚动回调里读，避免闭包旧值）。 */
  const pdfPageNoRef = useRef(1);
  const [pdfBaseWidth, setPdfBaseWidth] = useState(520);
  const isPdf = file.original_name.toLowerCase().endsWith(".pdf");
  const sourceAvailable = !(file.stored_file_exists === false || !!file.stored_file_error);

  const load = useCallback(
    async (cursor: string | null, append: boolean, limit: number = SLICE_PAGE_SIZE) => {
      const token = ++requestIdRef.current;
      setError(null);
      if (append) setLoadingMore(true);
      else setLoading(true);
      try {
        const result = await getLibraryParsedContent(file.file_id, { cursor, limit, includeTableCells: true });
        if (requestIdRef.current !== token) return;
        /* 「可问答，需核对 N」的 N 与逐条跳转的清单只在**首次**加载时取：这份全文待核对清单
           只有第一次响应里是全的，翻页响应里可能是空的；跟着 page 走会被后续翻页覆盖掉
           （实测：面板曾因此不显示数字）。 */
        if (!append) {
          setReviewItems(result.review_items ?? []);
          setReviewStep(0);
        }
        setPage((previous) => (append && previous ? { ...result, items: [...previous.items, ...result.items] } : result));
      } catch (err) {
        if (requestIdRef.current !== token) return;
        setError(err instanceof Error ? err.message : "加载切片失败");
      } finally {
        if (requestIdRef.current === token) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [file.file_id],
  );

  // 打开（或换了一份文件）就重置并重拉。
  useEffect(() => {
    if (!open) return undefined;
    setShowOriginal(false);
    setPage(null);
    setReviewItems([]);
    setReviewStep(0);
    setActiveId(null);
    setMetaOpenId(null);
    setTables({});
    setPdfPageNo(1);
    setZoomIndex(2);
    setPdfPages(null);
    setPdfError(null);
    void load(null, false);
    return () => {
      requestIdRef.current = -1;
    };
  }, [open, file.file_id, load]);

  // 原件 PDF：只有**真的要看原件**（原文开关打开）时才去拉 + 解析。
  // 用户口径（2026-09-30）："我点开中国高血压防治指南(2024年修订版).pdf，他加载很慢" ——
  // 那份 4.1MB / 上千单元的文档：解析接口本身每次要 ~3s（见下面注释），
  // 而 PDF 这一路是 4.1MB 下载 + react-pdf 整篇解析，默认（详情模式）压根不显示原件，
  // 白白拖慢首屏，所以按需加载。
  useEffect(() => {
    if (!open || !showOriginal || !isPdf || !sourceAvailable) {
      if (!open) {
        // 面板关掉才回收；只是把「原文」关掉的话留着 URL，免得来回切换时重复下载 4MB。
        if (pdfUrlRef.current) {
          URL.revokeObjectURL(pdfUrlRef.current);
          pdfUrlRef.current = null;
        }
        setPdfUrl(null);
        setPdfState("idle");
      }
      return undefined;
    }
    if (pdfUrlRef.current) return undefined; // 这份文件的原件已经拉过了
    let cancelled = false;
    setPdfState("loading");
    void fetchLibraryFileBlob(file.file_id, { inline: true })
      .then((blob) => {
        if (cancelled) return;
        const url = URL.createObjectURL(blob);
        pdfUrlRef.current = url;
        setPdfUrl(url);
        /* 拿到字节就算可渲染；「页面是否已画出来」由 Document 自己的 loading/onLoadSuccess 管。
           （早先这里漏了这一步，而渲染分支又要求 state==="ready" → Document 永远不挂载、
           onLoadSuccess 永远不触发，页面就一直转圈。） */
        setPdfState("ready");
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setPdfError(err instanceof Error ? err.message : "原件加载失败");
        setPdfState("unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, [open, showOriginal, isPdf, sourceAvailable, file.file_id]);

  // 换文件 / 卸载时回收上一条 object URL。
  useEffect(
    () => () => {
      if (pdfUrlRef.current) {
        URL.revokeObjectURL(pdfUrlRef.current);
        pdfUrlRef.current = null;
      }
    },
    [file.file_id],
  );

  /** 左栏宽度 → 「适应宽度」的基准（100% 时正好铺满这一栏，放大再溢出滚动）。
   *  依赖里带 pdfState：面板刚挂载时左栏还没渲染出 ref，等原件状态一变再量一次。 */
  useEffect(() => {
    const el = pdfViewportRef.current;
    if (!el) return undefined;
    const measure = () => setPdfBaseWidth(Math.max(240, Math.floor(el.clientWidth - 28)));
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [open, showOriginal, pdfState]);

  const items = page?.items ?? [];
  itemsRef.current = items;
  pageRef.current = page;
  tablesRef.current = tables;
  loadingRef.current = loading || loadingMore;
  /** react-pdf 在 file 对象换引用时会重新载入文档，所以这里记住它。 */
  const pdfFile = useMemo(() => (pdfUrl ? { url: pdfUrl } : null), [pdfUrl]);
  /**
   * pdf.js 的**中日韩字符集（CMap）与标准字体**必须显式给路径。
   *
   * 用户口径（2026-09-30）："乱码…只有这一篇论文，其他的 PDF 文件都没事儿，好像是字体的事儿"
   * —— 这篇 PDF 用的是 CID 编码的内嵌子集字体，pdf.js 默认没有 CMap 就去查系统字体，
   * 查不到就画成乱码。曜智云那边是干脆改成后端 pyMuPDF 渲染整页 PNG（"无字体问题"），
   * 我们这边先把 pdf.js 本来就需要的 cmaps / standard_fonts 补上（`public/pdfjs/` 下，
   * 从 `pdfjs-dist` 原样拷来的），多数这类文件到这一步就正常了。
   * 注意：options 必须是稳定引用，否则 react-pdf 每次渲染都会重新载入整份文档。
   */
  const pdfOptions = useMemo(() => {
    const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
    return {
      cMapUrl: `${basePath}/pdfjs/cmaps/`,
      cMapPacked: true,
      standardFontDataUrl: `${basePath}/pdfjs/standard_fonts/`,
    };
  }, []);
  const available = availabilityBadge(file);
  const meta = useMemo(() => {
    /* 用户口径（2026-09-30）："可用（有降级）· 2155 分段 · 4.0 MB · 2026-09-25 16:03" ——
       顺序固定为 处理状态 · 分段 · 大小 · 时间。 */
    const parts: string[] = [];
    parts.push(available.label);
    if (page) parts.push(`${page.total} 分段`);
    parts.push(formatBytes(file.file_size_bytes));
    parts.push(formatDateTime(file.created_at));
    return parts.join(" · ");
  }, [page, file.file_size_bytes, file.created_at, available.label]);

  /** 用户自己滚（滚轮）时，立刻作废"这次是我们滚的"标记，把控制权交回去。 */
  const cancelPdfScrollAnimation = useCallback(() => {
    programmaticTargetRef.current = null;
    pdfScrollThrottle.cancel();
    listFollowThrottle.cancel();
  }, [pdfScrollThrottle, listFollowThrottle]);

  /** 兜底窗口：原生平滑滚动的时长按距离自适应，主线程被 canvas 卡住时 scroll 事件会迟到，
   *  这个窗口内一律当作"我们自己滚的"（窗口内不清高亮，避免右栏高亮被闪掉）。 */
  const PDF_SMOOTH_SCROLL_MAX_MS = 2400;

  /**
   * 左栏滚到某个位置 —— 用户口径（2026-09-30）："右侧滚动的时候，左侧是瞬时移动，
   * 那能改成滚动吗？不用瞬时移动"，所以这里用**原生平滑滚动**
   * （`scrollTo({ behavior: "smooth" })`）而不是直接赋值 scrollTop。
   *
   * 为什么不用 rAF 自己插值：这一步正好在"翻页窗口变化 → react-pdf 同时画 5~8 张
   * canvas"的时候，主线程被占住，rAF 实测 1.5 秒只跑到 7 帧（跳着走）；原生平滑滚动
   * 由合成器驱动，主线程卡住也照样顺滑。
   *
   * **节流**（用户口径 2026-09-30："右侧快速滚动，左侧会发现颤抖"）：快速扫右栏时
   * 每经过一条都会来一次请求，如果每次都重新发起平滑滚动，动画被反复打断重启，
   * 看上去就是在原地抖。所以走 `pdfScrollThrottle`（140ms 一次、尾部补最新目标），
   * 一串请求只落成一次"滚到最新那条"。
   *
   * `programmaticTargetRef` 记下我们要去的位置：动画期间（以及动画结束后那批迟到的
   * scroll 事件）都算"程序性滚动"，不触发"用户滚动 → 清高亮" —— 否则高亮会闪一下
   * 就没了（实测过）。用户中途滚滚轮时 `cancelPdfScrollAnimation` 立刻作废这个标记。
   * 系统开了"减少动态效果"时直接跳过去。
   */
  const animatePdfScroll = useCallback(
    (targetTop: number) => {
      const container = pdfViewportRef.current;
      if (!container) return;
      const max = Math.max(0, container.scrollHeight - container.clientHeight);
      const end = Math.max(0, Math.min(targetTop, max));
      /* 目标位置以"已经排队的那个"为准：平滑滚动还没走完时 scrollTop 是落后者。 */
      const reference = programmaticTargetRef.current ?? container.scrollTop;
      if (Math.abs(end - reference) < 2) return;
      pdfScrollThrottle.schedule(() => {
        const current = pdfViewportRef.current;
        if (!current) return;
        programmaticTargetRef.current = end;
        programmaticSetAtRef.current = Date.now();
        const reduceMotion =
          typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        current.scrollTo({ top: end, behavior: reduceMotion ? "auto" : "smooth" });
      });
    },
    [pdfScrollThrottle],
  );

  /** 面板关掉 / 卸载时把"这次是我们滚的"标记清掉。 */
  useEffect(() => () => cancelPdfScrollAnimation(), [cancelPdfScrollAnimation]);

  /** 把左栏原件滚到某一页（连续滚动，不再"一页一换"）。
   *  用户口径（2026-09-30）："为啥我左边儿点一个模块的时候，它会蹦一下，就是整个PDF会滚动一下"
   *  —— 点的是**已经看得见**的那一页，却还被"对齐到页首"，于是整块跳一下。
   *  所以默认只在目标页**不在视野里**时才滚；翻页按钮要强制对齐时传 force。 */
  const scrollPdfToPage = useCallback((pageNo: number, options?: { force?: boolean }) => {
    const container = pdfViewportRef.current;
    if (!container) return;
    const slot = container.querySelector<HTMLElement>(`[data-pdf-page="${pageNo}"]`);
    if (!slot) return;
    const containerRect = container.getBoundingClientRect();
    const slotRect = slot.getBoundingClientRect();
    const visible = slotRect.top >= containerRect.top - 24 && slotRect.bottom <= containerRect.bottom + 24;
    pdfPageNoRef.current = pageNo;
    setPdfPageNo(pageNo);
    if (visible && !options?.force) return;
    animatePdfScroll(container.scrollTop + (slotRect.top - containerRect.top) - 10);
  }, [animatePdfScroll]);

  /**
   * 点右栏某条单元时，把左栏精确带到位。
   *
   * 用户口径（2026-09-30）："右边选中了，但左边完全没有" —— 页脚这类单元在页面最底部
   * （bbox y≈96%~98%），只把**页**滚进视野时它的定位框还在视野外，看起来就像没联动。
   * 所以这里在"页"之外再补一步：定位框已在视野内就**不动**（保持"点哪边哪边不动/不蹦"），
   * 在视野外才把它滚到中间。
   */
  const revealUnitInPdf = useCallback((pageNo: number, bbox: [number, number, number, number] | null) => {
    const container = pdfViewportRef.current;
    if (!container) return;
    const slot = container.querySelector<HTMLElement>(`[data-pdf-page="${pageNo}"]`);
    if (!slot) return;
    const containerRect = container.getBoundingClientRect();
    const slotRect = slot.getBoundingClientRect();
    const markTop = bbox ? slotRect.top + (bbox[1] / 1000) * slotRect.height : slotRect.top;
    const markBottom = bbox ? slotRect.top + (bbox[3] / 1000) * slotRect.height : slotRect.bottom;
    if (markTop >= containerRect.top && markBottom <= containerRect.bottom) return;
    const height = markBottom - markTop;
    animatePdfScroll(container.scrollTop + (markTop - containerRect.top) - (containerRect.height - height) / 2);
  }, [animatePdfScroll]);

  /**
   * 悬停右栏时"左栏跟着走"。
   *
   * 用户口径（2026-09-30）："我右侧滚动，同时鼠标触发高亮，但是左侧不跟着滚动，是为什么"
   * —— 原来只有"定位框完全不在视野里"才滚，所以同一页里的若干条在右栏扫过去时左栏纹丝不动
   * （一页 600px 左右，整页基本都看得见）。现在改成"舒适带"跟踪：定位框中心落在视野
   * 25%~65% 这一段里就不动（避免扫列表时来回蹦），出带了才把它摆到上方 30% 的位置，
   * 于是扫列表时左栏会像阅读器一样**一段一段跟着走**，而不是一直站着。
   */
  const trackUnitInPdf = useCallback(
    (pageNo: number, bbox: [number, number, number, number] | null) => {
      const container = pdfViewportRef.current;
      if (!container) return;
      const slot = container.querySelector<HTMLElement>(`[data-pdf-page="${pageNo}"]`);
      if (!slot) return;
      const containerRect = container.getBoundingClientRect();
      const slotRect = slot.getBoundingClientRect();
      const top = bbox ? slotRect.top + (bbox[1] / 1000) * slotRect.height : slotRect.top;
      const bottom = bbox ? slotRect.top + (bbox[3] / 1000) * slotRect.height : slotRect.bottom;
      const center = (top + bottom) / 2;
      const upper = containerRect.top + containerRect.height * 0.25;
      const lower = containerRect.top + containerRect.height * 0.65;
      if (center >= upper && center <= lower) return;
      const target = container.scrollTop + (top - containerRect.top) - containerRect.height * 0.3;
      /* 死区：只差一点点就别动，免得快速扫列表时左栏原地小幅抖动。 */
      if (Math.abs(target - container.scrollTop) < 40) return;
      animatePdfScroll(target);
    },
    [animatePdfScroll],
  );

  /** 展开/收起某条的元数据（行组件是 memo 的，回调必须是稳定引用）。 */
  const toggleMeta = useCallback((item: LibraryParsedContentItem) => {
    setMetaOpenId((current) => (current === item.id ? null : item.id));
  }, []);

  /** 右栏列表里找到某个单元的 DOM（不靠选择器转义，直接比对 dataset）。 */
  const findUnitRow = useCallback((unitId: string) => {
    const container = listRef.current;
    if (!container) return null;
    const rows = container.querySelectorAll<HTMLElement>("[data-unit-id]");
    for (const row of rows) if (row.dataset.unitId === unitId) return row;
    return null;
  }, []);

  /**
   * 把右栏滚到某个单元 —— 用户口径（2026-09-30）："我希望左右两边点击的话都能联动滚动，
   * 就是左边 PDF 我点击一个色块吧，右边也能滚动到相应的位置，当然，右边可能要加好几个分页，
   * 你要考虑到这种情况，就是右边可能隔了好几个分页还没加载，这种情况怎么办？"
   *
   * 所以这里不是"滚一下"就完事：目标单元可能还在后面好几批里没加载。做法是
   * **一批一批地接着拉（复用同一套 cursor 分页），拉到它就滚过去**；上限 60 批防死循环，
   * 期间顶部显示"正在定位…"，拿不到（悬空/已被删）就静默结束。
   */
  const revealUnitInList = useCallback(
    async (item: LibraryParsedContentItem) => {
      const existing = findUnitRow(item.id);
      if (existing) {
        existing.scrollIntoView({ block: "center", behavior: "smooth" });
        return;
      }
      if (!pageRef.current?.next_cursor) return;
      setRevealingId(item.id);
      try {
        for (let guard = 0; guard < 60; guard += 1) {
          const cursor = pageRef.current?.next_cursor;
          if (!cursor) break;
          if (loadingRef.current) {
            await new Promise((resolve) => window.setTimeout(resolve, 120));
            continue;
          }
          await load(cursor, true, PAGE_UNIT_LIMIT);
          await new Promise((resolve) => window.setTimeout(resolve, 60));
          const row = findUnitRow(item.id);
          if (row) {
            row.scrollIntoView({ block: "center", behavior: "smooth" });
            break;
          }
        }
      } finally {
        setRevealingId(null);
      }
    },
    [findUnitRow, load],
  );

  /** 每页的全部单元（按页取回来的 + 列表里已有的，按 id 去重）：点 PDF 反选单元时用。 */
  const unitsByPage = useMemo(() => {
    const map: Record<number, LibraryParsedContentItem[]> = {};
    const add = (item: LibraryParsedContentItem) => {
      if (item.page_no == null) return;
      const list = (map[item.page_no] ??= []);
      if (list.some((candidate) => candidate.id === item.id)) return;
      list.push(item);
    };
    Object.values(pageUnits).forEach((list) => list.forEach(add));
    items.forEach(add);
    return map;
  }, [items, pageUnits]);

  /** 悬停右侧某一单元：高亮它，必要时把左栏**直接带到位**（鼠标在 PDF 里就不动左栏）。
   *  用户口径（2026-09-30）："右侧滚动高亮，左侧不是滚动下去的，是直接闪下去的，
   *  就是对应的文字是直接就蹦到对应的位置" —— 所以这里不做平滑滚动（瞬时赋值，
   *  且把该单元的框本身也带进视野，页脚这种贴底的单元也能直接看到）。 */
  const hoverFromList = useCallback(
    (item: LibraryParsedContentItem) => {
      setHoverListId(item.id);
      /* 能收到右栏某一行的 mouseenter，就说明指针就在右栏 —— 顺手把"鼠标在 PDF 里"
         这个标记清掉。它是靠 PDF 容器的 mouseleave 清的，容器在切换原文对比 /
         重渲染时可能收不到 leave，留下就是"右侧有高亮、左侧死活不跟"（用户口径
         2026-09-30："我右侧滚动，同时鼠标触发高亮，但是左侧不跟着滚动，是为什么"）。
         清掉之后，"鼠标在 PDF 里就不自动滚"那条规则只由 PDF 自己那条路兜着。 */
      mouseInPdfRef.current = false;
      if (item.page_no == null || item.page_no < 1) return;
      /* 右栏这次滚动是我们自己发起的（滚左栏 → 右栏跟随），指针下面滑过的行不算
         "用户在挑这一条"，不要再反过来推左栏 —— 否则左推右、右又推左，两边互相抖。 */
      if (Date.now() - listSyncAtRef.current < 400) return;
      /* 快速扫列表（连续两次悬停间隔很短）时**只做页级对齐**：页眉/页脚在 PDF 上是
         贴着页边距的（页脚在页面最底部、页眉在最顶部），如果每一行都做"页内精细跟踪"，
         快速扫过去时左栏就会大距离来回跳 —— 用户口径（2026-09-30）："右侧快速滚动，
         左侧会发现颤抖"。慢下来悬停某一条时才做精细定位。 */
      const now = Date.now();
      const sweeping = now - lastHoverAtRef.current < 250;
      lastHoverAtRef.current = now;
      scrollPdfToPage(item.page_no);
      if (sweeping) return;
      /* 页进来了，再看定位框在不在"舒适带"里
         （视野 25%~65% 高度算舒适，不在就把它摆到上方 30% 处，见 trackUnitInPdf）。 */
      trackUnitInPdf(item.page_no, pageBbox(item));
    },
    [scrollPdfToPage, trackUnitInPdf],
  );

  /**
   * 悬停左侧 PDF 上的高亮块。
   *
   * 用户口径（2026-09-30）先说过"左侧…鼠标经过高亮，右侧不联动"，随后又提"左侧已高亮，
   * 右侧无反应也不滚动" —— 合成一条不自相矛盾的规则：
   *   1. 悬停立刻点亮右栏对应行（"有反应"）；
   *   2. 右栏**只在真正停在这个框上（200ms 没换框）才把它带进视野** ——
   *      扫过一串框时每次都会重置这个计时器，所以不会一边滚 PDF 一边被右栏拽着跑
   *      （那正是之前的"颤抖"）。
   */
  const hoverFromPdf = useCallback(
    (item: LibraryParsedContentItem) => {
      setHoverPdfId(item.id);
      if (pdfHoverDwellRef.current != null) window.clearTimeout(pdfHoverDwellRef.current);
      pdfHoverDwellRef.current = window.setTimeout(() => {
        pdfHoverDwellRef.current = null;
        void revealUnitInList(item);
      }, 200);
    },
    [revealUnitInList],
  );

  const clearHoverFromList = useCallback(() => setHoverListId(null), []);
  const clearHoverFromPdf = useCallback(() => {
    setHoverPdfId(null);
    /* 从框上移开就作废"停留定位"，免得扫过时右栏还在后面追。 */
    if (pdfHoverDwellRef.current != null) {
      window.clearTimeout(pdfHoverDwellRef.current);
      pdfHoverDwellRef.current = null;
    }
  }, []);

  /**
   * 选中一个解析单元。
   *
   * 用户口径（2026-09-30）："点左边，左边不能动了，右边可以动啊…被点的那一方肯定是不能动的呀"
   * —— 所以**点 PDF 自己时绝不滚动 PDF**（只更新当前页码），只有点右栏单元（`movePdf`）
   * 才让左栏跟过去；反方向则永远只滚右栏（`revealInList`）。
   */
  const selectSlice = useCallback(
    (item: LibraryParsedContentItem, options?: { revealInList?: boolean; movePdf?: boolean }) => {
      setActiveId(item.id);
      if (item.page_no != null && item.page_no >= 1) {
        if (options?.movePdf) {
          scrollPdfToPage(item.page_no);
          /* 再补一步：把这条单元的定位框本身带进视野（页脚在页面最底部，只滚页不够）。 */
          revealUnitInPdf(item.page_no, pageBbox(item));
        } else {
          pdfPageNoRef.current = item.page_no;
          setPdfPageNo(item.page_no);
        }
      }
      if (options?.revealInList) void revealUnitInList(item);
    },
    [revealUnitInList, revealUnitInPdf, scrollPdfToPage],
  );

  /**
   * 用户口径（2026-10-12）："我们可以点击，然后就跳到对应的切片位置，比方说这有几个数，
   * 比方说显示 8，然后点一下就跳到第一个切片，再点第二下又跳到第二个，一直到第八个为止"
   * —— 每点一次跳下一条待核对切片，跳转完全复用面板既有的定位：右栏那一条滚到视野中央
   * （还没加载到就一批批接着拉，见 revealUnitInList），左栏 PDF 翻到它那一页并高亮定位框。
   * 八条走完再点回到第一条（循环），标签上的数字显示成"第几个/共几个"。
   */
  const jumpToNextReviewItem = useCallback(() => {
    if (!reviewItems.length) return;
    const index = reviewStep % reviewItems.length;
    const item = reviewItems[index];
    if (item) selectSlice(item, { revealInList: true, movePdf: true });
    setReviewStep(index + 1);
  }, [reviewItems, reviewStep, selectSlice]);

  /**
   * 图形原图裁剪（用户口径 2026-09-30："这些图片加载不出来"）。
   *
   * 做法和表格矩阵一样，**state 放在面板这一层**、已加载的图形都去取一遍（并发 4）：
   * 原来把加载写在行组件里的 effect 里，行被 memo 化 + 列表频繁重渲染时，
   * 结果回来了但那次 effect 已经被清掉（`alive=false`），图片就永远停在"正在加载原图…"。
   * objectURL 只在面板卸载时统一释放。
   */
  const [figureAssets, setFigureAssets] = useState<Record<string, { url?: string; error?: string }>>({});
  const figureAssetsRef = useRef<Record<string, string>>({});
  useEffect(() => {
    if (!open) return;
    const waiting = items.filter(
      (item) => item.kind === "figure" && figureAssets[item.id] === undefined && !pendingFiguresRef.current.has(item.id),
    );
    if (!waiting.length) return;
    const room = Math.max(0, TABLE_FETCH_CONCURRENCY - pendingFiguresRef.current.size);
    waiting.slice(0, room).forEach((item) => {
      pendingFiguresRef.current.add(item.id);
      void fetchLibraryParsedFigureAsset(file.file_id, item.id)
        .then((blob) => {
          const objectUrl = URL.createObjectURL(blob);
          figureAssetsRef.current[item.id] = objectUrl;
          setFigureAssets((current) => ({ ...current, [item.id]: { url: objectUrl } }));
        })
        .catch((err: unknown) =>
          setFigureAssets((current) => ({
            ...current,
            [item.id]: { error: err instanceof Error ? err.message : "加载失败" },
          })),
        )
        .finally(() => pendingFiguresRef.current.delete(item.id));
    });
  }, [items, figureAssets, file.file_id, open]);
  useEffect(
    () => () => {
      Object.values(figureAssetsRef.current).forEach((url) => URL.revokeObjectURL(url));
      figureAssetsRef.current = {};
    },
    [],
  );

  /** 点右栏某条：选中 + 左栏定位（行组件是 memo 的，回调必须是稳定引用）。 */
  const selectRowInPdf = useCallback(
    (item: LibraryParsedContentItem) => selectSlice(item, { movePdf: true }),
    [selectSlice],
  );

  /** 点左栏 PDF 的某处：先按点击所在的**页槽**定页，再在该页里命中 bbox 的单元。 */
  const handlePdfClick = useCallback(
    (event: ReactMouseEvent<HTMLDivElement>) => {
      const pageNo = Number(event.currentTarget.dataset.pdfPage || pdfPageNoRef.current);
      const box = event.currentTarget.getBoundingClientRect();
      const nx = ((event.clientX - box.left) / box.width) * 1000;
      const ny = ((event.clientY - box.top) / box.height) * 1000;
      // 该页的单元优先取"按页单独取回来的"（它完整，且列表可能还没加载到这一页）。
      const onPage = unitsByPage[pageNo] ?? items.filter((item) => item.page_no === pageNo);
      const withBox = onPage.filter((item) => pageBbox(item));
      const hit = withBox.find((item) => {
        const [x0, y0, x1, y1] = pageBbox(item)!;
        return nx >= x0 && nx <= x1 && ny >= y0 && ny <= y1;
      });
      const pick = hit ?? onPage[0] ?? null;
      if (pick) selectSlice(pick, { revealInList: true });
    },
    [items, selectSlice, unitsByPage],
  );

  /**
   * 用户滚左栏时，把右栏带到"当前这一页的第一条"。
   *
   * 用户口径（2026-09-30）："是左侧滚动，右侧不跟着联动" —— 原来只有**点**左栏才会让右栏
   * 定位（`revealInList`），单纯滚动时右栏纹丝不动，两边就对不上了。
   *
   * 只在该页的第一条**已经加载出来**时才滚（列表是 cursor 分页的，没加载就不硬追，
   * 免得滚一下 PDF 就顺带拉几十批）；滚完记 `listSyncAtRef`，这段窗口内右栏悬停
   * 不再反推左栏，避免"左推右、右又推左"的互相抖。
   */
  const followListToPage = useCallback(
    async (pageNo: number) => {
      /* 曜智云 `PdfSyncViewer.tsx` 的三条护栏，照搬过来避免两边互相拉扯：
         1) 用户 600ms 内自己滚过右栏 → 不动它（"刚滚过就别自动滚"）；
         2) 同一页只跟一次（"同一个 chunk 已处理过就跳过"，防增量重跑导致抖动）；
         3) 鼠标就在右栏里 → 也当用户在场，只加载不滚动（"鼠标在 PDF 里禁止自动滚动"的镜像规则）。 */
      if (Date.now() - lastListScrollAtRef.current < 600) return;
      if (lastFollowedPageRef.current === pageNo) return;
      if (listHoveringRef.current) return;
      lastFollowedPageRef.current = pageNo;
      const scrollToFirstOfPage = () => {
        const first = itemsRef.current.find((candidate) => candidate.page_no === pageNo);
        if (!first) return false;
        const row = findUnitRow(first.id);
        if (!row) return false;
        listSyncAtRef.current = Date.now();
        row.scrollIntoView({ block: "start" });
        listSyncAtRef.current = Date.now();
        return true;
      };
      if (scrollToFirstOfPage()) return;
      /* 该页的切片还没被加载出来（列表是 cursor 分页的）：往后补几批再试 ——
         上限 6 批，避免"滚一下 PDF 就顺带把整份文档都拉下来"。 */
      for (let guard = 0; guard < 6; guard += 1) {
        const cursor = pageRef.current?.next_cursor;
        if (!cursor) return;
        if (loadingRef.current) {
          await new Promise((resolve) => window.setTimeout(resolve, 120));
          continue;
        }
        await load(cursor, true, PAGE_UNIT_LIMIT);
        await new Promise((resolve) => window.setTimeout(resolve, 40));
        /* 中途又滚到别页去了：让最新那次跟随去处理。 */
        if (pdfPageNoRef.current !== pageNo) return;
        if (scrollToFirstOfPage()) return;
      }
    },
    [findUnitRow, load],
  );

  /** 连续滚动：把"当前页"跟着滚动位置更新（只渲染当前页±几页，见下面的渲染窗口）。 */
  const handlePdfScroll = useCallback(() => {
    const container = pdfViewportRef.current;
    if (!container) return;
    /* 参考曜智云："用户滚动 PDF → 清空高亮"，否则手滚和联动高亮互相拉扯。
       但**程序性滚动不算用户滚动** —— 悬停/点选右栏时左栏正在平滑滚过去，那一段的
       onScroll 不能把高亮清掉（否则就是"闪一下"）。判据见 animatePdfScroll 的注释：
       只要"我们要去的位置"还在，就认为是在缓动中；到位、或超过兜底时间（原生平滑
       滚动因为主线程卡住而迟到）之后，才把标记交还出去。 */
    const target = programmaticTargetRef.current;
    if (target != null) {
      const arrived = Math.abs(container.scrollTop - target) <= 2;
      const expired = Date.now() - programmaticSetAtRef.current > PDF_SMOOTH_SCROLL_MAX_MS;
      if (arrived || expired) programmaticTargetRef.current = null;
      if (arrived) return;
      if (!expired) return;
    }
    if (hoverListId) setHoverListId(null);
    setHoverPdfId(null);
    const top = container.getBoundingClientRect().top;
    let current = pdfPageNoRef.current;
    container.querySelectorAll<HTMLElement>("[data-pdf-page]").forEach((slot) => {
      const rect = slot.getBoundingClientRect();
      if (rect.top <= top + 80 && rect.bottom > top + 80) current = Number(slot.dataset.pdfPage);
    });
    if (current !== pdfPageNoRef.current) {
      pdfPageNoRef.current = current;
      setPdfPageNo(current);
    }
    /* 用户滚左栏 → 右栏跟到这一页（用户口径："是左侧滚动，右侧不跟着联动"）。
       节流 200ms：快速滚的时候分段跟，不是每一帧都动。 */
    listFollowThrottle.schedule(() => void followListToPage(pdfPageNoRef.current));
  }, [followListToPage, hoverListId, listFollowThrottle]);

  async function openMeta(item: LibraryParsedContentItem) {
    setMetaOpenId((current) => (current === item.id ? null : item.id));
  }

  /** 取一张表的矩阵。 */
  const ensureTable = useCallback(
    (item: LibraryParsedContentItem) => {
      if (item.kind !== "table") return;
      /* "疑似漏识别 / 校验未过"的表格候选没有 dtable_ 表 id，取详情接口只会 404；
         它自带结构候选（含建议矩阵），由前端直接渲染。 */
      if (item.structure_candidate) return;
      /* 列表已经随条目把矩阵带回来了（`include_table_cells=true`），不用再取。 */
      if (item.cells) return;
      if (tablesRef.current[item.id] !== undefined || pendingTablesRef.current.has(item.id)) return;
      pendingTablesRef.current.add(item.id);
      void getLibraryParsedTable(file.file_id, item.id)
        .then((detail) => setTables((current) => ({ ...current, [item.id]: detail })))
        .catch(() => setTables((current) => ({ ...current, [item.id]: null })))
        .finally(() => pendingTablesRef.current.delete(item.id));
    },
    [file.file_id],
  );

  /**
   * 表格矩阵**随列表一次性拿到**，不再"滚到才长出来"。
   *
   * 用户口径（2026-09-30）："这个表格从一开始读取切片列表的时候，不就能一次性出来吗？
   * 类似于那种 markdown 渲染，一次性就出，它有二次渲染的必要吗？"
   * —— 现在列表接口带 `include_table_cells=true` 就把矩阵一起发回来了（后端 IR 里现成有，
   * 零额外查询），所以正常情况下这里什么都不用做；这个 effect 只兜底**没有**随条目带回
   * 矩阵的情况（generic_kb 文档 / 候选表），并发上限 4。
   */
  useEffect(() => {
    if (!open) return;
    const waiting = items.filter(
      (item) =>
        item.kind === "table" &&
        !item.structure_candidate &&
        !item.cells &&
        tables[item.id] === undefined &&
        !pendingTablesRef.current.has(item.id),
    );
    if (!waiting.length) return;
    const room = Math.max(0, TABLE_FETCH_CONCURRENCY - pendingTablesRef.current.size);
    waiting.slice(0, room).forEach((item) => ensureTable(item));
  }, [items, tables, ensureTable, open]);

  /** 滚到底部自动加载下一页（与文件列表同一套阈值）。 */
  const handleListScroll = useCallback(() => {
    /* 右栏自己的滚动也算"用户操作"：这段窗口内不要再让左栏的跟随把它挪走
       （曜智云同款护栏 `lastUserScrollRef`，见 `PdfSyncViewer.tsx`）。 */
    lastListScrollAtRef.current = Date.now();
    const container = listRef.current;
    const cursor = pageRef.current?.next_cursor;
    if (!container || !cursor || loadingRef.current) return;
    if (container.scrollHeight - container.scrollTop - container.clientHeight <= 200) {
      void load(cursor, true);
    }
  }, [load]);

  // 每追加一页之后再看一次：内容不够一屏（或人还停在底部）就继续补下一页 ——
  // 只靠 onScroll 会漏掉"加载期间不再产生滚动事件"的那一段，翻到一半就停住。
  useEffect(() => {
    const container = listRef.current;
    if (!container || loading || loadingMore) return;
    const cursor = page?.next_cursor;
    if (!cursor) return;
    const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight <= 200;
    const notFull = container.scrollHeight <= container.clientHeight + 40;
    if (nearBottom || notFull) void load(cursor, true);
  }, [items.length, load, loading, loadingMore, page?.next_cursor]);

  /** 当前页（±1）没取过就去取该页的全部单元，用来画 bbox 标记。 */
  useEffect(() => {
    if (!open || !showOriginal || !isPdf) return;
    if (pdfPages == null) return;
    const wanted = [pdfPageNo - 1, pdfPageNo, pdfPageNo + 1].filter((n) => n >= 1 && n <= pdfPages);
    wanted.forEach((pageNo) => {
      if (pageUnits[pageNo] !== undefined || pendingPagesRef.current.has(pageNo)) return;
      pendingPagesRef.current.add(pageNo);
      void getLibraryParsedContent(file.file_id, { pageNo, limit: PAGE_UNIT_LIMIT, kind: "all" })
        .then((result) => {
          delete pageRetryRef.current[pageNo];
          setPageUnits((current) => ({ ...current, [pageNo]: result.items }));
        })
        .catch(() => {
          const attempts = (pageRetryRef.current[pageNo] ?? 0) + 1;
          pageRetryRef.current[pageNo] = attempts;
          if (attempts <= 3) window.setTimeout(() => setPageRetryTick((tick) => tick + 1), 700 * attempts);
        })
        .finally(() => pendingPagesRef.current.delete(pageNo));
    });
  }, [open, showOriginal, isPdf, pdfPages, pdfPageNo, file.file_id, pageUnits, pageRetryTick]);

  /** 当前选中的那条单元（可能在列表里，也可能在按页取回来的那批里）。 */
  const activeItem = useMemo(() => {
    if (!activeId) return null;
    const fromList = items.find((candidate) => candidate.id === activeId);
    if (fromList) return fromList;
    for (const list of Object.values(pageUnits)) {
      const hit = list.find((candidate) => candidate.id === activeId);
      if (hit) return hit;
    }
    return null;
  }, [activeId, items, pageUnits]);
  const activeHasBbox = activeItem ? !!pageBbox(activeItem) : true;

  /** 待核对清单里、当前选中的那一条（点数字跳过来时就是它）。 */
  const activeReviewItem = useMemo(
    () => (activeId ? reviewItems.find((item) => item.id === activeId) ?? null : null),
    [activeId, reviewItems],
  );

  /**
   * 打开某一条的人工核对/修复（行内按钮）。用户口径（2026-10-12）：入口挂在切片自己那行、
   * 不做面板头部的"总按钮"；所以这里必须是稳定引用 —— 行组件是 memo 的。
   */
  const openReviewSheet = useCallback((item: LibraryParsedContentItem) => {
    setRepairTarget(item);
  }, []);

  /** 处理完重拉第一页：待核对清单与数字一起更新（load(append=false) 会重置清单与游标）。 */
  const refreshAfterRepair = useCallback(async () => {
    await load(null, false);
  }, [load]);

  /**
   * 图形那条的人工核对：把结构**打开就读出来**（`FigureItem` 只负责渲染与提交，
   * 不自己拉详情），否则点开还是先看到一句"查看结构状态"，又变成两步。
   */
  const [figureReviewDetail, setFigureReviewDetail] = useState<LibraryParsedFigure | null>(null);
  const [figureReviewLoading, setFigureReviewLoading] = useState(false);
  const loadFigureReviewDetail = useCallback(async () => {
    if (!repairTarget || repairTarget.kind !== "figure") return;
    setFigureReviewLoading(true);
    try {
      setFigureReviewDetail(await getLibraryParsedFigure(file.file_id, repairTarget.id));
    } catch {
      setFigureReviewDetail(null);
    } finally {
      setFigureReviewLoading(false);
    }
  }, [file.file_id, repairTarget]);
  useEffect(() => {
    if (repairTarget?.kind !== "figure") {
      setFigureReviewDetail(null);
      return;
    }
    void loadFigureReviewDetail();
  }, [repairTarget, loadFigureReviewDetail]);

  const overlaysByPage = useMemo(() => {
    const map: Record<number, Array<{ item: LibraryParsedContentItem; bbox: [number, number, number, number] }>> = {};
    Object.entries(unitsByPage).forEach(([page, list]) => {
      const entries = list
        .map((item) => ({ item, bbox: pageBbox(item) }))
        .filter((entry): entry is { item: LibraryParsedContentItem; bbox: [number, number, number, number] } => !!entry.bbox);
      if (entries.length) map[Number(page)] = entries;
    });
    return map;
  }, [unitsByPage]);

  return (
    <>
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        /* 用户口径（2026-09-30）："面板形态：保持『整屏遮罩弹窗』" —— 仍是模态 Sheet，
           点遮罩 / × / Esc 关闭，退场动画见 globals.css 的 data-state="closed" 那条。
           宽度：双栏（左 PDF + 右切片）在宽屏要够，故上限放到 6xl；手机档留 10% 给遮罩条。 */
        className="!w-[92%] !max-w-6xl gap-0 overflow-hidden p-0"
        /* 内置的关闭按钮是绝对定位（贴右上角），没法跟着会换行的头部居中；
           用户口径（2026-09-30）"关闭按钮也垂直居中" —— 所以隐藏内置的，
           在本文件头部里放一个同尺寸的（表格右侧、跟着头部一起居中）。 */
        closeClassName="hidden"
        data-testid="library-slice-preview"
      >
        <SheetHeader className="shrink-0 flex-row flex-wrap items-start gap-3 border-b border-faint px-5 py-4 pe-6">
          <FileFormatIcon name={file.original_name} className="mt-[2px]" />
          <div className="min-w-0 flex-1">
            <SheetTitle className="truncate text-[15px] font-semibold leading-6 text-[#1B2A4A]">
              {file.original_name}
            </SheetTitle>
            <SheetDescription className="mt-1 text-[12px] leading-4 text-[#7C8A9E]" data-testid="library-slice-preview-meta">
              {meta}
            </SheetDescription>
          </div>
          {/* 用户口径（2026-09-30）："原文对比开关垂直居中"（原先 items-start 会贴在标题那行）；
              "原文对比的字号大一点、开关尺寸也大一点"；"关闭按钮右间距小一点、左间距加大"；
              "原文对比的字号加大、开关也加大、右间距也加大"；
              再一轮："对比原文，开关按钮的右间距再加大"（继续加大）；
              最终收口："保持原状吧，只对 PDF 开放原文对比模式" ——
              **非 PDF（docx/xlsx/csv/md/txt…）不显示这个开关**（它们没有版式锚点，
              打开也只会是一句"原件预览暂不可用"），只留关闭按钮。
              字号 14px、开关 scale-110（约 31×18）、开关到关闭按钮 gap-8（28px）、
              头部 pe-6（关闭按钮离右边缘 21px）。 */}
          <div className="flex w-full shrink-0 flex-wrap items-center justify-end gap-8 self-center sm:w-auto">
            {/* 用户口径（2026-10-12）："文档知识的标签可不可以放到点开后的切片预览的对比原文的左边"
                —— 就是列表「文档知识」列里那枚胶囊（同一套配色/形状，见 document-knowledge-chip.tsx），
                放在「原文对比」开关左边；列表里那枚照旧保留。 */}
            {knowledgeCell ? (
              <DocumentKnowledgePrimaryChip
                cell={knowledgeCell}
                testId="library-slice-knowledge-chip"
                className="h-[20px] px-[9px] text-[11px]"
                /* 用户口径（2026-10-12）："可问答，需核对，后面能不能跟着数字啊？就是有几个切片需要核对的"。
                   数字取后端这份清单的长度：review_items = 表格候选 + 图形，是**全文**的待核对清单
                   （后端注明与翻页/筛选无关，所以不受面板只加载了前几页影响）。
                   注：「查看解析内容」里的「部分内容需核对」是这条清单再按权限裁一刀后的"可操作项"，
                   两者可能不同（例：本机那份 903 页指南 review_items=6，其中可修的表格 0 个）。 */
                count={reviewItems.length}
                step={reviewStep}
                onCountClick={jumpToNextReviewItem}
              />
            ) : null}
            {/* 人工核对/修复的入口**不放头部**（用户口径 2026-10-12："应该是哪个切片儿，
                这个按钮就应该在那个切片儿那里……应该不应该是个总的在头部"）——
                挂到对应切片那一行的提示文字后面，见 SliceUnitRow。 */}
            {isPdf ? (
              <label
                className="flex cursor-pointer select-none items-center gap-2 text-[14px] text-[#5B6B84]"
                title="与 PDF 原件对照，并高亮切片位置"
              >
                原文对比
                <Switch
                  checked={showOriginal}
                  onCheckedChange={setShowOriginal}
                  data-testid="library-slice-toggle-original"
                  aria-label="原文对比"
                  className="scale-110"
                />
              </label>
            ) : null}
            <SheetClose asChild>
              <button
                type="button"
                aria-label="关闭"
                data-testid="library-slice-close"
                className="flex size-9 shrink-0 items-center justify-center rounded-md opacity-80 transition-opacity hover:bg-secondary hover:opacity-100"
              >
                <X className="size-[20px]" />
              </button>
            </SheetClose>
          </div>
        </SheetHeader>

        {/* 内容区：两个开关各自独立 —— 原文 ON 出左栏原件，详情 ON 右侧按单元列，
            都关就只剩解析原文文本（默认态，用户口径 2026-09-30）。 */}
        <div
          className={`flex min-h-0 flex-1 flex-col ${showOriginal ? "md:grid md:grid-cols-2" : ""}`}
          data-testid="library-slice-preview-content"
        >
          {/* 左栏：原件（「原文」开关打开时才出现） */}
          {showOriginal ? (
            <section
              className="flex h-[45%] min-h-0 min-w-0 shrink-0 flex-col border-b border-faint md:h-auto md:shrink md:border-b-0 md:border-e"
              aria-label="PDF 原件"
            >
              <div className="flex shrink-0 flex-wrap items-center gap-2 px-8 py-2 text-[12px] text-[#7C8A9E]">
                <span className="min-w-0 flex-1 truncate">PDF 原件 · {file.original_name}</span>
                {pdfPages != null ? (
                  <>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        className="flex size-6 items-center justify-center rounded-md hover:bg-secondary disabled:opacity-40"
                        disabled={pdfPageNo <= 1}
                        aria-label="上一页"
                        onClick={() => scrollPdfToPage(Math.max(1, pdfPageNo - 1), { force: true })}
                      >
                        <ChevronLeft className="size-4" />
                      </button>
                      <span className="tabular-nums" data-testid="library-slice-pdf-page">
                        {pdfPageNo} / {pdfPages ?? "?"}
                      </span>
                      <button
                        type="button"
                        className="flex size-6 items-center justify-center rounded-md hover:bg-secondary disabled:opacity-40"
                        disabled={pdfPages != null && pdfPageNo >= pdfPages}
                        aria-label="下一页"
                        onClick={() => scrollPdfToPage(pdfPages != null ? Math.min(pdfPages, pdfPageNo + 1) : pdfPageNo + 1, { force: true })}
                      >
                        <ChevronRight className="size-4" />
                      </button>
                    </div>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        className="flex size-6 items-center justify-center rounded-md hover:bg-secondary disabled:opacity-40"
                        disabled={zoomIndex <= 0}
                        aria-label="缩小"
                        onClick={() => setZoomIndex((i) => Math.max(0, i - 1))}
                      >
                        <Minus className="size-3.5" />
                      </button>
                      <span className="w-[38px] text-center tabular-nums">{Math.round(zoom * 100)}%</span>
                      <button
                        type="button"
                        className="flex size-6 items-center justify-center rounded-md hover:bg-secondary disabled:opacity-40"
                        disabled={zoomIndex >= ZOOM_STEPS.length - 1}
                        aria-label="放大"
                        onClick={() => setZoomIndex((i) => Math.min(ZOOM_STEPS.length - 1, i + 1))}
                      >
                        <Plus className="size-3.5" />
                      </button>
                    </div>
                  </>
                ) : null}
              </div>
              {/* 选中的切片在原文里没有可画的定位框时，说清楚原因，避免又被当成"没有联动"：
                  目前只有"表格候选（校验未过）"这一类没有 bbox。 */}
              {activeItem && !activeHasBbox ? (
                <p
                  className="shrink-0 border-t border-faint bg-[#FEF2DF] px-8 py-1.5 text-[12px] text-[#B45309]"
                  data-testid="library-slice-pdf-nobbox"
                >
                  该切片在这页没有原文定位框（表格候选未通过校验），右侧按候选矩阵展示。
                </p>
              ) : null}
              <div
                className="min-h-0 flex-1 overflow-auto bg-[#F4F7FC] p-5"
                ref={pdfViewportRef}
                onScroll={handlePdfScroll}
                /* 用户一动滚轮就停掉缓动动画，把控制权交回给用户（否则会互相拉扯）。 */
                onWheel={cancelPdfScrollAnimation}
                /* 参考曜智云：鼠标在 PDF 里时禁止自动滚动（"鼠标在PDF里不允许其他力量自动滚动"），
                   否则右侧悬停联动会把用户正在看的地方拱走。 */
                onMouseEnter={() => {
                  mouseInPdfRef.current = true;
                }}
                onMouseLeave={() => {
                  mouseInPdfRef.current = false;
                }}
              >
                {!isPdf ? (
                  <Placeholder icon={<FileText className="size-5" />} text="这份文件不是 PDF，原件预览暂不可用；右侧仍可看解析原文。" />
                ) : !sourceAvailable ? (
                  <Placeholder icon={<AlertTriangle className="size-5" />} text="原件已不在存储里，只能看解析结果。" />
                ) : pdfState === "unavailable" ? (
                  <Placeholder icon={<AlertTriangle className="size-5" />} text={pdfError || "原件加载失败。"} />
                ) : pdfState === "loading" && !pdfUrl ? (
                  <div className="flex justify-center py-10">
                    <Loader2 className="size-5 animate-spin text-muted-foreground" />
                  </div>
                ) : pdfUrl && !PdfDocument ? (
                  <div className="flex justify-center py-10">
                    <Loader2 className="size-5 animate-spin text-muted-foreground" />
                  </div>
                ) : pdfUrl && PdfDocument && PdfPage ? (
                  <div className="flex justify-center">
                    <PdfDocument
                      file={pdfFile}
                      options={pdfOptions}
                      onLoadSuccess={(pdf) => {
                        setPdfPages(pdf.numPages);
                        setPdfState("ready");
                        pdfPageNoRef.current = 1;
                        setPdfPageNo(1);
                        void pdf
                          .getPage(1)
                          .then((first) => {
                            const viewport = first.getViewport({ scale: 1 });
                            if (viewport.width > 0) setPdfRatio(viewport.height / viewport.width);
                          })
                          .catch(() => {});
                      }}
                      onLoadError={(err: Error) => {
                        setPdfError(err?.message || "PDF 解析失败");
                        setPdfState("unavailable");
                      }}
                      loading={
                        <div className="py-10 text-center text-sm text-muted-foreground">
                          <Loader2 className="mx-auto size-5 animate-spin" />
                        </div>
                      }
                      error={null}
                    >
                      {/* 用户口径（2026-09-30）："原文对比模式下，那个 PDF，我希望也是可以直接滚动…
                          往下滚动，它是自动加载的"。所以这里是**连续滚动**：所有页都按同一尺寸占位
                          （滚动条长度稳定），只有当前页 ±4 页真的去渲染 canvas ——
                          这正是"分页真正省资源"的那部分：下载/解析本来就整篇一次（4MB 全下），
                          省不下来；能省的是**渲染**（每页 canvas 几百 KB~几 MB）。
                          全 98 页一起渲染会白吃上百 MB 内存，所以用滚动窗口而不是全渲染。 */}
                      <div className="flex flex-col items-center gap-3">
                        {Array.from({ length: pdfPages ?? 0 }, (_, index) => {
                          const pageNo = index + 1;
                          const inWindow = pageNo >= Math.max(1, pdfPageNo - 3) && pageNo <= pdfPageNo + 4;
                          const pageOverlays = overlaysByPage[pageNo] ?? [];
                          return (
                            <div
                              key={pageNo}
                              className="relative cursor-pointer bg-white shadow-sm"
                              style={{
                                width: Math.round(pdfBaseWidth * zoom),
                                height: Math.round(pdfBaseWidth * zoom * pdfRatio),
                              }}
                              data-pdf-page={pageNo}
                              data-testid="library-slice-pdf-page-box"
                              data-base-width={pdfBaseWidth}
                              onClick={handlePdfClick}
                            >
                              {inWindow ? (
                                <PdfPage
                                  pageNumber={pageNo}
                                  width={Math.round(pdfBaseWidth * zoom)}
                                  renderAnnotationLayer={false}
                                  renderTextLayer={false}
                                  loading={
                                    <div className="flex h-full items-center justify-center">
                                      <Loader2 className="size-5 animate-spin text-muted-foreground" />
                                    </div>
                                  }
                                  onLoadError={(err: Error) => {
                                    setPdfError(err?.message || "页面渲染失败");
                                    setPdfState("unavailable");
                                  }}
                                />
                              ) : (
                                <div className="flex h-full items-center justify-center text-[12px] text-[#9AA9BE]">
                                  第 {pageNo} 页
                                </div>
                              )}
                              {pageOverlays.map(({ item, bbox }) => (
                                <span
                                  key={item.id}
                                  /* 参考曜智云（PdfSyncViewer.tsx）：PDF 上的高亮块是**可悬停可点**的，
                                     鼠标经过就联动右侧、点击才真正选中定位。 */
                                   /* 参考曜智云（PdfSyncViewer.tsx）：PDF 上的高亮块可悬停可点。
                                      用户口径（2026-09-30）：左栏悬停**只点亮这个框**，不动右栏；
                                      点击才真正选中并让右栏滚到那一条。 */
                                  data-testid="library-slice-pdf-mark"
                                  data-unit-id={item.id}
                                  className={`absolute rounded-[3px] border ${
                                    KIND_BORDER[item.kind] ?? KIND_BORDER.text
                                  } ${
                                    item.id === activeId
                                      ? `${(KIND_BORDER[item.kind] ?? KIND_BORDER.text).active} border-2 shadow-[0_0_0_2px_rgba(47,111,228,0.22)]`
                                      : item.id === hoverPdfId || item.id === hoverListId
                                        ? (KIND_BORDER[item.kind] ?? KIND_BORDER.text).active
                                        : `${(KIND_BORDER[item.kind] ?? KIND_BORDER.text).idle} hover:border-[#2F6FE4]`
                                  }`}
                                  style={bboxStyle(bbox)}
                                  onMouseEnter={() => hoverFromPdf(item)}
                                  onMouseLeave={clearHoverFromPdf}
                                  onClick={(event) => {
                                    event.stopPropagation();
                                    selectSlice(item, { revealInList: true });
                                  }}
                                />
                              ))}
                            </div>
                          );
                        })}
                      </div>
                    </PdfDocument>
                  </div>
                ) : null}
              </div>
            </section>
          ) : null}

          {/* 右栏：按解析单元 + 矩阵 + 元数据 */}
          <section className="flex min-h-0 min-w-0 flex-1 flex-col" aria-label="解析单元">
            {/* 用户口径（2026-09-30）："按解析单元核对；表格会渲染成矩阵，点「元数据」看技术字段 删了" ——
                这一行提示整块去掉（原来上面还有一条带图标的提示行）。 */}
            <div
              /* 用户口径（2026-09-30）："我意思是切片儿的外间距换成内间距" ——
                 原来 28px/14px 加在**列表容器**上（外间距，行本身贴着文字宽），
                 现在挪到**每一行自己**身上（内间距）：行的盒子左右铺满栏目，
                 文字仍内缩同样的距离，于是悬停/选中的底色能整条铺满，而不是一条窄块。
                 对比模式下宽度金贵，内间距用 14px；非对比用 28px。 */
              className="min-h-0 flex-1 overflow-y-auto pb-6"
              data-testid="library-slice-preview-body"
              ref={listRef}
              onScroll={handleListScroll}
              /* 指针在右栏里时，左栏滚动的"跟随"不动右栏（镜像曜智云的 mouseInPdfRef 规则）。 */
              onMouseEnter={() => {
                listHoveringRef.current = true;
              }}
              onMouseLeave={() => {
                listHoveringRef.current = false;
              }}
            >
                {loading ? (
                  <div className="flex justify-center py-12">
                    <Loader2 className="size-5 animate-spin text-muted-foreground" />
                  </div>
                ) : error ? (
                  <div className="space-y-2 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
                    <div className="flex items-center gap-2 font-medium">
                      <AlertTriangle className="size-3.5" />
                      加载失败
                    </div>
                    <p>{error}</p>
                    <Button variant="outline" size="sm" onClick={() => void load(null, false)}>
                      重试
                    </Button>
                  </div>
                ) : (
                  <div className="divide-y divide-faint" data-testid="library-slice-preview-detail">
                {/* 点 PDF 反选时，目标单元可能还在后面好几批里：一边往后拉一边提示。 */}
                {revealingId ? (
                  <div
                    className={`sticky top-0 z-10 flex items-center gap-2 bg-[#EAF2FF] py-1.5 text-[12px] text-[#2F6FE4] ${showOriginal ? "px-4" : "px-8"}`}
                    data-testid="library-slice-revealing"
                  >
                    <Loader2 className="size-3.5 animate-spin" />
                    正在定位到对应切片…
                  </div>
                ) : null}
                {items.map((item, index) => (
                  <SliceUnitRow
                    key={`${item.kind}:${item.id}`}
                    item={item}
                    index={index}
                    compact={showOriginal}
                    active={item.id === activeId}
                    hovered={item.id === hoverListId}
                    highlighted={item.id === highlightId}
                    table={tables[item.id] ?? tableFromItem(item)}
                    tableLoading={!item.cells && tables[item.id] === undefined}
                    metaOpen={metaOpenId === item.id}
                    onHover={hoverFromList}
                    onLeave={clearHoverFromList}
                    onSelect={selectRowInPdf}
                    onOpenMeta={toggleMeta}
                    figure={figureAssets[item.id] ?? null}
                    canRepair={canRepairStructure}
                    onRepair={openReviewSheet}
                  />
                ))}
                {/* 滚到底自动翻页（用户口径 2026-09-30："切片要滚动到底部自动加载分页"）——
                    这里只留一条细提示，不再放「加载更多」按钮。 */}
                {loadingMore ? (
                  <div className="flex items-center justify-center gap-2 py-3 text-[12px] text-[#7C8A9E]" data-testid="library-slice-loading-more">
                    <Loader2 className="size-3.5 animate-spin" />
                    正在加载…
                  </div>
                ) : null}
                {!loadingMore && page && !page.next_cursor && items.length > 0 ? (
                  <p className="py-3 text-center text-[12px] text-[#9AA9BE]" data-testid="library-slice-all-loaded">
                    已全部加载 · 共 {page.total} 条
                  </p>
                ) : null}
                  </div>
                )}
              </div>
          </section>
        </div>
      </SheetContent>
    </Sheet>
    {/* 人工核对/修复：点行内那颗按钮**一步直达**对应编辑器，中间不再套一层带同名按钮的中间页
        （用户口径 2026-10-12："为啥点核对并修复之后，又弹了一个窗，里面还有一个核对并修复的按钮？
        不能一步到位吗？"）。
        表格 → 直接 `TableStructureRepairSheet`（「核对表格识别结果」）；图形 → 直接 `FigureItem`
        （打开就自动把结构读出来，接着就是"与原文一致，通过"/"修正结构"）。
        两者都是「查看解析内容」里的同一套组件本体。
        处理完 `onRepaired` 会重拉第一页，标签上的「可问答，需核对 N」跟着变。 */}
    {repairTarget?.structure_candidate ? (
      <TableStructureRepairSheet
        fileId={file.file_id}
        candidate={repairTarget.structure_candidate}
        originalText={structureCandidateOriginalText(repairTarget)}
        open
        onOpenChange={(next) => { if (!next) setRepairTarget(null); }}
        onRepaired={refreshAfterRepair}
      />
    ) : null}
    <Sheet
      open={!!repairTarget && repairTarget.kind === "figure"}
      onOpenChange={(next) => { if (!next) setRepairTarget(null); }}
    >
      <SheetContent side="right" className="!w-full !max-w-3xl overflow-y-auto">
        <SheetHeader>
          <SheetTitle>人工核对 · {file.original_name}</SheetTitle>
          <SheetDescription>
            对照原页核对；确认前不会改变原文，也不进入检索。
          </SheetDescription>
        </SheetHeader>
        {repairTarget && repairTarget.kind === "figure" ? (
          <FigureItem
            fileId={file.file_id}
            item={repairTarget}
            detail={figureReviewDetail}
            loading={figureReviewLoading}
            onLoad={loadFigureReviewDetail}
            onRepaired={refreshAfterRepair}
            canReviewStructure={canRepairStructure}
          />
        ) : null}
      </SheetContent>
    </Sheet>
    </>
  );
}

function Placeholder({ icon, text }: { icon: ReactNode; text: string }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border bg-white px-4 py-10 text-center text-[12px] text-[#7C8A9E]">
      {icon}
      {text}
    </div>
  );
}
