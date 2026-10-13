"use client";

import { useEffect } from "react";
import { X } from "lucide-react";
import { AnswerSourceWorkspace } from "@/components/knowledge-sources/AnswerSourceWorkspace";
import {
  answerSourceSelections,
  knowledgeSourceForRef,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";

/**
 * 右侧「引用来源」抽屉（按用户口径把正文里引用标签的点击行为从"弹窗看原文"改成抽屉）。
 *
 * 为什么做成**非模态**右侧面板（而不是 Sheet/Dialog 那种带遮罩的弹窗）：
 *   · 核对动作要"正文和依据同屏"——遮罩会把正文压暗、还挡住继续滚动；
 *   · 与氢离子的形态一致：右侧常驻面板、点外面或 Esc 关闭；
 *   · 不抢焦点，聊天输入框还能继续用。
 *
 * 内容复用答案下方那块的展示逻辑（AnswerSourceWorkspace, variant="drawer"），所以
 * 切片、表格切片渲染、文件类型徽标、选中描边这些细节不会两套走样。
 */
export function KnowledgeSourceDrawer({
  open,
  onOpenChange,
  grounding,
  sourceRef,
  onSelectRef,
  onOpenOriginal,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  grounding?: KnowledgeGrounding | null;
  sourceRef: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
}) {
  // Esc 关闭
  useEffect(() => {
    if (!open) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onOpenChange(false);
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onOpenChange]);

  if (!open || !sourceRef) return null;

  const selected = knowledgeSourceForRef(grounding, sourceRef);
  const selections = answerSourceSelections(grounding);
  const selectedEntry = selections.find((entry) => (
    entry.sources.some((source) => source.source_ref === sourceRef)
  ));
  if (!selectedEntry) return null;

  // 抽屉里只展示"被点中的这份文档"（连同它在本次回答里被引用到的全部切片）。
  const scopedGrounding: KnowledgeGrounding = {
    status: "used",
    scope: grounding?.scope || "kb",
    sources: selectedEntry.sources,
  };

  return (
    <>
      {/* 点击面板外的空白处关闭：透明层，不压暗正文 */}
      <button
        type="button"
        aria-label="关闭引用来源"
        tabIndex={-1}
        className="fixed inset-0 z-40 cursor-default focus-visible:outline-none"
        onClick={() => onOpenChange(false)}
      />
      <aside
        role="dialog"
        aria-label="引用来源"
        data-testid="knowledge-source-drawer"
        className="fixed inset-y-0 right-0 z-50 flex w-[420px] max-w-[94vw] flex-col border-l border-[#e8edf4] bg-white shadow-[-10px_0_30px_rgba(31,42,61,0.10)]"
      >
        <header className="flex items-center gap-2 border-b border-[#eef2f8] px-4 py-3">
          <h2 className="text-[14px] font-semibold text-[#16233b]">引用来源</h2>
          <span className="text-[12px] text-[#9aa8bf]">第 {selected?.page_no ?? "-"} 页</span>
          <button
            type="button"
            aria-label="关闭"
            className="ml-auto flex size-7 items-center justify-center rounded-full text-[#7c8da8] transition-colors hover:bg-[#f2f5fa] focus-visible:outline-none"
            onClick={() => onOpenChange(false)}
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          <AnswerSourceWorkspace
            grounding={scopedGrounding}
            selectedRef={sourceRef}
            onSelectRef={onSelectRef}
            onOpenOriginal={onOpenOriginal}
            variant="drawer"
          />
        </div>
      </aside>
    </>
  );
}
