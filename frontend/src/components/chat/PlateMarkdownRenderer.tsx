"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { type Value, serializeHtml } from "@udecode/plate";
import { createPlateEditor, Plate, PlateContent, useEditorRef } from "@udecode/plate/react";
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
}

export function PlateMarkdownRenderer({
  markdown,
  readOnly = true,
  enableAI = false,
  apiRef,
}: PlateMarkdownRendererProps) {
  const editor = useMemo(() => {
    const e = createPlateEditor({ plugins: PLUGINS });
    const value = e.api.markdown.deserialize(markdown);
    e.tf.setValue(value as Value);
    return e;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [markdown]);

  if (apiRef) {
    apiRef.current = {
      serializeToMarkdown: () => serializeMd(editor),
      serializeToHtml: () => serializeHtml(editor, { stripDataAttributes: true, stripClassNames: true }),
    };
  }

  return (
    <Plate editor={editor} readOnly={readOnly}>
      <PlateContent
        className="outline-none prose prose-sm max-w-none dark:prose-invert
          prose-headings:font-semibold prose-headings:text-foreground
          prose-p:text-foreground prose-p:leading-relaxed
          prose-strong:text-foreground
          prose-table:border-collapse
          prose-th:border prose-th:border-border prose-th:bg-muted prose-th:px-3 prose-th:py-1.5 prose-th:text-left prose-th:text-sm prose-th:font-medium
          prose-td:border prose-td:border-border prose-td:px-3 prose-td:py-1.5 prose-td:text-sm
          prose-code:bg-muted prose-code:rounded prose-code:px-1 prose-code:py-0.5 prose-code:text-sm prose-code:font-mono
          prose-pre:bg-muted prose-pre:rounded-md prose-pre:p-4
          prose-blockquote:border-l-4 prose-blockquote:border-muted-foreground/30 prose-blockquote:pl-4 prose-blockquote:italic
          prose-li:text-foreground"
        style={{ minHeight: readOnly ? undefined : 200 }}
      />
      {!readOnly && enableAI && <SelectionAIBridge editor={editor} />}
    </Plate>
  );
}

// ─── Selection bridge: monitors text selection and shows AI toolbar ───

function SelectionAIBridge({ editor }: { editor: ReturnType<typeof createPlateEditor> }) {
  const [selection, setSelection] = useState<{
    text: string;
    contextBefore: string;
    contextAfter: string;
    position: { top: number; left: number };
  } | null>(null);

  useEffect(() => {
    const handleMouseUp = () => {
      // Small delay to let browser finalize selection
      setTimeout(() => {
        const domSelection = window.getSelection();
        if (!domSelection || domSelection.isCollapsed || !domSelection.toString().trim()) {
          setSelection(null);
          return;
        }

        const selectedText = domSelection.toString();
        const range = domSelection.getRangeAt(0);
        const rect = range.getBoundingClientRect();

        // Get context: text before and after selection in the same block
        const container = range.commonAncestorContainer;
        const fullText = container.textContent || "";
        const selStart = selectedText ? fullText.indexOf(selectedText) : 0;
        const contextBefore = selStart > 0 ? fullText.slice(Math.max(0, selStart - 200), selStart) : "";
        const contextAfter = fullText.slice(selStart + selectedText.length, selStart + selectedText.length + 200);

        setSelection({
          text: selectedText,
          contextBefore,
          contextAfter,
          position: {
            top: rect.bottom + window.scrollY + 4,
            left: Math.max(8, rect.left + window.scrollX),
          },
        });
      }, 50);
    };

    document.addEventListener("mouseup", handleMouseUp);
    return () => document.removeEventListener("mouseup", handleMouseUp);
  }, []);

  const handleReplace = useCallback((newText: string) => {
    // Replace current selection with AI result using Plate API
    const domSelection = window.getSelection();
    if (domSelection && !domSelection.isCollapsed) {
      // Use insertText to replace selection via Slate
      editor.tf.delete();
      editor.tf.insertText(newText);
    }
    setSelection(null);
  }, [editor]);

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
