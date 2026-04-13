"use client";

import { useCallback, useMemo, useRef } from "react";
import dynamic from "next/dynamic";
import { useTheme } from "next-themes";
import { Badge } from "@/components/ui/badge";
import { EditorState } from "@codemirror/state";
import { EditorView, ViewPlugin, Decoration, ViewUpdate } from "@codemirror/view";
import { oneDark } from "@codemirror/theme-one-dark";
import type { DecorationSet } from "@codemirror/view";
import { autocompletion, CompletionContext } from "@codemirror/autocomplete";
import type { CompletionResult } from "@codemirror/autocomplete";

// ─── Types ───────────────────────────────────────────────────────────

type PromptEditorProps = {
  value: string;
  onChange: (val: string) => void;
  variables: { key: string; label: string }[];
};

// ─── Variable Highlighting ───────────────────────────────────────────

const VAR_RE = /\{\{(\w+)\}\}/g;

const varMark = Decoration.mark({ class: "cm-variable-tag" });

function buildDecorations(view: EditorView): DecorationSet {
  const builder: { from: number; to: number; deco: typeof varMark }[] = [];
  for (const { from, to } of view.visibleRanges) {
    const text = view.state.doc.sliceString(from, to);
    let m: RegExpExecArray | null;
    VAR_RE.lastIndex = 0;
    while ((m = VAR_RE.exec(text)) !== null) {
      builder.push({
        from: from + m.index,
        to: from + m.index + m[0].length,
        deco: varMark,
      });
    }
  }
  builder.sort((a, b) => a.from - b.from);
  return Decoration.set(builder.map((b) => b.deco.range(b.from, b.to)));
}

const variableHighlighter = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet;
    constructor(view: EditorView) {
      this.decorations = buildDecorations(view);
    }
    update(update: ViewUpdate) {
      if (update.docChanged || update.viewportChanged) {
        this.decorations = buildDecorations(update.view);
      }
    }
  },
  { decorations: (v) => v.decorations }
);

// ─── Theme ───────────────────────────────────────────────────────────

const lightEditorTheme = EditorView.theme({
  "&": {
    fontSize: "14px",
    border: "1px solid var(--border)",
    borderRadius: "8px",
    minHeight: "320px",
  },
  "&.cm-focused": {
    outline: "none",
    borderColor: "var(--border-loud)",
  },
  ".cm-content": {
    padding: "12px",
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
  },
  ".cm-line": {
    lineHeight: "1.6",
  },
  ".cm-variable-tag": {
    background: "var(--info-bg)",
    color: "var(--info)",
    borderRadius: "3px",
    padding: "1px 4px",
    fontWeight: "500",
  },
  ".cm-scroller": {
    overflow: "auto",
  },
});

const darkEditorTheme = EditorView.theme(
  {
    "&": {
      fontSize: "14px",
      border: "1px solid var(--border)",
      borderRadius: "8px",
      minHeight: "320px",
    },
    "&.cm-focused": {
      outline: "none",
      borderColor: "var(--border-loud)",
    },
    ".cm-content": {
      padding: "12px",
      fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
    },
    ".cm-line": {
      lineHeight: "1.6",
    },
    ".cm-variable-tag": {
      background: "var(--info-bg)",
      color: "var(--info)",
      borderRadius: "3px",
      padding: "1px 4px",
      fontWeight: "500",
    },
    ".cm-scroller": {
      overflow: "auto",
    },
  },
  { dark: true }
);

// ─── Raw Component (needs DOM) ───────────────────────────────────────

function PromptEditorRaw({ value, onChange, variables }: PromptEditorProps) {
  const viewRef = useRef<EditorView | null>(null);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const { forcedTheme, resolvedTheme } = useTheme();
  const isDark = (forcedTheme ?? resolvedTheme) === "dark";

  // Autocompletion source
  const completionSource = useCallback(
    (context: CompletionContext): CompletionResult | null => {
      // Look for `{{` before cursor
      const word = context.matchBefore(/\{\{\w*/);
      if (!word) return null;
      // Only trigger after `{{`
      if (word.text.length < 2 || !word.text.startsWith("{{")) return null;
      return {
        from: word.from + 2, // after `{{`
        options: variables.map((v) => ({
          label: v.key,
          detail: v.label,
          apply: `${v.key}}}`,
        })),
      };
    },
    [variables]
  );

  // Build extensions (memoized on variable keys + theme)
  const varKeys = variables.map((v) => v.key).join(",");
  const extensions = useMemo(
    () => [
      EditorView.lineWrapping,
      isDark ? darkEditorTheme : lightEditorTheme,
      ...(isDark ? [oneDark] : []),
      variableHighlighter,
      autocompletion({
        override: [completionSource],
        activateOnTyping: true,
      }),
      EditorView.updateListener.of((update: ViewUpdate) => {
        if (update.docChanged) {
          onChangeRef.current(update.state.doc.toString());
        }
      }),
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [varKeys, isDark]
  );

  // Create / recreate editor
  const lastValueRef = useRef(value);
  const containerCallback = useCallback(
    (node: HTMLDivElement | null) => {
      if (!node) {
        viewRef.current?.destroy();
        viewRef.current = null;
        return;
      }
      // Destroy old view if exists
      viewRef.current?.destroy();

      const state = EditorState.create({
        doc: value,
        extensions,
      });
      const view = new EditorView({ state, parent: node });
      viewRef.current = view;
      lastValueRef.current = value;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [extensions]
  );

  // Sync external value changes
  if (viewRef.current && value !== lastValueRef.current) {
    const view = viewRef.current;
    const currentDoc = view.state.doc.toString();
    if (currentDoc !== value) {
      view.dispatch({
        changes: { from: 0, to: currentDoc.length, insert: value },
      });
    }
    lastValueRef.current = value;
  }

  // Insert variable at cursor
  const insertVariable = useCallback((key: string) => {
    const view = viewRef.current;
    if (!view) return;
    const cursor = view.state.selection.main.head;
    const insert = `{{${key}}}`;
    view.dispatch({
      changes: { from: cursor, insert },
      selection: { anchor: cursor + insert.length },
    });
    view.focus();
  }, []);

  return (
    <div className="space-y-2">
      {/* Variable tag bar */}
      {variables.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          <span className="text-xs text-muted-foreground leading-6">可用变量:</span>
          {variables.map((v) => (
            <Badge
              key={v.key}
              variant="secondary"
              className="cursor-pointer hover:bg-info-bg hover:text-info-fg transition-colors text-xs"
              onClick={() => insertVariable(v.key)}
            >
              {`{{${v.key}}}`}
              {v.label && (
                <span className="ml-1 text-muted-foreground/70 font-normal">
                  {v.label}
                </span>
              )}
            </Badge>
          ))}
        </div>
      )}
      {/* CodeMirror container */}
      <div ref={containerCallback} />
    </div>
  );
}

// ─── Dynamic Export (SSR disabled) ───────────────────────────────────

const PromptEditorDynamic = dynamic(
  () => Promise.resolve(PromptEditorRaw),
  { ssr: false }
);

export { PromptEditorRaw };
export default PromptEditorDynamic;
