"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createSlateEditor, type Value } from "@udecode/plate";
import { createPlateEditor, Plate, PlateContent } from "@udecode/plate/react";
import { MarkdownPlugin, serializeMd } from "@udecode/plate-markdown";

// ─── Sample ─────────────────────────────────────────────────────

const SAMPLE_SMALL = `# 住院病历质控审核报告

**患者姓名**：张三
**住院号**：13599801
**审核日期**：2026年3月27日

## 审核结论

本次审核共检查 203 项，其中通过 180 项，不通过 15 项，不适用 8 项。

### 主要问题

| ID | 文书 | 字段 | 问题 | 证据 |
|----|------|------|------|------|
| CF-11 | 病案首页 | 出院时间 | 仅填写日期缺少时间 | "出院时间：2026-03-15" |
| AR-12 | 入院记录 | 主诉用词 | 使用诊断名称 | "主诉：确诊胆管细胞癌4天" |
| PR-15 | 首次病程 | 鉴别诊断 | 仅列疾病名称未分析 | "鉴别诊断：1.肝内胆管结石" |

### 统计

- 总检查项：203
- 通过：180
- 不通过：15
- 不适用：8

1. 第一步
2. 第二步
   - 子项 A
   - 子项 B
3. 第三步

> 根据《病历书写基本规范》第十二条：入院记录应在患者入院后24小时内完成。

\`\`\`json
{
  "total": 203,
  "pass": 180,
  "fail": 15,
  "na": 8
}
\`\`\`
`;

function generateLargeMarkdown(targetKB: number): string {
  const base = SAMPLE_SMALL;
  const baseSize = new TextEncoder().encode(base).length;
  const targetSize = targetKB * 1024;
  const repeats = Math.ceil(targetSize / baseSize);
  const parts: string[] = [];
  for (let i = 0; i < repeats; i++) {
    parts.push(base.replace("# 住院病历质控审核报告", `# 住院病历质控审核报告 (第${i + 1}节)`));
  }
  return parts.join("\n\n---\n\n");
}

// ─── Plugins ────────────────────────────────────────────────────

const PLUGINS = [MarkdownPlugin];

// ─── PlateViewer ────────────────────────────────────────────────

