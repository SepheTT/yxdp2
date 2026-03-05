# Word 文档导出功能计划

## Context

用户希望 Skill 能生成带格式的 Word 文档，通过 Artifact 面板预览并直接导出。分两阶段：Phase 1 前端通用 HTML→Word 导出（快速可用），Phase 2 后端 python-docx 精确生成（高保真）。

## 现有基础

- ArtifactPanel 已支持 HTML iframe 预览（`type: "html"`，CSP 沙箱）
- 已有下载按钮（Blob API，当前仅导出原始 HTML/代码文本）
- 后端有 Markdown 导出（`report_service.py`），无 docx 能力
- 前后端均无 docx 相关依赖

## Phase 1: Artifact 面板通用 HTML→Word 导出（前端）

### 思路

LLM 输出 HTML → Artifact 面板 iframe 预览 → 点"导出 Word" → 前端 `html-to-docx` 转换 → 下载 .docx

### 新增依赖

```bash
cd frontend && npm install html-to-docx
```

> `html-to-docx`（npm）：接受 HTML 字符串，输出 .docx Buffer。支持表格、标题、粗体、列表、图片(base64)。比 `html-docx-js` 更活跃。

### 修改文件

**`frontend/src/components/chat/ArtifactPanel.tsx`**

1. 在 Header 操作按钮区（现有 Copy / Download / Close 旁），当 `data.type === "html"` 时新增 **"导出 Word"** 按钮（`FileText` 图标）
2. 点击触发 `handleExportWord()`：

```typescript
import htmlToDocx from "html-to-docx";

const handleExportWord = useCallback(async () => {
  const htmlContent = `
    <!DOCTYPE html>
    <html><head><meta charset="utf-8"></head>
    <body>${displayCode}</body></html>
  `;
  const blob = await htmlToDocx(htmlContent, null, {
    table: { row: { cantSplit: true } },
    footer: false,
    header: false,
  });
  const url = URL.createObjectURL(blob as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${data.title || "document"}.docx`;
  a.click();
  URL.revokeObjectURL(url);
}, [data, displayCode]);
```

3. 仅在 `data.type === "html"` 时显示此按钮

### 验证

1. 在 Chat 中让 AI 生成 HTML 内容 → 打开 Artifact 面板 → 看到 iframe 预览
2. 点击"导出 Word" → 浏览器下载 .docx
3. 用 Word/WPS 打开 → 格式（表格、标题、粗体）保留
4. `data.type === "code"` 时不显示 Word 导出按钮

---

## Phase 2: 后端 python-docx 精确生成（Skill 专属）

### 思路

Skill 配置 `output_format: "docx"` → 后端 python-docx 生成 → 返回下载 URL → 前端 Artifact 面板显示预览 + 下载

### 新增依赖

```bash
cd backend && pip install python-docx
```

添加到 `backend/pyproject.toml` dependencies。

### 新增文件

**`backend/app/services/docx_service.py`**

```python
from docx import Document
from docx.shared import Inches, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH
import io

def generate_docx_from_structured(data: dict) -> bytes:
    """从结构化数据生成 Word 文档。

    data 格式：
    {
        "title": "文档标题",
        "sections": [
            {"type": "heading", "level": 1, "text": "..."},
            {"type": "paragraph", "text": "...", "bold": false},
            {"type": "table", "headers": [...], "rows": [[...], ...]},
            {"type": "list", "items": ["...", "..."]},
        ]
    }
    """
    doc = Document()
    # ... 遍历 sections 生成对应元素
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def generate_docx_from_html(html: str) -> bytes:
    """从 HTML 字符串生成 Word 文档（使用 python-docx + html 解析）。"""
    # 解析 HTML 标签，映射到 docx 元素
    ...
```

### 修改文件

**`backend/app/api/v1/skill_studio.py`**（或新建 `docx_export.py` 路由）

新增端点：
```
POST /api/v1/skill-studio/export-docx
Body: { "html": "<html>...", "title": "文档名" }
Response: application/vnd.openxmlformats-officedocument.wordprocessingml.document
```

或者让 `test_skill_prompt` 工具在 skill 配置 `output_format: "docx"` 时，自动将 LLM 输出转为 docx 并返回下载 URL。

**`backend/app/api/v1/files.py`**

新增 GET 端点用于下载生成的文件：
```
GET /api/v1/files/{file_id}/download
```

### Skill 配置扩展

在 `output_schema` 中新增可选字段：
```json
{
  "source": "prompt_editor",
  "model_config": {...},
  "output_format": "docx",  // 新增："text" (默认) | "html" | "docx"
  "docx_template": "default" // 可选：Word 模板名
}
```

### 前端对接

当 skill 的 output_format 为 "docx" 时：
1. 测试/运行结果包含 `download_url` 字段
2. Artifact 面板展示 HTML 预览（LLM 输出的 HTML 版本）
3. 下载按钮直接拉取后端生成的 .docx 文件

### 验证

1. 创建一个 output_format="docx" 的 skill
2. 测试运行 → 后端生成 .docx → 前端显示 HTML 预览 + Word 下载按钮
3. 下载的 .docx 格式精确（字体、表格边框、页眉页脚）
4. 普通 skill（无 output_format）行为不变

## 优先级

- **Phase 1**：1-2 小时，改动小（仅 ArtifactPanel + 1 个 npm 包），立即可用
- **Phase 2**：需要更多设计（模板系统、结构化输出格式），可后续迭代
- 建议先做 Phase 1，用户反馈后再决定 Phase 2 的具体方案
