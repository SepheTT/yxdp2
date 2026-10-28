"use client";

import React, { useState } from "react";
import { BookOpen, ChevronDown } from "lucide-react";
import { FileTypeBadge } from "./FileTypeBadge";
import { Button } from "@/components/ui/button";
import {
  REFERENCE_FILE_LOCATOR_LABEL,
  UNKNOWN_PAGE_LOCATOR_LABEL,
  answerSourceSelections,
  knowledgeSourceForRef,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";
import { cn } from "@/lib/utils";


/**
 * 表格切片文本 → 结构化展示（用户口径："它应该是个表格，但是吧，现在都挤在一块儿"）。
 *
 * 数据侧一张表被拆成多条切片（chunk_kind = table_caption / table_row / table_footnote），
 * 文本长这样（`document_retrieval_projection_service.py:426-446` 生成）：
 *   表题：表 7 不同 PPIs 静脉配制方法
 *   表格行：药品名称: 奥美拉唑；给药途径: 静脉滴注；溶媒选择: …
 *   表注：a. …；b. …
 * 这里把它还原成"表题 + 两列（列名 | 值）+ 表注"，**只渲染切片里已有的那一行**，
 * 不额外去取整张表（证据范围不越界），也不依赖结构对齐是否可信。
 */
type TableSliceView = {
  caption: string | null;
  pairs: Array<{ label: string; value: string }>;
  bare: string[];
  note: string | null;
};

function parseTableSlice(raw: string): TableSliceView | null {
  const text = String(raw || "");
  if (!text.includes("表格行：") && !text.startsWith("表题：")) return null;
  const view: TableSliceView = { caption: null, pairs: [], bare: [], note: null };
  for (const line of text.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    for (const part of trimmed.split(/(?=表题：|表格行：|表注：)/)) {
      const piece = part.trim();
      if (!piece) continue;
      if (piece.startsWith("表题：")) {
        view.caption = piece.slice("表题：".length).trim() || view.caption;
        continue;
      }
      if (piece.startsWith("表注：")) {
        view.note = piece.slice("表注：".length).trim() || view.note;
        continue;
      }
      if (piece.startsWith("表格行：")) {
        const body = piece.slice("表格行：".length).trim();
        for (const cell of body.split("；")) {
          const value = cell.trim();
          if (!value) continue;
          const at = value.indexOf(": ");
          if (at > 0) {
            view.pairs.push({ label: value.slice(0, at).trim(), value: value.slice(at + 2).trim() });
          } else {
            view.bare.push(value);
          }
        }
      }
    }
  }
  if (!view.caption && view.pairs.length === 0 && view.bare.length === 0 && !view.note) return null;
  return view;
}

/**
 * 引用文献块（UI v3 · 用户提供的 ChatGPT 设计图版）。
 *
 * 用户口径（2026-09-25）：
 *   - 按设计图排版：一份文献一张白底圆角卡片，左侧 PDF 徽标，标题 + 定位，
 *     右侧「查看原文」描边胶囊按钮，下面是浅灰圆角摘录盒；
 *   - **单条**的折叠箭头保留（点它展开/收起该条的摘录）；
 *   - **标题行那个"折叠整块"的箭头去掉** —— 整块始终展开；
 *   - 摘录盒里不再重复写一遍页码（页码只在卡片头出现一次）。
 *
 * 数据口径：`answerSourceSelections` 按 **document_id 分组** —— 同一份文档的多个切片
 * 归到同一张卡：页码去重后用「·」串成一行（超过 3 处显示"… 等 N 处"），摘录最多 2 条。
 */
export function AnswerSourceWorkspace({
  grounding,
  selectedRef,
  onSelectRef,
  onOpenOriginal,
  variant = "inline",
}: {
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  /** "inline" = 答案正文下方那块（带「引用文献」标题与折叠）；"drawer" = 右侧抽屉里用（无标题）。 */
  variant?: "inline" | "drawer";
}) {
  const selections = answerSourceSelections(grounding);
  // 整块折叠/展开（标题行那个 ⌃）。
  // 用户口径（2026-09-25）："所有的引用切片都要展开" —— 卡片内的切片一律常展开，
  // 所以不再保留单条的展开状态（原来只默认展开第一条）。
  const [blockOpen, setBlockOpen] = useState(true);
  if (selections.length === 0) return null;

  // 标题/徽标/卡片空白都不再是可点元素（用户口径："PDF 的标题和图标不要能点"）。
  // onSelectRef 仍由调用方传入，当前没有绑定任何点击目标（选中态由正文里的引用角标驱动）。
  void onSelectRef;

  const selected = selectedRef ? knowledgeSourceForRef(grounding, selectedRef) : null;
  const isSelectedEntry = (entry: (typeof selections)[number]) => Boolean(
    selected && entry.sources.some((source) => source.source_ref === selected.source_ref),
  );

  return (
    <section
      className={variant === "drawer" ? "" : "mt-5 border-t border-[#eef2f8] pt-[24px]"}
      aria-label="引用文献"
    >
      {/* 标题行：点它折叠/展开整块（用户口径："引用文献后面的展开图标怎么没了？" —— 加回来）。
          抽屉里用的时候（variant="drawer"）不渲染这一行 —— 抽屉自己已经有标题了。 */}
      {variant === "drawer" ? null : (
      <button
        type="button"
        className="flex w-fit items-center gap-2 text-left focus-visible:outline-none"
        onClick={() => setBlockOpen((open) => !open)}
        aria-expanded={blockOpen}
        aria-label={blockOpen ? "收起引用文献" : "展开引用文献"}
      >
        <BookOpen className="size-[17px] shrink-0 text-[#3d4d66]" aria-hidden="true" />
        <h3 className="text-[16px] font-semibold text-[#16233b]">引用文献</h3>
        <span className="text-[13px] text-[#9aa8bf]">{selections.length} 份</span>
        <ChevronDown
          className={cn(
            "size-4 shrink-0 text-[#7c8da8] transition-transform",
            blockOpen ? "rotate-180" : "rotate-0",
          )}
          aria-hidden="true"
        />
      </button>
      )}

      {/* 标题上下间距再加一档（用户口径"再加大"）：
          上方 18px → 24px，下方 14px → 20px。
          整个列表包在 blockOpen 里 —— 之前漏了这层条件，点标题行的 ⌃ 只翻转箭头、列表不动，
          用户反馈"点击收回没反应"。 */}
      {blockOpen ? (
      <ul className={variant === "drawer" ? "space-y-2.5" : "mt-[20px] space-y-2.5"}>
        {selections.map((entry, index) => {
          const activeSource = entry.sources[0] || null;
          // 一份文档 = 一张卡（数据层按 document_id 分组），卡内**逐条列它被引用到的切片**：
          // 同一份 PDF 命中第 3 页、第 10 页两个切片时，这里是两条（各自带页码），
          // 而不是出两张一模一样的 PDF 卡（用户口径："我最终想一个 PDF，一个标题就可以了，
          // 然后它里面可以装不同的切片"）。
          const slices = entry.sources
            .filter((source) => Boolean(source.excerpt))
            .map((source) => ({
              key: `${source.source_ref}:${source.page_no ?? "?"}`,
              label: source.locator_kind === "reference_file"
                ? REFERENCE_FILE_LOCATOR_LABEL
                : source.page_no !== null && source.page_no !== undefined
                ? `第 ${source.page_no} 页`
                : UNKNOWN_PAGE_LOCATOR_LABEL,
              excerpt: String(source.excerpt),
            }))
            .filter((slice, i, all) => all.findIndex((other) => other.excerpt === slice.excerpt) === i);
          const excerpts = slices.length
            ? slices.map((slice) => slice.excerpt)
            : [activeSource?.excerpt, ...entry.group.excerpts]
                .filter((excerpt, i, all): excerpt is string => Boolean(excerpt) && all.indexOf(excerpt) !== -1 && all.indexOf(excerpt) === i)
                .slice(0, 2);
          // 卡片副标题（标题下面那一行）：**永远不用页码**。写页码等于给整张卡
          // （连同卡里所有切片）定了一个页码，和"一张卡装多条切片"自相矛盾
          // （用户口径："他如果写第几页，那它不就相当于给里面后面的无数个切片定性了一个大方向吗？"
          //  → 上一版只在"多条切片"时才改文案，单条仍写页码，用户回"还是有啊"）。
          // 现在只写文档级信息：被引用几处；页码一律交给卡内每条切片自己标。
          const citedCount = entry.sources.length;
          const subtitle = `引用 ${citedCount} 处`;

          return (
            <li
              key={entry.group.key}
              className={cn(
                "rounded-[12px] border bg-white transition-colors",
                isSelectedEntry(entry) ? "border-[#cfe0fa]" : "border-[#e8edf4]",
              )}
            >
              <div className="flex items-start gap-3 p-3.5">
                {/* 文件类型徽标改用共用组件（与 PDF 预览弹窗标题前面那一枚是同一个）。
                    用户口径（2026-09-28）："标题前面的图标换成我们新做的图标，就是引用文件的图标"。 */}
                <FileTypeBadge fileName={entry.group.documentName} className="mt-0.5" />

                {/* 标题 + 副标题：**纯文本，不可点**（用户口径："PDF 的标题和图标不要能点"）。
                    展开/收起整块由上面的标题行 ⌃ 负责；卡片里唯一的操作是「查看原文」。 */}
                <div className="min-w-0">
                  {/* 标题：再减一个字号并去掉加粗（用户口径"标题和正文字号再减一下，然后标题不要加粗"）。
                      标题 14→13px 且 font-normal；定位/计数行 12px 不变；切片正文 12.5→11.5px（行高 22px）。 */}
                  <div
                    className="truncate text-[13px] font-normal leading-5 text-[#16233b]"
                    title={entry.group.documentName}
                  >
                    {entry.group.documentName}
                  </div>
                  {/* 卡片副标题永远不用页码，只写文档级信息；页码交给卡内每条切片自己标。 */}
                  <div className="mt-0.5 text-[12px] leading-4 text-[#8b98ad]">{subtitle}</div>
                </div>

                {/* 空白占位：把「查看原文」顶到右边，同时保证这段空白不接收点击 */}
                <div className="min-w-2 flex-1" aria-hidden="true" />

                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-8 gap-1.5 rounded-full border-[#d6e4fb] bg-white px-3 text-[11px] text-[#2b7cf0] hover:border-[#bcd6fa] hover:bg-[#f5f9ff] hover:text-[#2b7cf0]"
                    disabled={!onOpenOriginal || !activeSource}
                    onClick={() => {
                      // 「查看原文」只开原文（不再顺带 onSelectRef —— 否则在抽屉里点它会
                      // 既开原文弹窗、又把抽屉里的选中态改掉）。
                      if (!activeSource) return;
                      onOpenOriginal?.(activeSource.source_ref);
                    }}
                  >
                    {/* 图标按用户给的 SVG 原样内联（分享/外链样式：缺口圆环 + 右上箭头），
                        颜色改用 currentColor 跟按钮走；字号 13→12px（用户口径"字号减小"）。 */}
                    <svg
                      viewBox="0 0 1024 1024"
                      className="size-[13px] shrink-0"
                      fill="currentColor"
                      aria-hidden="true"
                      focusable="false"
                    >
                      <path d="M512 102.4a409.6 409.6 0 1 0 409.6 409.6 51.2 51.2 0 1 1 102.4 0c0 282.7776-229.2224 512-512 512S0 794.7776 0 512 229.2224 0 512 0a51.2 51.2 0 1 1 0 102.4z m230.4 0a51.2 51.2 0 1 1 0-102.4H921.6a102.4 102.4 0 0 1 102.4 102.4v179.2a51.2 51.2 0 1 1-102.4 0V148.6848l-424.6016 424.6016a51.2 51.2 0 0 1-72.3968-72.3968L823.0912 102.4H742.4z" />
                    </svg>
                    查看原文
                  </Button>
                  {/* 「查看原文」后面那个展开/收起图标已按用户口径去掉：
                      展开/收起改成点卡片左边（徽标+标题）那一块。 */}
                </div>
              </div>

              {/* 切片一律展开（用户口径："所有的引用切片都要展开"），不再有单条折叠。 */}
              <div className="px-3.5 pb-3.5">
                  {/* 用户口径（2026-09-26）："别加分隔线啊，你把两个灰色的分开不行吗？非得都挤在一个灰色的里面吗，
                      就是灰色的块儿" —— 所以"灰底 + 圆角 + 内边距"从外面这个容器**下沉到每一条切片自己**身上：
                      一条切片 = 一个灰块，块与块之间只留 10.5px 间距，不再是一个大灰块里塞两条 + 中间画线。
                      单条切片时外观与改前完全一致（还是同一个灰块）。 */}
                  <div className="space-y-3" data-testid="pi-source-excerpt">
                    {slices.length > 0 ? (
                      slices.map((slice) => {
                        // 表格切片 → 表题 + 两列（列名 | 值）+ 表注；
                        // 其它切片维持原来的整段文本。
                        const tableView = parseTableSlice(slice.excerpt);
                        return (
                          <div
                            key={slice.key}
                            className="rounded-[10px] bg-[#f8fafc] px-3.5 py-3"
                          >
                            {/* 每条切片都自带页码（副标题不写页码，所以单条时也标在切片上） */}
                            <div className="text-[11.5px] leading-4 text-[#5a6a85]">{slice.label}</div>
                            {tableView ? (
                              <div className="mt-1">
                                {tableView.caption ? (
                                  <div className="mb-1.5 text-[11.5px] font-medium leading-[18px] text-[#4a5b75]">
                                    {tableView.caption}
                                  </div>
                                ) : null}
                                {tableView.pairs.length > 0 ? (
                                  // 按**原表的方向**渲染：列名横排当表头，被引用的那一行作为一行数据
                                  // （用户口径："原表是横着排列的，但是它现在竖着排列"）。
                                  // 列多、值长，所以给个最小宽度，窄的时候横向滚动而不是挤成一竖列。
                                  <div className="overflow-x-auto">
                                    <table className="w-full min-w-[520px] border-collapse text-[11.5px] leading-[18px]">
                                      <thead>
                                        <tr>
                                          {tableView.pairs.map((pair, pairIndex) => (
                                            <th
                                              key={`${pair.label}-${pairIndex}`}
                                              scope="col"
                                              className="whitespace-nowrap border-b border-[#e4e9f0] px-2 py-1 text-left font-medium text-[#5a6a85] first:pl-0"
                                            >
                                              {pair.label}
                                            </th>
                                          ))}
                                        </tr>
                                      </thead>
                                      <tbody>
                                        <tr>
                                          {tableView.pairs.map((pair, pairIndex) => (
                                            <td
                                              key={`${pair.label}-value-${pairIndex}`}
                                              className="border-b border-[#eef2f8] px-2 py-1.5 align-top text-[#6b7a92] first:pl-0"
                                            >
                                              {pair.value}
                                            </td>
                                          ))}
                                        </tr>
                                      </tbody>
                                    </table>
                                  </div>
                                ) : null}
                                {tableView.bare.length > 0 ? (
                                  <p className="whitespace-pre-wrap text-[11.5px] leading-[20px] text-[#6b7a92]">
                                    {tableView.bare.join("；")}
                                  </p>
                                ) : null}
                                {tableView.note ? (
                                  <div className="mt-1.5 border-t border-[#e4e9f0] pt-1 text-[11px] leading-[18px] text-[#8b98ad]">
                                    表注：{tableView.note}
                                  </div>
                                ) : null}
                              </div>
                            ) : (
                              <p
                                className="mt-1 line-clamp-4 whitespace-pre-wrap text-[11.5px] leading-[22px] text-[#6b7a92]"
                                title={slice.excerpt}
                              >
                                {slice.excerpt}
                              </p>
                            )}
                          </div>
                        );
                      })
                    ) : excerpts.length > 0 ? (
                      excerpts.map((excerpt, excerptIndex) => (
                        <p
                          key={excerptIndex}
                          className={cn(
                            "rounded-[10px] bg-[#f8fafc] px-3.5 py-3",
                            "line-clamp-4 whitespace-pre-wrap text-[11.5px] leading-[22px] text-[#6b7a92]",
                          )}
                          title={excerpt}
                        >
                          {excerpt}
                        </p>
                      ))
                    ) : (
                      <p className="rounded-[10px] bg-[#f8fafc] px-3.5 py-3 text-[11.5px] leading-[22px] text-[#6b7a92]">
                        这条依据没有可展示的原文片段，点「查看原文」打开原文件。
                      </p>
                    )}
                  </div>
              </div>
            </li>
          );
        })}
      </ul>
      ) : null}
    </section>
  );
}
