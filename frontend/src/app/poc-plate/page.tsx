"use client";

import { useMemo, useRef, useState } from "react";
import { type Value } from "@udecode/plate";
import { createPlateEditor, Plate, PlateContent } from "@udecode/plate/react";
import { MarkdownPlugin, serializeMd } from "@udecode/plate-markdown";
import { PlateMarkdownRenderer, type PlateArtifactApi } from "@/components/chat/PlateMarkdownRenderer";

const PLUGINS = [MarkdownPlugin];

const SAMPLE = `# 住院病历质控审核报告

**患者姓名**：张三
**住院号**：13599801

## 审核结论

本次审核共检查 203 项，其中通过 180 项，不通过 15 项，不适用 8 项。整体病历质量较好，但入院记录和首次病程记录存在若干规范性问题需要整改。

### 主要问题

1. **入院记录**：主诉使用诊断名称代替症状描述，不符合《病历书写基本规范》要求
2. **首次病程记录**：鉴别诊断不够充分，仅列疾病名称未逐一分析排除依据
3. **知情同意书**：手术同意书缺少患者签名日期

### 改进建议

建议临床科室加强病历书写培训，重点关注主诉规范性和鉴别诊断充分性。质控部门应定期抽查并反馈整改情况。

| ID | 文书 | 字段 | 问题 |
|----|------|------|------|
| CF-11 | 病案首页 | 出院时间 | 仅填写日期缺少时间 |
| AR-12 | 入院记录 | 主诉用词 | 使用诊断名称 |
| PR-15 | 首次病程 | 鉴别诊断 | 仅列疾病名称未分析 |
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

      <h2 style={{ fontSize: 16, marginBottom: 8 }}>Test B: WYSIWYG + AI 编辑（选中文字弹出 AI 工具栏）</h2>
      <div style={{ border: "2px solid #22c55e", borderRadius: 8, padding: 12, marginBottom: 32, minHeight: 150 }}>
        <PlateMarkdownRenderer apiRef={apiRef} markdown={SAMPLE} readOnly={false} enableAI />
      </div>

      <p style={{ fontSize: 13, color: "#666" }}>
        蓝色框：纯编辑。绿色框：编辑 + 选中文字弹出 AI 工具栏（改写/扩写/翻译/修正）。
      </p>
    </div>
  );
}