function PlateViewer({
  markdown,
  label,
  onMetrics,
}: {
  markdown: string;
  label: string;
  onMetrics?: (m: { initMs: number; sizeKB: number }) => void;
}) {
  const [ready, setReady] = useState(false);
  const t0 = useRef(performance.now());

  const editor = useMemo(() => {
    t0.current = performance.now();
    const e = createPlateEditor({ plugins: PLUGINS });
    const value = e.api.markdown.deserialize(markdown);
    e.tf.setValue(value as Value);
    return e;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [markdown]);

  useEffect(() => {
    const initMs = performance.now() - t0.current;
    const sizeKB = new TextEncoder().encode(markdown).length / 1024;
    setReady(true);
    onMetrics?.({ initMs, sizeKB });
  }, [editor, markdown, onMetrics]);

  const handleExportMd = useCallback(() => {
    const md = serializeMd(editor);
    const blob = new Blob([md], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `export-${label}.md`;
    a.click();
    URL.revokeObjectURL(url);
  }, [editor, label]);

  const handleExportHtml = useCallback(() => {
    const md = serializeMd(editor);
    const html = `<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
body { font-family: "Microsoft YaHei", Arial, sans-serif; max-width: 800px; margin: 40px auto; line-height: 1.8; color: #333; }
table { border-collapse: collapse; width: 100%; margin: 16px 0; }
th, td { border: 1px solid #ddd; padding: 8px 12px; text-align: left; }
th { background: #f5f5f5; font-weight: bold; }
pre { background: #f5f5f5; padding: 16px; border-radius: 4px; overflow-x: auto; }
code { font-family: "Courier New", monospace; }
blockquote { border-left: 4px solid #ddd; margin: 16px 0; padding: 8px 16px; color: #666; }
</style>
</head><body>${md}</body></html>`;
    const blob = new Blob([html], { type: "text/html" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `export-${label}.html`;
    a.click();
    URL.revokeObjectURL(url);
  }, [editor, label]);

  return (
    <div style={{ border: "1px solid #e5e7eb", borderRadius: 8, marginBottom: 24 }}>
      <div style={{ padding: "8px 16px", background: "#f9fafb", borderBottom: "1px solid #e5e7eb", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <span style={{ fontWeight: 600 }}>{label}</span>
        <span style={{ fontSize: 12, color: "#888" }}>{ready ? "Ready" : "Loading..."}</span>
      </div>
      <div style={{ padding: 16 }}>
        <Plate editor={editor} readOnly>
          <PlateContent style={{ minHeight: 100, maxHeight: 400, overflow: "auto", outline: "none" }} />
        </Plate>
      </div>
      <div style={{ padding: "8px 16px", borderTop: "1px solid #e5e7eb", display: "flex", gap: 8 }}>
        <button onClick={handleExportMd} style={btnStyle}>Export Markdown</button>
        <button onClick={handleExportHtml} style={btnStyle}>Export HTML</button>
      </div>
    </div>
  );
}

const btnStyle: React.CSSProperties = {
  padding: "4px 12px", borderRadius: 4, border: "1px solid #d1d5db",
  background: "white", cursor: "pointer", fontSize: 13,
};

// ─── Benchmark ──────────────────────────────────────────────────

type BenchResult = { sizeKB: number; initMs: number };

function BenchmarkSection() {
  const [results, setResults] = useState<BenchResult[]>([]);
  const [running, setRunning] = useState(false);
  const sizes = [10, 50, 100, 200];

  const run = useCallback(async () => {
    setRunning(true);
    setResults([]);
    const newResults: BenchResult[] = [];
    for (const kb of sizes) {
      const md = generateLargeMarkdown(kb);
      const actualKB = new TextEncoder().encode(md).length / 1024;
      const t0 = performance.now();
      const editor = createSlateEditor({ plugins: PLUGINS });
      const value = editor.api.markdown.deserialize(md);
      editor.tf.setValue(value as Value);
      serializeMd(editor);
      const elapsed = performance.now() - t0;
      newResults.push({ sizeKB: Math.round(actualKB), initMs: Math.round(elapsed) });
    }
    setResults(newResults);
    setRunning(false);
  }, []);

  return (
    <div style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 16, marginBottom: 24 }}>
      <h3 style={{ margin: "0 0 12px" }}>Phase 0.5: Performance Benchmark</h3>
      <p style={{ fontSize: 13, color: "#666", margin: "0 0 12px" }}>
        Measures: createSlateEditor → deserialize → serialize (no DOM rendering)
      </p>
      <button onClick={run} disabled={running} style={{ ...btnStyle, marginBottom: 12 }}>
        {running ? "Running..." : "Run Benchmark"}
      </button>
      {results.length > 0 && (
        <table style={{ borderCollapse: "collapse", width: "100%" }}>
          <thead>
            <tr>
              <th style={thStyle}>Target</th>
              <th style={thStyle}>Actual</th>
              <th style={thStyle}>Time (ms)</th>
              <th style={thStyle}>Verdict</th>
            </tr>
          </thead>
          <tbody>
            {results.map((r, i) => (
              <tr key={i}>
                <td style={tdStyle}>{sizes[i]} KB</td>
                <td style={tdStyle}>{r.sizeKB} KB</td>
                <td style={tdStyle}>{r.initMs}</td>
                <td style={tdStyle}>{r.initMs < 500 ? "✅ Fast" : r.initMs < 2000 ? "⚠️ OK" : "❌ Slow"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

const thStyle: React.CSSProperties = { border: "1px solid #ddd", padding: "6px 12px", background: "#f5f5f5", textAlign: "left", fontSize: 13 };
const tdStyle: React.CSSProperties = { border: "1px solid #ddd", padding: "6px 12px", fontSize: 13 };

// ─── Page ───────────────────────────────────────────────────────

export default function PocPlatePage() {
  const [metrics, setMetrics] = useState<Record<string, BenchResult>>({});

  return (
    <div style={{ maxWidth: 900, margin: "0 auto", padding: "24px 16px" }}>
      <h1 style={{ fontSize: 24, marginBottom: 8 }}>Plate.js PoC — Phase 0.2 / 0.3 / 0.5</h1>
      <p style={{ color: "#666", marginBottom: 24 }}>只读渲染 + 导出测试 + 性能基准</p>

      <h2 style={{ fontSize: 18, marginBottom: 12 }}>只读渲染 (Phase 0.2)</h2>
      <PlateViewer
        markdown={SAMPLE_SMALL}
        label="质控报告样本 (~1KB)"
        onMetrics={(m) => setMetrics((prev) => ({ ...prev, small: m }))}
      />
      {metrics.small && (
        <p style={{ fontSize: 13, color: "#666", marginBottom: 24 }}>
          Init: {Math.round(metrics.small.initMs)}ms | Size: {Math.round(metrics.small.sizeKB)}KB
        </p>
      )}

      <h2 style={{ fontSize: 18, marginBottom: 12 }}>导出测试 (Phase 0.3)</h2>
      <p style={{ fontSize: 13, color: "#666", marginBottom: 12 }}>
        点击上方 "Export Markdown" / "Export HTML" 下载并验证质量。
      </p>

      <h2 style={{ fontSize: 18, marginBottom: 12 }}>性能基准 (Phase 0.5)</h2>
      <BenchmarkSection />

      <div style={{ marginTop: 40, padding: 16, background: "#f0fdf4", borderRadius: 8, fontSize: 13 }}>
        <strong>Checklist:</strong>
        <ul style={{ margin: "8px 0", paddingLeft: 20 }}>
          <li>标题（h1/h2/h3）渲染层级清晰？</li>
          <li>表格有边框、对齐正确？</li>
          <li>有序/无序/嵌套列表层级正确？</li>
          <li>代码块等宽字体？</li>
          <li>引用块有缩进/左边框？</li>
          <li>中文排版无乱码？</li>
          <li>Export Markdown 下载后结构完整？</li>
          <li>Export HTML 浏览器打开样式正常？</li>
          <li>100KB 以下 benchmark &lt; 2000ms？</li>
        </ul>
      </div>
    </div>
  );
}
