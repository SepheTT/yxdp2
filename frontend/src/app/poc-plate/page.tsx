"use client";

import { useMemo, useRef, useState } from "react";
import { type Value } from "@udecode/plate";
import { createPlateEditor, Plate, PlateContent } from "@udecode/plate/react";
import { MarkdownPlugin, serializeMd } from "@udecode/plate-markdown";
import { PlateMarkdownRenderer, type PlateArtifactApi } from "@/components/chat/PlateMarkdownRenderer";

const PLUGINS = [MarkdownPlugin];

const SAMPLE = `# 测试标题

这是一段**加粗**文本。

- 列表项 1
- 列表项 2

| 列A | 列B |
|-----|-----|
| 1   | 2   |
`;

export default function PocPlatePage() {
  // ─── Test A: inline Plate（之前确认可编辑）────────────────
  const editorA = useMemo(() => {
    const e = createPlateEditor({ plugins: PLUGINS });
    e.tf.setValue(e.api.markdown.deserialize(SAMPLE) as Value);
    return e;
  }, []);

  // ─── Test B: PlateMarkdownRenderer 组件 ────────────────────
  const apiRef = useRef<PlateArtifactApi>(null);

  return (
    <div style={{ maxWidth: 800, margin: "0 auto", padding: 24 }}>
      <h1 style={{ fontSize: 20, marginBottom: 24 }}>Plate 编辑对比测试</h1>

      <h2 style={{ fontSize: 16, marginBottom: 8 }}>Test A: 内联 Plate（应该可编辑）</h2>
      <div style={{ border: "2px solid #3b82f6", borderRadius: 8, padding: 12, marginBottom: 32, minHeight: 150 }}>
        <Plate editor={editorA} readOnly={false}>
          <PlateContent style={{ outline: "none" }} />
        </Plate>
      </div>

      <h2 style={{ fontSize: 16, marginBottom: 8 }}>Test B: PlateMarkdownRenderer 组件（测试中）</h2>
      <div style={{ border: "2px solid #22c55e", borderRadius: 8, padding: 12, marginBottom: 32, minHeight: 150 }}>
        <PlateMarkdownRenderer apiRef={apiRef} markdown={SAMPLE} readOnly={false} />
      </div>

      <p style={{ fontSize: 13, color: "#666" }}>
        分别点击蓝色框和绿色框里的文字，看哪个能编辑。
      </p>
    </div>
  );
}
