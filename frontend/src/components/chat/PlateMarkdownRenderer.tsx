"use client";

import { useCallback, useMemo, useRef } from "react";
import { type Value, serializeHtml } from "@udecode/plate";
import { createPlateEditor, Plate, PlateContent } from "@udecode/plate/react";
import { MarkdownPlugin, serializeMd } from "@udecode/plate-markdown";

const PLUGINS = [MarkdownPlugin];

export interface PlateArtifactApi {
  serializeToMarkdown: () => string;
  serializeToHtml: () => Promise<string>;
}

interface PlateMarkdownRendererProps {
  markdown: string;
  readOnly?: boolean;
  apiRef?: React.MutableRefObject<PlateArtifactApi | null>;
}

export function PlateMarkdownRenderer({
  markdown,
  readOnly = true,
  apiRef,
}: PlateMarkdownRendererProps) {
  const editor = useMemo(() => {
    const e = createPlateEditor({ plugins: PLUGINS });
    const value = e.api.markdown.deserialize(markdown);
    e.tf.setValue(value as Value);
    return e;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [markdown]);

  // Expose API via mutable ref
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
    </Plate>
  );
}
