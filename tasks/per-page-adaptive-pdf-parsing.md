# Plan: 按页自适应 PDF 解析（文档分区解析）

> 让系统自动识别 PDF 每一页的特征，按页分配最合适的解析引擎，
> 而非整份文件用同一个引擎。

## 问题

当前 PDF 解析是"一个文件一个引擎"：管理员选了 GLM-OCR 就全部走 GLM-OCR，选了 legacy 就全部走 legacy。但一份 200 页病历里：
- 前几页是入院记录（纯文本，pymupdf 就够）
- 中间有用药医嘱表格（需要 ODL 做结构化提取）
- 某些页是扫描的手写病程记录（需要 GLM-OCR 做 OCR）
- 后面大量检验报告（系统生成，pymupdf 就够）

全部走 GLM-OCR 浪费时间和 API 调用；全部走 pymupdf 则表格和扫描件质量差。

## 目标

pymupdf 能处理好的页不浪费资源，表格页用 ODL，扫描页用 GLM-OCR。自动判断，不需要用户指定。

## 设计思路

### 三步流水线

```
Step 1: pymupdf 快速预扫描（毫秒级，全部页）
  ↓ 每页产出：文本量、文本位置分布、是否有图片、页面元信息
  ↓
Step 2: 页面分类器（按规则判断每页类型）
  ↓ 输出：每页标记为 text / table / scan / blank
  ↓
Step 3: 按类型分发到对应引擎，合并结果
  - text 页 → 直接用 Step 1 的 pymupdf 结果
  - table 页 → 批量送 ODL（利用 pages 参数指定页码范围）
  - scan 页 → 批量送 GLM-OCR（只渲染这些页）
  - blank 页 → 跳过
```

### Step 1: pymupdf 预扫描

对每页提取以下特征（pymupdf 原生支持，不需要额外依赖）：

```python
import fitz
doc = fitz.open(path)
for page in doc:
    text = page.get_text("text")
    blocks = page.get_text("dict")["blocks"]  # 文本块位置信息
    images = page.get_images()                  # 嵌入图片列表
    drawings = page.get_drawings()              # 线条/矩形（表格线）

    features = {
        "char_count": len(text.strip()),
        "block_count": len(blocks),
        "image_count": len(images),
        "has_table_lines": _detect_table_lines(drawings),
        "text_coverage": _calc_text_coverage(blocks, page.rect),
    }
```

### Step 2: 页面分类规则

| 条件 | 分类 | 引擎 |
|------|------|------|
| `char_count > 200` 且无表格线 | text | pymupdf（已有结果） |
| `char_count > 50` 且有表格线或多列布局 | table | ODL |
| `char_count < 50` 且有图片 | scan | GLM-OCR |
| `char_count < 10` 且无图片 | blank | 跳过 |
| `char_count < 50` 且无图片 | sparse | GLM-OCR（可能是扫描件但 pymupdf 没检测到图片） |

阈值需要根据实际病历样本调优。

### Step 3: 分发与合并

**ODL 调用：** 利用 `pages` 参数只处理表格页
```python
# 假设表格页是 3,5,8-12
convert(input_path=path, output_dir=tmpdir, format="markdown,json", pages="3,5,8-12")
```

**GLM-OCR 调用：** 修改 `vlm_ocr.py` 只渲染指定页
```python
# 只渲染 scan 页的 PNG，发送 VLM API
for page_idx in scan_page_indices:
    page = doc[page_idx]
    pix = page.get_pixmap(dpi=200)
    ...
```

**合并：** 按页码顺序合并三种引擎的结果到统一的 `ParseResult`

```python
# 最终每页标记来源
pages = [
    {"page_no": 1, "text": "...", "source": "pymupdf"},
    {"page_no": 2, "text": "...", "source": "pymupdf"},
    {"page_no": 3, "text": "| 药品 | 剂量 |...", "source": "opendataloader"},
    {"page_no": 4, "text": "...", "source": "vlm_ocr"},
    ...
]
```

## 集成点

### 在 pdf_router.py 中新增 strategy

```python
# 新增第四种 strategy
if parse_strategy == "adaptive":
    return _route_adaptive(path)
```

管理员可在设置页选择 `adaptive`（自适应），或保持现有三种单引擎模式。

### 运行时约束

| 引擎 | API 容器 | Worker 容器 |
|------|---------|------------|
| pymupdf（预扫描） | ✅ | ✅ |
| ODL（表格页） | ❌ 需 Java | ✅ |
| GLM-OCR（扫描页） | ✅ 远程 API | ✅ |

**API 容器限制：** adaptive 模式在 API 容器中，表格页会降级到 pymupdf（ODL 不可用）。完整的自适应解析需要在 worker 容器中运行。

## 预期效果（200 页病历示例）

| 页面范围 | 内容 | 分类 | 引擎 | 耗时 |
|---------|------|------|------|------|
| 1-5 | 病案首页、入院记录 | text | pymupdf | ~0 |
| 6-10 | 医嘱表格 | table | ODL | ~5 秒 |
| 11-15 | 手写病程记录 | scan | GLM-OCR | ~10 秒 |
| 16-40 | 其他临床记录 | text | pymupdf | ~0 |
| 41-200 | 检验报告 | text | pymupdf | ~0 |
| **合计** | | | | **~15 秒** |

对比现有方案：
- 全部 GLM-OCR：200 页 × 2-4 秒 = **7-13 分钟**
- 全部 pymupdf：**毫秒级**，但表格和扫描件质量差
- 自适应：**~15 秒**，每页用最合适的引擎

## 实现步骤

1. 实现 pymupdf 页面特征提取（`_extract_page_features`）
2. 实现页面分类器（`_classify_pages`），用真实病历样本调优阈值
3. 修改 `vlm_ocr.py` 支持指定页码列表（当前只支持前 N 页）
4. 修改 `opendataloader_parser.py` 传入 `pages` 参数
5. 实现结果合并逻辑
6. 在 `pdf_router.py` 新增 `adaptive` strategy
7. 前端设置页新增选项
8. 测试：用不同类型的病历 PDF 验证分类准确率和解析质量

## 前置条件

- 病例审核已接入引擎路由（✅ 已完成，PR #24）
- 需要收集几份典型病历 PDF 作为分类器调优样本
- ODL 完整支持需要 review 迁移到 worker 容器（或 API 容器装 Java）

## 风险

- 页面分类器的阈值需要调优，错分会导致质量下降
- 多引擎调用增加了复杂度和潜在故障点
- ODL 在 API 容器不可用，adaptive 模式在 API 容器中不完整
