"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type Value, serializeHtml } from "@udecode/plate";
import { createPlateEditor, Plate, PlateContent } from "@udecode/plate/react";
import { MarkdownPlugin, serializeMd } from "@udecode/plate-markdown";
import { PlateAIToolbar } from "./PlateAIToolbar";

const PLUGINS = [MarkdownPlugin];

export interface PlateArtifactApi {
  serializeToMarkdown: () => string;
  serializeToHtml: () => Promise<string>;
}

interface PlateMarkdownRendererProps {
  markdown: string;
  readOnly?: boolean;
  enableAI?: boolean;
  apiRef?: React.MutableRefObject<PlateArtifactApi | null>;
  onContentDirty?: () => void;
}

export function PlateMarkdownRenderer({
  markdown,
  readOnly = true,
  enableAI = false,
  apiRef,
  onContentDirty,
}: PlateMarkdownRendererProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const initializedRef = useRef(false);
  const editor = useMemo(() => {
    const e = createPlateEditor({ plugins: PLUGINS });
    const value = e.api.markdown.deserialize(markdown);
    e.tf.setValue(value as Value);
    initializedRef.current = false;
    return e;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [markdown]);

  const handleChange = useCallback(() => {
    // Skip the initial onChange fired by Plate on mount
    if (!initializedRef.current) {
      initializedRef.current = true;
      return;
    }
    onContentDirty?.();
  }, [onContentDirty]);

  if (apiRef) {
    apiRef.current = {
      serializeToMarkdown: () => serializeMd(editor),
      serializeToHtml: () => serializeHtml(editor, { stripDataAttributes: true, stripClassNames: true }),
    };
  }

  return (
    <div ref={containerRef}>
      <Plate editor={editor} readOnly={readOnly} onChange={handleChange}>
        <PlateContent
          className="outline-none prose prose-sm max-w-none
            prose-headings:font-semibold prose-headings:text-foreground
            prose-p:text-foreground prose-p:leading-relaxed
            prose-strong:text-foreground
            prose-table:w-full prose-table:table-fixed prose-table:border-collapse
            prose-th:border prose-th:border-border prose-th:bg-muted prose-th:px-3 prose-th:py-1.5 prose-th:text-left prose-th:text-sm prose-th:font-medium
            prose-th:break-words prose-td:border prose-td:border-border prose-td:px-3 prose-td:py-1.5 prose-td:text-sm prose-td:break-words
            prose-code:bg-muted prose-code:rounded prose-code:px-1 prose-code:py-0.5 prose-code:text-sm prose-code:font-mono prose-code:break-words
            prose-pre:bg-muted prose-pre:rounded-md prose-pre:p-4 prose-pre:whitespace-pre-wrap prose-pre:break-words
            prose-blockquote:border-l-4 prose-blockquote:border-muted-foreground/30 prose-blockquote:pl-4 prose-blockquote:italic
            prose-li:text-foreground"
          style={{ minHeight: readOnly ? undefined : 200 }}
        />
        {!readOnly && enableAI && (
          <SelectionAIBridge editor={editor} containerRef={containerRef} />
        )}
      </Plate>
    </div>
  );
}

// ─── Selection bridge ───────────────────────────────────────────
// Fixes:
// [P1] Save Slate selection at mouseup time, restore it before replace
// [P2] Only listen to mouseup within the editor container

interface SelectionState {
  text: string;
  contextBefore: string;
  contextAfter: string;
  position: { top: number; left: number };
  slateSelection: { anchor: { path: number[]; offset: number }; focus: { path: number[]; offset: number } };
}

function SelectionAIBridge({
  editor,
  containerRef,
}: {
  editor: ReturnType<typeof createPlateEditor>;
  containerRef: React.RefObject<HTMLDivElement | null>;
}) {
  const [selection, setSelection] = useState<SelectionState | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const handleMouseUp = () => {
      setTimeout(() => {
        const domSelection = window.getSelection();
        if (!domSelection || domSelection.isCollapsed || !domSelection.toString().trim()) {
          setSelection(null);
          return;
        }

        // [P2] Verify the selection is inside this editor container
        const range = domSelection.getRangeAt(0);
        if (!container.contains(range.commonAncestorContainer)) {
          // Selection is outside the editor — ignore
          return;
        }

        // [P1] Capture the current Slate selection so we can restore it later
        const slateSelection = editor.selection;
        if (!slateSelection) {
          setSelection(null);
          return;
        }

        const selectedText = domSelection.toString();
        const rect = range.getBoundingClientRect();

        // Context: text in the same block, before/after selection
        const ancestor = range.commonAncestorContainer;
        const fullText = ancestor.textContent || "";
        const selStart = fullText.indexOf(selectedText);
        const contextBefore = selStart > 0
          ? fullText.slice(Math.max(0, selStart - 200), selStart)
          : "";
        const contextAfter = fullText.slice(
          selStart + selectedText.length,
          selStart + selectedText.length + 200,
        );

        setSelection({
          text: selectedText,
          contextBefore,
          contextAfter,
          position: {
            top: rect.bottom + window.scrollY + 4,
            left: Math.max(8, rect.left + window.scrollX),
          },
          slateSelection: JSON.parse(JSON.stringify(slateSelection)), // deep copy
        });
      }, 50);
    };

    // [P2] Listen only on the editor container, not document
    container.addEventListener("mouseup", handleMouseUp);
    return () => container.removeEventListener("mouseup", handleMouseUp);
  }, [editor, containerRef]);

  // [P1] Replace using the persisted Slate selection, not the current DOM selection
  const handleReplace = useCallback(
    (newText: string) => {
      if (!selection?.slateSelection) return;
      // Restore the saved selection, then replace
      editor.tf.setSelection(selection.slateSelection);
      editor.tf.delete();
      editor.tf.insertText(newText);
      setSelection(null);
    },
    [editor, selection],
  );

  const handleCancel = useCallback(() => {
    setSelection(null);
  }, []);

  if (!selection) return null;

  return (
    <PlateAIToolbar
      selectedText={selection.text}
      contextBefore={selection.contextBefore}
      contextAfter={selection.contextAfter}
      position={selection.position}
      onReplace={handleReplace}
      onCancel={handleCancel}
    />
  );
}
