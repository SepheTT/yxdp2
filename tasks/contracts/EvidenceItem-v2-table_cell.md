# EvidenceItem v2 / table_cell — 执行契约

> 状态：**aligned-with-TermsLock-v1（第 18 轮 lint pass，2026-05-09）**
> 日期：2026-05-09
> 来源：v3 plan 第 10 轮 P0-γ（证据链回接）+ 第 11 轮 P0-iii（merge 契约）+ 第 12 轮 P0-iii（reviewer 指出"是 evidence 模型小迁移，不是改 2 个节点"）
> 依赖：通过 GraphState 间接读 SelectedSkillSnapshot v1 / LaunchContract v2
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **cell preview 双 route 同步**：TermsLock §8 要求 4 处 Literal（skill_runs.py + reviews.py + api.ts buildReviewDocumentSourceMetaPath + resolver）同步加 `"table_cell"`；正文 §6.6.1 仅写 skill_runs 的部分需扩展
> - **source_id URL 编码**：base64url 编码 sheet_name 之外，URL 路径传输时仍需 `encodeURIComponent`（§3.1.1 待补）
>
> 上游 plan：`tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md`（已封顶为方向草案）

---

## §1 目的与范围

### 1.1 为什么必须先钉死这份契约

v3 plan 第 10/11/12 轮反复改证据链，每轮都说"补 2 个节点"，每轮 reviewer 都指出还有遗漏：
- 第 10 轮：补 retrieve_evidence + bind_evidence
- 第 11 轮：bind_evidence 不能 replace，要按 source_kind 分流
- 第 12 轮：reviewer 实测发现 retrieve_evidence:724/964 仍是覆盖；tools/bind_evidence:105 只识 kb/case，缺 table_cell；evidence_utils.py:11 只识 KB/CASE

**根因**：evidence 是穿过 retrieve / bind / persist / guardrail / renderer 五层的对象。加 source_kind="table_cell" 不是单点改动，而是数据模型小迁移。第 12 轮 reviewer 说："这不是只改两个节点，是证据模型的一次小迁移"。

EvidenceItem v2 必须把以下问题一次性闭合：
- 5 层 + 1 持久化层全部识别 table_cell
- engine 输出 evidence 不被 retrieve/bind 覆盖
- guardrail 真要求"table_cell ≥ 1 AND kb_chunk ≥ 1"（非 insufficient finding）
- evidence_links 表加 provenance_json 列且**持久化路径**真写

### 1.2 范围

**In scope**：
- runtime evidence dict schema（v1 → v2 字段扩展）
- source_kind enum 扩展（加 table_cell）
- evidence_links 表 schema（加 provenance_json 列）
- 5 层流转契约：engine 写 → retrieve append → bind merge → persist → guardrail 校验
- evidence_utils source_kind 识别集合
- tools/bind_evidence source_kind 解析

**Out of scope**：
- KB 文档 / chunk 内部结构（KB 域 schema）
- chart_qc case file 内部结构
- evidence 渲染层 UI 细节（仅约定字段名 / 跳转契约）→ 见 v3 plan §6.4
- DDI yaml 内部结构（DDI 是 rule 域，不是 evidence 域）

---

## §2 v1 vs v2 schema 对比

### 2.1 v1 现状

**runtime evidence dict（实测从 retrieve_evidence + bind_evidence 出来的样子）**：

```json
{
  "evidence_id": "...",
  "_evidence_source": "kb" | "case",            // 内部派生（私有字段）
  "source_kind": "kb_chunk" | "chart_section",  // tools/bind_evidence:80-126 写
  "source_id": "...",
  "source_chunk_id": "...",
  "source_scope": "kb" | "case",
  "doc_title": "...",
  "doc_version": "...",
  "page_no": "...",
  "paragraph_id": "...",
  "quote_text": "...",
  "anchor_owner_kind": "...",
  "anchor_owner_id": "..."
}
```

**evidence_links 表（实测 database_pg.py:952-985）**：

| 列 | 类型 | 用途 |
|---|---|---|
| evidence_id | str | PK |
| finding_id | str | FK to findings |
| doc_title / doc_version / page_no / paragraph_id / quote_text | text | 渲染 |
| source_scope / source_kind / source_id / source_chunk_id | text | 引用解析 |
| retrieval_score | float | retrieve 阶段 |
| is_cross_domain | bool | KB cross-domain |
| source_subkind | text | 细分（primary / fallback / cross_row）|
| chart_document_id / chart_section_id | text | case path |
| kb_chunk_id | text | kb path |
| anchor_owner_kind / anchor_owner_id | text | finding 锚点 |
| created_at | timestamp | 审计 |

**v1 已有索引**：`idx_evidence_links_source_ref (source_kind, source_id)` ✓

**source_kind 识别集合（实测 evidence_utils.py:10-11）**：

```python
_KB_SOURCE_KINDS = {"kb", "kb_chunk", "kb_doc"}
_CASE_SOURCE_KINDS = {"case", "chart", "chart_document", "chart_section"}
# ❌ 没有 _TABLE_CELL_SOURCE_KINDS
```

**source_kind 派生（实测 tools/bind_evidence.py:117-121）**：

```python
source = _chunk_source(chunk)  # 即 _evidence_source or source_scope
if source == "kb":
    source_kind = str(source_kind or "kb")
elif source == "case":
    source_kind = str(source_kind or "case")
# ❌ 没有 elif source == "table_cell" 路径
```

### 2.2 v2 扩展

**v2 evidence dict 新增字段**（**第 13 轮 P0-3 修订：source_scope 归 case-sensitive**）：

```json
{
  // === v1 沿用 ===
  "evidence_id": "...",
  "_evidence_source": "kb" | "case" | "table_cell",   // v2 加 table_cell
  "source_kind": "kb_chunk" | "chart_section" | "table_cell",  // v2 加 table_cell
  "source_id": "f_xxx:Sheet1:J5",                     // v2 table_cell 时用 composite key（**第 13 轮 P2-13 加 base64url 编码 sheet_name，见 §3.1.1**）
  "source_chunk_id": null,                            // v2 table_cell 时为 null
  "source_scope": "kb" | "case",                       // **第 13 轮 P0-3 修正**：table_cell 必须归 source_scope="case"（PHI 受控），**不**新增 "table" 枚举
  // doc_title / doc_version 等 v1 字段沿用

  // === v2 新增 ===
  "provenance": {
    "row_idx": 5,                          // 1-based row index in original sheet
    "sheet_name": "处方点评工作表",
    "col_letter": "J",                     // Excel 列字母
    "col_name": "frequency",               // 标准化后字段名
    "raw_value": "bid",                    // 原始单元格值
    "merged_from_coord": "I5:J5",          // 如来自合并单元格
    "unmerged_from": "I5",                 // unmerge 后实际取值的位置
    "evidence_subtype": "primary" | "fallback" | "cross_row"
  }
}
```

**evidence_links 表 v2 修订**：

```sql
ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS provenance_json TEXT;
-- 不加新索引；按 source_kind + source_id 现有复合索引检索 cell evidence
```

**v2 evidence_utils source_kind 识别集合（修订 evidence_utils.py:10-11）**（**第 14 轮 P1-6 收口决策**：与 §4.6 / §5.6 同步——table_cell 归 _CASE_SOURCE_KINDS，**不**新建 _TABLE_CELL_SOURCE_KINDS）：

```python
_KB_SOURCE_KINDS = {"kb", "kb_chunk", "kb_doc"}
_CASE_SOURCE_KINDS = {"case", "chart", "chart_document", "chart_section", "table_cell"}  # v2: 加 table_cell（PHI 受控）
# ❌ 不新增 _TABLE_CELL_SOURCE_KINDS（第 14 轮 P1-6：分裂源头）
```

**v2 tools/bind_evidence 派生（修订 tools/bind_evidence.py:112-126）**：

```python
if source == "kb":
    source_kind = str(source_kind or "kb")
elif source == "case":
    source_kind = str(source_kind or "case")
elif source == "table_cell":  # v2 新增
    source_kind = str(source_kind or "table_cell")
```

### 2.3 v1 → v2 兼容矩阵

| 场景 | v1 行为 | v2 行为 | 兼容性 |
|---|---|---|---|
| KB-only finding（chart_qc / NL skill）| ✓ 通过 | ✓ 通过 | 完全兼容 |
| Case-only finding（chart_qc）| ✓ 通过 | ✓ 通过 | 完全兼容 |
| 混合 KB + Case finding | ✓ 通过 | ✓ 通过 | 完全兼容 |
| Table-cell + KB finding（PPI table batch）| ❌ table_cell 被 fallback 当 "kb" 或 "case" 处理 | ✓ 显式 table_cell 路径 | v2 新支持 |
| Table-cell only finding | ❌ 同上 | guardrail blocked（要求 KB ≥ 1）| v2 新行为 |
| 已存 evidence_links 行（v1 写入，无 provenance_json）| - | provenance_json IS NULL，渲染时降级（不显示 cell anchor）| 兼容 |

### 2.4 evidence_kind 业务语义层（reviewer P2-3 + 第 8 轮 P0-4）

evidence_kind 是 v2 业务层抽象，**通过 source_kind + provenance.evidence_subtype 派生**，不是新字段：

| 业务 evidence_kind | source_kind | provenance.evidence_subtype | provenance.* 必填字段 |
|---|---|---|---|
| `kb_evidence` | `kb_chunk` | - | -（v1 字段足够）|
| `case_evidence` | `chart_section` / `chart_document` | - | -（v1 字段足够）|
| `table_cell_evidence` | `table_cell` | `primary` / `fallback` / `cross_row` | row_idx / sheet_name / col_letter / raw_value |
| `reasoning_evidence` | `reasoning`（v3 plan §5.9 提，本契约**不实现 V0**）| - | chain_of_thought |

**V0 范围**：仅 kb_evidence + case_evidence + table_cell_evidence；reasoning_evidence 留待未来。

---

## §3 字段语义详解

### 3.1 source_kind 完整 enum（v2）

| source_kind | 业务含义 | source_id 格式 | source_chunk_id 格式 | provenance 必填？ |
|---|---|---|---|---|
| `kb_chunk` | KB 文档片段 | kb_chunk_id | 同 source_id | ❌ 不填 |
| `kb_doc` | KB 文档级（非 chunk）| kb_doc_id | null | ❌ 不填 |
| `chart_section` | 病历段落 | chart_section_id | chart_chunk_id | ❌ 不填 |
| `chart_document` | 病历整文 | chart_document_id | null | ❌ 不填 |
| `case` | case 通用 | case_id（legacy）| null | ❌ 不填 |
| `table_cell` | 表格单元格 | `{file_id}:{sheet_name_b64u}:{cell_coord}`（**sheet 段必须 base64url 编码**，详见下文规范）| null | ✅ **必填** |

**source_id composite key 规则（table_cell only，**第 13 轮 P2-13 加编码规范**）**：

格式：`{file_id}:{sheet_name_b64u}:{cell_coord}`

- file_id：来自 `state["files"][i].file_id`（已是 URL-safe）
- **sheet_name_b64u**（**第 13 轮 P2-13**）：原始 sheet 名经 base64url **无填充**编码（防止冒号/空格/中文破坏 source_id 解析、URL 路径、索引查询）
  - 示例：sheet_name="处方点评工作表" → b64u("处方点评工作表".encode("utf-8")) = "5aSE5pa554K56K-E5bel5L2c6KGo"
  - 示例：sheet_name="Sheet 1" → b64u("Sheet 1".encode("utf-8")) = "U2hlZXQgMQ"
- cell_coord：Excel 列字母 + 行号（如 J5），不是 (row, col) 数字 tuple；冒号在 cell_coord 中绝不会出现（合法字符仅 A-Z + 数字）

**完整示例**：`f_abc123:5aSE5pa554K56K-E5bel5L2c6KGo:J5`

**解析规则**：split by ":" 严格 3 段（file_id / sheet_b64u / cell_coord）；任一段缺失 → 数据损坏；sheet_b64u 不可逆解码 → 数据损坏。

**不允许的格式**：
- ❌ `f_abc:Sheet 1:J5`（裸 sheet 名，含空格）
- ❌ `f_abc:工作表:数据:J5`（sheet 名含冒号 → 4 段歧义）
- ❌ `f_abc:Sheet1:row5col10`（cell_coord 不是 Excel 字母）

**provenance.sheet_name** 仍存原始 sheet 名（不编码），用于 UI 渲染；source_id 用编码后版本。

### 3.2 provenance dict 完整 schema（table_cell only）

```typescript
type Provenance = {
  // 必填字段
  row_idx: number;              // 1-based，对应 Excel 行号
  sheet_name: string;
  col_letter: string;           // Excel 列字母（A/B/.../AA/...）
  raw_value: string;            // 原始单元格值（脱敏前），用于 UI 高亮回显

  // 可选字段
  col_name?: string;            // 标准化后字段名（match column_mapping）
  merged_from_coord?: string;   // 来自合并单元格时的源范围（如 "I5:J5"）
  unmerged_from?: string;       // unmerge 后实际取值的位置（如 "I5"）
  evidence_subtype: "primary" | "fallback" | "cross_row";
};
```

**evidence_subtype 语义**：
- `primary`：finding 直接命中本 cell（如"剂量超出"对应 dose 列 cell）
- `fallback`：cell 是 patient grouping 派生证据（如 patient_id 列）
- `cross_row`：finding 跨多行（如重复用药命中"同一通用名 ≥2 条"，evidence 是该通用名所有 row 的 cell）

**冻结点**：parse_table → extract_table_facts 阶段写入；entries 进入 finding 后**不可改**；持久化时 json.dumps 写 evidence_links.provenance_json 列。

### 3.3 三层 source_kind 的并列关系

evidence_links 一行只有一个 source_kind，**没有 hybrid evidence**。一个 finding 可挂多条 evidence_links 行：

```
finding "重复用药命中：奥美拉唑 7 天内 2 条"
  ├── evidence_links row 1: source_kind=table_cell, source_id=f_xxx:Sheet1:J5, provenance={row_idx: 5, raw_value: "奥美拉唑"}
  ├── evidence_links row 2: source_kind=table_cell, source_id=f_xxx:Sheet1:J7, provenance={row_idx: 7, raw_value: "奥美拉唑"}
  └── evidence_links row 3: source_kind=kb_chunk, source_id=kb_chunk_xxx, source_chunk_id=...（指向"重复用药定义" KB 段）
```

guardrail 要求一个 finding 同时挂 ≥1 条 table_cell + ≥1 条 kb_chunk（非 insufficient finding，runtime_adapter=clinical_table_batch 时）。

---

## §4 流转契约（5 层）

### 4.1 Layer 1: engine 写 `_evidence_candidates`

**位置**：`backend/app/graph/nodes/run_prescription_review_engine.py`（v3 plan §5.6 新建）

**契约**：

```python
def run_prescription_review_engine(state):
    findings = []
    for patient in state["table_patient_facts"]:
        for rule_hit in engine.evaluate_patient(patient):
            finding = {
                "finding_id": ...,
                "review_type": "ppi_medication_review",
                "rule_id": rule_hit.rule_id,
                "finding_type": "rule_hit",  # 不是 insufficient_info
                "_evidence_candidates": [
                    # v2: engine 直接写 table_cell evidence（不经 retrieve）
                    {
                        "_evidence_source": "table_cell",
                        "source_kind": "table_cell",
                        # 第 14 轮 P1-5 + 第 15 轮 P1-5：source_id 必须 base64url 编码 sheet_name（§3.1.1）
                        "source_id": f"{patient.file_id}:{base64.urlsafe_b64encode(cell.sheet.encode()).rstrip(b'=').decode()}:{cell.coord}",
                        "source_chunk_id": None,
                        # 第 13 轮 P0-3 + 第 14/15 轮收口：必须 source_scope="case"（PHI 受控）
                        # 不能写 source_scope="table"——会绕过 review_service.py:2535 shared-safe 过滤器
                        "source_scope": "case",
                        "provenance": {
                            "row_idx": cell.row,
                            "sheet_name": cell.sheet,
                            "col_letter": cell.col_letter,
                            "col_name": cell.col_name,
                            "raw_value": cell.raw_value,
                            "evidence_subtype": "primary",
                        },
                    },
                ],
                # 非 evidence 字段：rule 引用用于 retrieve 阶段抓 KB，不占用 source_kind enum。
                "_rule_refs": [rule.rule_id],
            }
            findings.append(finding)
    state["findings"] = findings
    return state
```

**禁条款**：
- ❌ engine 不直接写 `finding["evidence"]`（这是 bind_evidence 的输出）
- ❌ engine 不查 KB（KB 由 retrieve_evidence 阶段抓）
- ❌ engine 写入的 table_cell evidence 不可缺 provenance.row_idx / sheet_name / col_letter / raw_value（dump 时缺 → blocked）

### 4.2 Layer 2: retrieve_evidence append（不覆盖）

**位置**：`backend/app/graph/nodes/retrieve_evidence.py:724 + :964`

**v1 现状（实测）**：

```python
# line 724
finding["_evidence_candidates"] = citation_hits   # ← 直接覆盖

# line 964
finding["_evidence_candidates"] = selected_hits   # ← 直接覆盖
```

**v2 修订（核心）**：

```python
# line 724
existing = finding.get("_evidence_candidates") or []
finding["_evidence_candidates"] = existing + citation_hits  # ← append

# line 964
existing = finding.get("_evidence_candidates") or []
finding["_evidence_candidates"] = existing + selected_hits  # ← append
```

**契约**：
- retrieve_evidence 必须 **append**，不能 replace
- engine 阶段写的 table_cell evidence 必须保留
- retrieve 阶段抓的 KB chunk 是 source_kind=kb_chunk 类型，append 后混合
- `insufficient finding` 跳过 retrieve（保持 v1 行为）

### 4.3 Layer 3: bind_evidence merge（按 source_kind 分流）

**位置**：`backend/app/graph/nodes/bind_evidence.py:24-50`

**v1 现状（实测 line 34）**：

```python
def bind_evidence_node(state):
    for finding in state.get("findings", []):
        candidates = finding.pop("_evidence_candidates", [])
        evidence = bind_evidence(finding=finding, evidence_chunks=candidates)
        finding["evidence"] = evidence  # ← 直接 replace
```

**v2 修订**：

```python
def bind_evidence_node(state):
    for finding in state.get("findings", []):
        candidates = finding.pop("_evidence_candidates", [])

        # v2 P0-iii: 按 source_kind 分流，merge 不 replace
        table_cell_evidence = [c for c in candidates if c.get("source_kind") == "table_cell"]
        non_table_cell = [c for c in candidates if c.get("source_kind") != "table_cell"]

        # KB / CASE evidence 走原 bind 逻辑（去重 / 排序 / score）
        bound_kb_case = bind_evidence(finding=finding, evidence_chunks=non_table_cell)

        # table_cell evidence 直接 pass-through（已带完整 provenance，不需要 retrieve / score）
        # 但仍要走最小校验：必须有 provenance + source_id
        validated_table_cell = []
        for tc in table_cell_evidence:
            if not tc.get("provenance"):
                continue
            if not tc.get("source_id"):
                continue
            validated_table_cell.append(tc)

        finding["evidence"] = validated_table_cell + bound_kb_case
```

**关键约束**：
- v2 bind_evidence merge **不依赖 chunks 顺序**——table_cell 永远在前 + KB / CASE 在后（或随便顺序，但 evidence_links 写入顺序 evidence_idx 是 1-based）
- table_cell 在 bind 阶段**不参与 score / 排序**（已有 row provenance，无歧义）
- KB / CASE 仍走原 bind logic（去重 / score / cross-domain tagging）

### 4.4 Layer 4: tools/bind_evidence 加 table_cell 路径

**位置**：`backend/app/tools/bind_evidence.py:112-126`（_resolve_source_reference 函数）

**v1 现状**：

```python
def _resolve_source_reference(chunk):
    source = _chunk_source(chunk)
    source_kind = chunk.get("source_kind")
    source_id = chunk.get("source_id")
    source_chunk_id = chunk.get("source_chunk_id")
    if source == "kb":
        source_kind = str(source_kind or "kb")
    elif source == "case":
        source_kind = str(source_kind or "case")
    return (
        str(source_kind).strip() or None if source_kind is not None else None,
        source_id,
        source_chunk_id,
    )
```

**v2 修订**：

```python
def _resolve_source_reference(chunk):
    source = _chunk_source(chunk)
    source_kind = chunk.get("source_kind")
    source_id = chunk.get("source_id")
    source_chunk_id = chunk.get("source_chunk_id")
    if source == "kb":
        source_kind = str(source_kind or "kb")
    elif source == "case":
        source_kind = str(source_kind or "case")
    elif source == "table_cell":  # v2 新增
        source_kind = str(source_kind or "table_cell")
        # table_cell evidence 的 source_id 是 composite key，source_chunk_id=None
    return (
        str(source_kind).strip() or None if source_kind is not None else None,
        source_id,
        source_chunk_id,
    )
```

**注**：实际上 table_cell 走 §4.3 的 pass-through 路径，不会进 _resolve_source_reference（那是 KB / CASE 的 chunk 解析逻辑）。但**为防御性兼容**，仍补 elif 分支——如果某天 engine 把 table_cell evidence 误传进 KB candidates 列表，至少不会被错标为 source_kind="kb"。

### 4.5 Layer 5: _persist_findings 写 evidence_links.provenance_json

**位置**：`backend/app/graph/workflow.py:_persist_findings (~line 643)`

**v1 现状（实测）**：

```python
INSERT INTO evidence_links(
  evidence_id, finding_id, doc_title, doc_version,
  page_no, paragraph_id, quote_text, source_scope,
  source_kind, source_id, source_chunk_id, retrieval_score,
  is_cross_domain, source_subkind, chart_document_id, chart_section_id,
  kb_chunk_id, anchor_owner_kind, anchor_owner_id, created_at
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
```

**v2 修订**：

```sql
-- v2 加列
ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS provenance_json TEXT;
```

```python
# _persist_findings INSERT 加 provenance_json
INSERT INTO evidence_links(
  evidence_id, finding_id, ...,
  anchor_owner_kind, anchor_owner_id, created_at,
  provenance_json                              -- v2 新增
) VALUES (%s, %s, ..., %s, %s, %s, %s)
# 值：从 evidence["provenance"] json.dumps；非 table_cell 时 None
provenance_json_value = (
    json.dumps(evidence["provenance"], ensure_ascii=False)
    if evidence.get("provenance") else None
)
```

**v1 兼容性**：
- 已存 evidence_links 行 provenance_json IS NULL → UI 渲染时降级（不显示 cell anchor）
- 不需要 backfill 历史 evidence_links 行（无 table_cell 历史数据）

### 4.6 Layer 6（额外）: evidence_utils 把 table_cell 归入 _CASE_SOURCE_KINDS（**第 13 轮 P0-3 修订**）

**位置**：`backend/app/graph/evidence_utils.py:10-11`

**v1 现状**：

```python
_KB_SOURCE_KINDS = {"kb", "kb_chunk", "kb_doc"}
_CASE_SOURCE_KINDS = {"case", "chart", "chart_document", "chart_section"}
```

**v2 修订（关键）**：**table_cell 归入 _CASE_SOURCE_KINDS**（与 PHI shared-safe 视图一致，详见 §5.4）

```python
_KB_SOURCE_KINDS = {"kb", "kb_chunk", "kb_doc"}
_CASE_SOURCE_KINDS = {"case", "chart", "chart_document", "chart_section", "table_cell"}  # v2: table_cell 归 case-sensitive
```

`normalize_evidence_source_scope()` 修订：

```python
def normalize_evidence_source_scope(item):
    raw_scope = str(item.get("source_scope") or "").strip().lower()
    if raw_scope in _KB_SOURCE_KINDS:
        return "kb"
    if raw_scope in _CASE_SOURCE_KINDS:
        return "case"      # table_cell 也归 case
    raw_kind = str(item.get("source_kind") or "").strip().lower()
    if raw_kind in _KB_SOURCE_KINDS:
        return "kb"
    if raw_kind in _CASE_SOURCE_KINDS:
        return "case"      # table_cell 在 _CASE_SOURCE_KINDS 里，自动归 case
    return raw_kind
```

**为什么不新增 _TABLE_CELL_SOURCE_KINDS**：
- 第 13 轮 reviewer 指出：source_scope="table" 会让 review_service.py:2535 的 shared-safe 过滤器（仅剔除 case）保留 table_cell evidence → **PHI 泄露事故**
- 解决方案：table_cell 在所有需要 PHI 受控的语境下与 case 同等对待——shared-safe 视图剔除 / 导出审计 / RBAC 检查 / preview 权限
- 业务层区分（kb_evidence / case_evidence / table_cell_evidence）通过 `source_kind` 字段读，**不**通过 source_scope 区分（source_scope 是 PHI 敏感度轴）

`is_valid_evidence()` / 类似 validity 函数：table_cell 通过 _CASE_SOURCE_KINDS 自动识别，不需额外修改。

---

## §5 guardrail 契约（**第 13 轮 P0-4 大修：3 处真实落点 + 现有分层 gate 不削弱**）

### 5.0 现有 v1 guardrail 实测（reviewer 第 13 轮指出 + 第 14 轮 P0-3 节点顺序修正）

**第 14 轮 P0-3 关键修正**：

实测 v1 graph 节点顺序（workflow.py:409-413）：
```
assess_findings → postprocess_findings → evaluate_catalog_shadow → aggregate_findings → generate_report
```

→ G2 (postprocess_findings) 在 G3 (aggregate_findings) **之前**，不是之后。原契约写"G3 已校验过"是错的。**clinical_table_batch v2 路径会旁路 `assess_findings_with_llm`**，但 G2/G3 的相对顺序不变：`bind_evidence → postprocess_findings → evaluate_catalog_shadow → aggregate_findings → generate_table_batch_report`。

实测 _persist_findings 持久化语义（workflow.py:559 + :624）：
- 看 `1 if item.get("blocked", False) else 0`（**finding["blocked"]** 布尔字段，不是 finding["status"]="blocked"）
- 派生 evidence_status：`"anchored" / "blocked" / "needs_evidence" / "observation_unanchored"`（_evidence_status_for_finding line 559）
- 派生规则：finding["blocked"]=True → "blocked"；finding 含 evidence → "anchored"；else "needs_evidence"

→ 所以 v2 guardrail 必须**写 finding["blocked"]=True**（不是 status="blocked"）才能正确持久化为 evidence_status="blocked"。


v1 现有 evidence gate 是 **分层 gate**（不是我之前简化的"非 insufficient 只要 KB"）：

**位置**：`backend/app/graph/nodes/aggregate_findings.py:200+ _apply_evidence_gate`

```python
def _apply_evidence_gate(finding):
    """Layered evidence gate for all finding types."""
    ft = finding.get("finding_type")
    rl = finding.get("risk_level")
    has_case, has_kb = _has_case_and_kb_evidence(finding)

    if ft == "issue":
        if rl == "high":
            # 要求 medication（target_medication）+ case + kb 三源
            if medication and has_case and has_kb:
                return None
            # 否则降级到 needs_plan/medium，含 reason
        if rl == "medium":
            # 要求 case + kb 两源
        if rl == "low":
            # 要求 case 或 kb
    if ft == "needs_plan":
        # 要求 case
```

**v2 必须不削弱现有分层 gate**——只在 `_has_case_and_kb_evidence` 中接纳 table_cell evidence 计入 has_case（因为 §4.6 已把 table_cell 归 _CASE_SOURCE_KINDS）。

### 5.1 v2 guardrail 三处真实落点（**第 13 轮 P0-4**）

reviewer 指出契约 §5.2 写"位置：apply_guardrails.py"是错的——**当前 graph 没这个节点**。v1 实际链路是 `bind_evidence → assess_findings → aggregate_findings`（workflow.py:336 + :402-413）；v2 table_batch 链路必须旁路 `assess_findings`，但仍在 `bind_evidence / postprocess_findings / aggregate_findings` 三处落 guardrail。

v2 guardrail 必须接入**现有 3 处**：

| # | 位置 | 改动 |
|---|---|---|
| G1 | `backend/app/graph/nodes/bind_evidence.py:24-50` `bind_evidence_node` | 在 §4.3 merge 后加最小校验：candidate 含 table_cell 但 provenance 缺关键字段 → drop（不进 finding["evidence"]）|
| G2 | `backend/app/graph/nodes/finding_postprocess.py` `check_evidence_integrity` 或类似 | 加分层校验扩展（runtime_adapter=clinical_table_batch 时强化要求）|
| G3 | `backend/app/graph/nodes/aggregate_findings.py:200+ _apply_evidence_gate` | **不动现有分层 gate**；仅修订 `_has_case_and_kb_evidence` helper 让 table_cell 计入 has_case（与 §4.6 evidence_utils 同步）|

### 5.2 G3 修订：_has_case_and_kb_evidence helper 接纳 table_cell

```python
# v2 修订 _has_case_and_kb_evidence（aggregate_findings.py 内部 helper）
def _has_case_and_kb_evidence(finding):
    evidence = finding.get("evidence") or []
    has_case = False
    has_kb = False
    for e in evidence:
        scope = normalize_evidence_source_scope(e)  # 来自 evidence_utils（§4.6）
        if scope == "case":   # v2: table_cell 通过 _CASE_SOURCE_KINDS 归 "case"
            has_case = True
        elif scope == "kb":
            has_kb = True
    return has_case, has_kb
```

**关键**：v2 不改 _apply_evidence_gate 的分层逻辑（high → medication+case+kb；medium → case+kb；low → case 或 kb）；只让 table_cell 通过 evidence_utils 自动归 case。

### 5.3 G1 修订：bind_evidence 加 table_cell 最小校验

```python
def bind_evidence_node(state):
    for finding in state.get("findings", []):
        candidates = finding.pop("_evidence_candidates", [])
        table_cell_evidence = []
        for tc in [c for c in candidates if c.get("source_kind") == "table_cell"]:
            # 最小校验：必须有 provenance + source_id 三段格式
            if not tc.get("provenance"):
                continue
            if not tc.get("source_id") or tc["source_id"].count(":") != 2:
                continue
            prov = tc["provenance"]
            if not all(prov.get(k) for k in ("row_idx", "sheet_name", "col_letter", "raw_value")):
                continue
            table_cell_evidence.append(tc)

        non_table_cell = [c for c in candidates if c.get("source_kind") != "table_cell"]
        bound_kb_case = bind_evidence(finding=finding, evidence_chunks=non_table_cell)
        finding["evidence"] = table_cell_evidence + bound_kb_case
```

校验失败的 table_cell candidate 不进 evidence；后续 G3 _apply_evidence_gate 按"无 case 证据"处理（按现有分层 gate 自动降级）。

### 5.4 G2 修订：finding_postprocess 加 PPI 强化校验（**第 14 轮 P0-3 修正：写 finding["blocked"] 而非 status**）

**节点顺序**：v1 是 `assess_findings → postprocess_findings (G2) → evaluate_catalog_shadow → aggregate_findings (G3)`；v2 table_batch 必须是 `bind_evidence → postprocess_findings (G2) → evaluate_catalog_shadow → aggregate_findings (G3)`，不得调用 `assess_findings_with_llm`。

→ G2 在 G3 **之前**——v2 在 G2 加的 PPI 专属校验先执行；G3 现有分层 gate 后执行。两者协同：
- G2 强制要求 PPI table batch finding 含 ≥1 table_cell（缺 → blocked）
- G3 已有的分层 gate（high → medication+case+kb；medium → case+kb；...）后执行；table_cell 因 §4.6 归 _CASE_SOURCE_KINDS 自动计入 has_case

```python
# postprocess_findings (finding_postprocess.py) 加分支
def check_evidence_integrity_v2(finding, runtime_adapter):
    # PPI table batch 专属强化（先于 G3 _apply_evidence_gate 执行）
    if runtime_adapter != "clinical_table_batch":
        return None  # 不动现有路径

    if finding.get("finding_type") in ("insufficient_info", "insufficient"):
        return None

    evidence = finding.get("evidence") or []
    has_table_cell = any(e.get("source_kind") == "table_cell" for e in evidence)

    if not has_table_cell:
        # 第 14 轮 P0-3：写 finding["blocked"] = True（_persist_findings 看这个字段）
        finding["blocked"] = True
        finding["block_reason"] = "evidence_missing_table_cell_for_table_batch"
        return "blocked"

    # KB 要求由 G3 _apply_evidence_gate 处理（finding["blocked"] 由 G3 写入或 downgrade）
    return None
```

**关键持久化语义**（第 14 轮 P0-3 修正）：
- 写 `finding["blocked"] = True`（_persist_findings:624 看 `1 if item.get("blocked", False) else 0`）
- 写 `finding["block_reason"] = "..."`（用于审计）
- **不**写 `finding["status"]`（不存在此字段；持久化派生 evidence_status="blocked"）
- 派生 `_evidence_status_for_finding` 自动得 "blocked"（因 finding.blocked=True）

**v1 行为保留**：v2 在 PPI table batch 路径加严，但对 chart_qc / NL skill 路径**完全不动**（现有 _apply_evidence_gate 行为保留；现有 finding["blocked"] 写入路径不变）。

### 5.5 reasoning_evidence 不算 evidence（V0）

V0 不接受 source_kind="reasoning" 充当 KB 或 table_cell 替代——guardrail 只数 KB / CASE（含 table_cell）两类。

### 5.6 PHI shared-safe / 导出 / 审计契约（**第 13 轮 P0-3 强制修补**）

**事实约束**（reviewer 第 13 轮实测）：
- `review_service.py:2535` shared-safe 视图过滤逻辑：`kb_only = [e for e in finding["evidence"] if e.get("source_scope") != "case"]`
- v1 行为：剔除 source_scope=="case"，**保留** kb / 其他
- 如果 v2 把 table_cell 标 source_scope="table"（reviewer 之前我们的草案），过滤器 **保留 table** → **PHI 泄露事故**（处方原文、诊断、医生信息暴露）

**v2 决策（与 §4.6 同源）**：source_scope="case" 是 PHI 受控边界轴；table_cell 必须归 "case"，让所有现有 PHI 过滤器自动生效。

**5.6.1 受 PHI 过滤的 5 处**（v2 覆盖范围）：

| # | 位置 | v1 行为 | v2 行为 |
|---|---|---|---|
| P1 | `review_service.py:2535 _build_shared_safe_view` | 剔除 source_scope=="case" | 自动剔除 table_cell（source_scope="case"，§3.2）|
| P2 | 报告 PDF 导出 | 已剔除 case evidence | 自动剔除 table_cell |
| P3 | 审计 access_type | case_evidence_view | **新增** table_cell_preview（§6.6.2）；V0 不定义 export/raw_view |
| P4 | RBAC 权限 | _can_view_raw_phi 控制 case | table_cell 走同样权限路径（owner / admin）|
| P5 | provenance.raw_value | 直接存（脱敏前）| 渲染层用 `mask_*` helper（v3 plan PoC-5 + §5.10）二次脱敏；存储层不脱敏（审计需要原值） |

**5.6.2 raw_value 脱敏分层契约**：

| 层 | 是否脱敏 | 理由 |
|---|---|---|
| evidence_links.provenance_json 存储 | ❌ 不脱敏 | 审计追溯需原值；DB 行级权限保护 |
| GET /{run_id}/document-sources/table_cell/{source_id}/meta API 返回（**第 14 轮 P1-9 + 第 15 轮 P1-6 修正路径**：用现有 endpoint，不新建 /cell-preview）| ❌ 不脱敏 | run owner / admin 才可访问，PHI 受控 |
| shared-safe view（前端 / 跨用户分享）| ✅ 整条 evidence 剔除 | source_scope="case" 自动剔除 |
| 报告 PDF 内嵌 evidence quote_text | ⚠️ raw_value **不**直接渲染；UI 展示 cell anchor + cell preview link | 不在 PDF 内嵌 raw_value，避免脱敏遗漏 |
| 审计日志 metadata_json | ✅ 仅记 source_id（不记 raw_value）| 审计回放走 cell-preview API |

### 5.7 shared-safe 过滤器与 fail-closed 强化（**第 14 轮 P1-7 修正**）

**事实约束**（reviewer 第 14 轮）：
- `review_service.py:2535` shared-safe 过滤器看**字面** `e.get("source_scope") != "case"`，**不**调 `normalize_evidence_source_scope()`
- 这意味着如果 bind / persist 阶段 table_cell evidence 没有严格写 source_scope="case"（写错或漏），过滤器会保留它 → PHI 泄露

**v2 fail-closed 强化（双保险）**：

1. **bind / persist 阶段强制写 source_scope="case"**（**主防线**）：
   - bind_evidence (§4.3) 处理 table_cell candidate 时强制设 `evidence["source_scope"] = "case"`
   - tools/bind_evidence._resolve_source_reference (§4.4) 同步：source == "table_cell" → 强制 source_scope="case"
   - _persist_findings (§4.5) 持久化前再校验：source_kind="table_cell" 但 source_scope ≠ "case" → drop（**不写入 evidence_links**）+ 写 warning 日志

2. **shared-safe 过滤器加防御层**（**辅防线**）：
   - 修订 `review_service.py:2535` 改读 `normalize_evidence_source_scope(e)` 而非 `e.get("source_scope")`
   - 这样即使 bind / persist 出 bug 写错 source_scope，shared-safe 仍能通过 normalize 把 source_kind="table_cell" 归 "case" 剔除

3. **bind 时的 fail-closed 校验**：
   ```python
   # bind_evidence_node (§4.3) 加最后一道
   for evidence in finding["evidence"]:
       if evidence.get("source_kind") == "table_cell":
           if evidence.get("source_scope") != "case":
               # 严重错误：table_cell 必须 source_scope=case
               logger.error(f"table_cell evidence missing source_scope=case: {evidence}")
               # 拒绝该 evidence（不进 finding）
               raise EvidenceContractError("table_cell_must_be_source_scope_case")
   ```

**第 14 轮 P1-7 关键决策**：双保险（主防线 + 辅防线 + fail-closed 校验）；不依赖任一单点。原 v2 草案"现有 shared-safe 无需修改"过满，必须加防御层。

---

## §6 v1 → v2 migration

### 6.1 不需要 backfill 历史 evidence_links 行

历史 finding 都是 KB / CASE evidence，没有 table_cell。provenance_json IS NULL 是合法状态。

### 6.2 5 层修改的部署顺序

部署顺序（避免半路 break 现有 chart_qc / NL 路径）：

| 顺序 | 改动 | 风险 |
|---|---|---|
| 1 | DDL: ADD COLUMN provenance_json | 低 |
| 2 | evidence_utils 把 table_cell 加进 _CASE_SOURCE_KINDS（**第 14 轮 P1-6**：不新建 _TABLE_CELL_SOURCE_KINDS）| 低（仅扩集合） |
| 3 | tools/bind_evidence 加 elif source == "table_cell" | 低（仅扩 elif） |
| 4 | _persist_findings INSERT 加 provenance_json 列 | 中（要测现有 KB / CASE 路径不破坏，旧 evidence 写 null）|
| 5 | bind_evidence_node §4.3 merge 路径 | **高**（影响所有 finding 路径，含 chart_qc / NL skill）|
| 6 | retrieve_evidence append（不覆盖）§4.2 | **高**（影响所有 finding 路径）|
| 7 | engine 输出 _evidence_candidates §4.1 | 低（新增 graph node） |
| 8 | guardrail §5.2 | 中（按 runtime_adapter 分流，避开现有路径） |

**关键**：步骤 5/6 是高风险——必须充分测试现有 chart_qc / NL retry 路径不破坏。

### 6.3 现有 retrieve_evidence 调用方影响

retrieve_evidence:724 / :964 改 append 后：
- v1 调用方（chart_qc / NL skill）调用前 finding 中无 _evidence_candidates → existing=[] → append 等价于覆盖 → ✓ 不破坏
- v2 调用方（PPI table batch）调用前 finding 已有 engine 写的 _evidence_candidates → append 后混合 → ✓ 期望行为

### 6.4 现有 bind_evidence 调用方影响

bind_evidence_node §4.3 改 merge 后：
- v1 candidates 全是 KB / CASE → table_cell_evidence=[] → bound_kb_case 走原逻辑 → finding["evidence"] = bound_kb_case → ✓ 等价 v1
- v2 candidates 含 table_cell → 分流后 finding["evidence"] = table_cell + bound_kb_case → ✓ 期望行为

### 6.5 evidence_kind 派生兼容

业务层 evidence_kind 派生（前端 / 报告 renderer 用）：

```typescript
function getEvidenceKind(evidence): "kb_evidence" | "case_evidence" | "table_cell_evidence" {
  const sourceKind = evidence.source_kind;
  if (["kb_chunk", "kb_doc", "kb"].includes(sourceKind)) return "kb_evidence";
  if (["chart_section", "chart_document", "case"].includes(sourceKind)) return "case_evidence";
  if (sourceKind === "table_cell") return "table_cell_evidence";
  return "kb_evidence";  // fallback
}
```

---

### 6.6 cell preview / audit / RBAC 完整链（**第 13 轮 P1-9 必加**）

reviewer 指出契约只写"新增 /cell-preview endpoint"，但没把 resolver / RBAC / audit / shared-safe **一起纳入**。v2 必须把 5 件事一次性钉死：

#### 6.6.1 preview endpoint resolver 扩展（**第 14 轮 P1-9 修正：用现有 endpoint，不新建 /source/**）

**事实约束**（reviewer 第 14 轮实测）：
- 现有 endpoint family 是 `/{run_id}/document-sources/{source_kind}/{source_id}/meta` + `/download`（skill_runs.py:512）
- 现有 source_kind Literal **仅** `["kb", "case"]`
- 现有 resolver `resolve_review_document_source`（review_evidence_preview_service.py:221）source_kind Literal 也 `["kb", "case"]`

**v2 决策（扩展现有 meta endpoint，不新建 /source/；download 对 table_cell 禁止）**：

```python
# 第 19 轮收口：table_cell 只扩展 meta endpoint；download endpoint 不加 table_cell，
# 或显式对 source_kind == "table_cell" 返回 405，防止 FileResponse 原 xlsx。

@router.get("/{run_id}/document-sources/{source_kind}/{source_id}/meta")
def get_case_skill_run_document_source_meta_endpoint(
    run_id: str,
    source_kind: Literal["kb", "case", "table_cell"],   # ← v2 加 table_cell
    source_id: str,
    ...,
):
    # 路由分流
    if source_kind in ("kb", "case"):
        # v1 沿用现有 resolve_review_document_source
        return resolve_review_document_source(conn, run_id=run_id, source_kind=source_kind, source_id=source_id, ...)

    # v2 新增 table_cell 分支：返回结构化 cell preview payload
    resolved = resolve_review_document_source_table_cell(conn, run_id=run_id, source_id=source_id, user=...)
    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=user.user_id,
        source_kind="table_cell",
        source_id=source_id,
        access_type="table_cell_preview",
    )
    return resolved


def resolve_review_document_source_table_cell(conn, *, run_id, source_id, user, ...):
    # RBAC: run owner / admin
    if not _can_view_raw_phi(user, run_id):
        raise HTTPException(403, "phi_access_denied")

    # source_id 解析（§3.1 base64url 编码规范）
    try:
        file_id, sheet_b64u, cell_coord = source_id.split(":")
        sheet_name = base64.urlsafe_b64decode(sheet_b64u + "==").decode("utf-8")
    except Exception:
        raise HTTPException(400, "invalid_source_id_format")

    return _render_table_cell_preview(run_id, file_id, sheet_name, cell_coord)


@router.get("/{run_id}/document-sources/{source_kind}/{source_id}/download")
def download_case_skill_run_document_source_endpoint(...):
    if source_kind == "table_cell":
        raise HTTPException(405, "table_cell_download_not_allowed")
    ...
```

**关键差异 vs v1 草案**：
- ❌ 不新建 `/skill-runs/{run_id}/source/...` endpoint
- ✅ 扩展现有 `/{run_id}/document-sources/{source_kind}/{source_id}/meta` endpoint
- ✅ meta 的 source_kind Literal 从 `["kb", "case"]` 扩展为 `["kb", "case", "table_cell"]`
- ✅ download endpoint **不**给 table_cell 返回原 xlsx；要么 Literal 不加 table_cell，要么显式 405
- ✅ resolver 增加 table_cell 专用函数，返回结构化 cell preview，不返回 resolved_path / FileResponse
- ✅ audit 走现有 `record_review_document_access`（**不是** operation_audit_log）；access_type Literal 仅加 `table_cell_preview`

#### 6.6.2 audit access_type 扩展（**第 14 轮 P1-9 修正：复用现有 record_review_document_access**）

**位置**：`backend/app/services/review_evidence_preview_service.py:368` 周边

**v1 现状（实测）**：`record_review_document_access` 函数 access_type 是 `Literal[...]`（具体枚举见 line 368）；不是 operation_audit_log。

**v2 修订（不新建审计表，扩 Literal）**：

`record_review_document_access` access_type Literal 扩展加 1 项：
- `table_cell_preview`（GET document-sources/.../meta 时记）

V0 不增加 table_cell 导出或 raw view 审计类型；导出 PDF 只渲染 cell anchor，不读取原始 cell raw_value；管理员查 provenance_json 属于后续审计能力，不在本契约范围。

每条 audit 记录字段（沿用 v1 schema，不加列）：actor_user_id / run_id / source_kind="table_cell" / source_id (b64u 编码后) / access_type / created_at；**不**记 raw_value（PHI）。

**注意**：v3 plan §5.10 + 第 9 轮 P1-D 提的 `operation_audit_log` 表是**操作级审计**（创建 / 上传 / 替换 skill 这 4 类）；本节的 `record_review_document_access` 是**文档访问审计**——两者并存，不混用。table_cell preview 走文档访问审计（与 KB / case preview 同源）。

#### 6.6.3 RBAC 完整路径

| 操作 | 谁可访问 |
|---|---|
| 创建 PPI table batch run（含上传 xlsx） | member 及以上（require_role("member")，与现有 file upload 一致） |
| 查看 cell preview（runtime） | run.owner_user_id == user OR user.role == "admin" OR user 在 case.shared_users（如有） |
| 导出 PDF 含 cell anchor | 同上 |
| 管理员查 evidence_links.provenance_json | role == "admin" + 审计记录 |
| 跨用户 / 跨团队 shared view | shared-safe 视图自动剔除（§5.7）|

#### 6.6.4 shared-safe view 跨契约同步

§5.6 已说明 shared-safe 自动剔除 table_cell（通过 source_scope="case"）；本节再次强调：
- v2 部署前必须跑 §8 验收 #shared_safe_test：手控创建 PPI run → 切到 shared-safe view → 验证 finding["evidence"] 不含任何 source_kind="table_cell"
- 任一处 PHI 过滤器忘了 source_kind="table_cell" → P0 安全事故

#### 6.6.5 cell preview 实现（V0 范围）

**最简实现（V0）**：preview API 重新打开原 xlsx 文件（已存 storage/files/{file_id}.xlsx），用 openpyxl 读 sheet 范围（cell_coord 周围 ±5 row × ±2 col），返回结构化 JSON（不返回完整 sheet）。

**性能**：1000+ 行 Excel 仅读 ±5 行 → 毫秒级。

**安全**：preview 返回前端时不含 raw_value 文本以外的 PHI 字段（如 patient_name 列即使在范围内也用 mask_* helper 脱敏）。

## §7 触面清单

### 7.1 写入触面（DDL + 后端 6 层）

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| W1 | `backend/app/core/database_pg.py` | 952-985 周边 + DDL 区 | ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS provenance_json TEXT |
| W2 | `backend/app/graph/evidence_utils.py` | 10-11 + normalize_evidence_source_scope + is_valid_evidence | **第 14 轮 P1-6 收口**：把 `"table_cell"` 加入现有 `_CASE_SOURCE_KINDS` 集合（PHI 受控）；**不**新建 _TABLE_CELL_SOURCE_KINDS |
| W3 | `backend/app/tools/bind_evidence.py` | 112-126 _resolve_source_reference | 加 `elif source == "table_cell"` 分支 |
| W4 | `backend/app/graph/workflow.py:_persist_findings` | ~line 643 | INSERT INTO evidence_links 加 provenance_json 列 + 值（json.dumps evidence.provenance）|
| W5 | `backend/app/graph/nodes/bind_evidence.py` | 24-50 | bind_evidence_node 改 merge 路径（§4.3 完整伪代码）|
| W6 | `backend/app/graph/nodes/retrieve_evidence.py` | 724, 964 | `_evidence_candidates` 改 append 不覆盖 |
| W7 | `backend/app/graph/nodes/run_prescription_review_engine.py` | 新建 | engine 输出 _evidence_candidates 含 table_cell entries（§4.1）|
| W8 | ~~`backend/app/graph/nodes/apply_guardrails.py`~~ | - | **第 13 轮 P0-4 砍**：当前 graph 没有此节点；guardrail 改接 G1/G2/G3 三处（§5.1） |
| **W8a** | **`backend/app/graph/nodes/bind_evidence.py:24-50` G1** | 入口 | table_cell evidence 最小校验（§5.3）|
| **W8b** | **`backend/app/graph/nodes/finding_postprocess.py` G2** | 现有节点入口 | clinical_table_batch 专属强化（§5.4）|
| **W8c** | **`backend/app/graph/nodes/aggregate_findings.py:200+ G3** | `_has_case_and_kb_evidence` helper | 仅修订 helper 让 table_cell 计入 has_case；**不动** _apply_evidence_gate 分层逻辑（§5.2）|
| **W9** | **`backend/app/api/v1/skill_runs.py:512` + `backend/app/api/v1/reviews.py:288` + `frontend/src/lib/api.ts:2160`** | source meta endpoint | meta Literal 加 table_cell；download 不返回原 xlsx（§6.6.1）|
| **W10** | **`backend/app/services/review_evidence_preview_service.py:368`** | access_type | 仅加 table_cell_preview（§6.6.2）|

### 7.2 读取/渲染触面（前端）

| # | 文件 | 改动 |
|---|---|---|
| R1 | `frontend/src/lib/api.ts` | 加 `EvidenceItemV2` type（含 provenance: Provenance \| null）|
| R2 | `frontend/src/components/RunReportEvidence.tsx`（v3 plan §6.4 新建）| 按 source_kind 分流渲染：kb_chunk → KB 文档跳转；chart_section → 病历段；table_cell → cell preview（消费 provenance）|
| R3 | `frontend/src/components/CellPreview.tsx`（v3 plan §6.4 新建）| 接收 provenance + run_id，调用 GET /{run_id}/document-sources/table_cell/{source_id}/meta 渲染高亮（**第 15 轮 P1-6 修正**：用现有 endpoint）|
| R4 | `backend/app/api/v1/skill_runs.py:512` + `backend/app/api/v1/reviews.py:288` | **第 19 轮收口**：扩展现有 `GET /{run_id}/document-sources/{source_kind}/{source_id}/meta` Literal 加 `"table_cell"`；download 对 table_cell 禁止；**不**新建 /cell-preview |

### 7.3 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `backend/tests/contracts/test_evidence_item_v2_schema.py` | 新建：覆盖 §3.1 + §3.2 schema 字段全集 |
| T2 | `backend/tests/contracts/test_evidence_kind_mapping.py` | 新建：source_kind ↔ business evidence_kind 派生 |
| T3 | `backend/tests/integration/test_evidence_flow_kb_only_unaffected.py` | 新建：现有 chart_qc / NL skill retry 完整流程，证 v2 改动不破坏 |
| T4 | `backend/tests/integration/test_evidence_flow_table_cell.py` | 新建：PPI table batch 端到端，每条 finding 含 table_cell + kb_chunk |
| T5 | `backend/tests/integration/test_guardrail_evidence_completeness.py` | 新建：缺 table_cell / 缺 kb 两种情况都 blocked |
| T6 | `backend/tests/migration/test_persist_findings_v1_to_v2.py` | 新建：原有 evidence_links 行 (无 provenance_json) 仍可读 + 新行写入 provenance_json |
| T7 | `frontend/src/__tests__/RunReportEvidence.table_cell.test.tsx` | 新建：source_kind=table_cell evidence 渲染 cell anchor + 跳 cell preview |

---

## §8 验收 checklist（land 前必过）

- [ ] **W1 DDL**：执行 `\d+ evidence_links` 验证 provenance_json TEXT 列存在
- [ ] **W2-W3 source_kind 识别集合**：单测 grep 验证 evidence_utils + tools/bind_evidence 都识别 table_cell
- [ ] **W4 持久化**：手控创建 1 个 PPI finding 含 table_cell evidence，SELECT evidence_links WHERE finding_id=X 验证 provenance_json 非空 + 字段全集（row_idx / sheet_name / col_letter / raw_value / evidence_subtype）
- [ ] **W5 bind_evidence merge**：单测构造 candidates=[table_cell, kb_chunk]，bind 后 finding["evidence"] 含两类
- [ ] **W6 retrieve append**：单测构造 finding 已有 _evidence_candidates=[table_cell]，retrieve 后 _evidence_candidates 含 table_cell + 新加 KB chunks
- [ ] **W7 engine 输出**：T4 全过——每个 finding 至少 1 个 table_cell evidence + provenance 完整
- [ ] **W8 guardrail**：T5 全过——缺 table_cell finding blocked / 缺 kb finding blocked
- [ ] **现有路径不破坏**：T3 全过——chart_qc 现有 finding 流程 retry 100 次 finding 数 / evidence 数与 v1 一致
- [ ] **5 层流转 e2e**：手控上传 PPI Excel，run 完成后 SELECT findings + evidence_links：finding 全部含 ≥1 table_cell + ≥1 kb_chunk；evidence_links.provenance_json 全部含 row/sheet/col/raw_value
- [ ] **UI 跳 cell preview**：T7 全过 + 真实点击测试，cell preview 高亮正确
- [ ] **download 禁止**：`GET /{run_id}/document-sources/table_cell/{source_id}/download` 返回 405 或路由层拒绝，不得返回原 xlsx FileResponse
- [ ] **文案审查**：grep 报告输出层不含"违例 / 不合理 / 建议改用"（与 v3 plan §5.17 + 第 11 轮 P1-vii 同步）
- [ ] **PHI shared-safe（第 13 轮 P0-3 关键验收）**：手控 PPI run → 切 shared-safe view 调 GET API → 验证 finding["evidence"] **不含**任何 source_kind="table_cell"；grep 验证现有 review_service.py:2535 过滤器自动剔除（不需修改过滤代码）
- [ ] **cell preview RBAC（第 15 轮 P1-6 修正路径）**：非 owner / 非 admin 用户调 `GET /{run_id}/document-sources/table_cell/{source_id}/meta` → 403 phi_access_denied
- [ ] **audit 审计写入（第 15 轮 P1-6 + 第 20 轮 preview-only 收口）**：cell preview 调用后 SELECT review_document_access_log（或现有 audit 表，**不**走 operation_audit_log）→ access_type=table_cell_preview 正确写入；meta endpoint 不再额外写 access_type=meta；metadata 不含 raw_value（PHI）
- [ ] **现有 _apply_evidence_gate 分层 gate 不削弱（第 13 轮 P0-4 关键）**：T3 测试覆盖现有 chart_qc finding——issue/high 仍要求 medication+case+kb；issue/medium 仍要求 case+kb；retry 100 次 finding downgrade reason 与 v1 一致
- [ ] **source_id 编码（第 13 轮 P2-13）**：手控 sheet_name="处方点评工作表"创建 finding，SELECT evidence_links.source_id 验证 sheet 段是 b64u 编码（不是裸中文）；split by ":" 严格 3 段

---

## §9 与其他契约的边界

### 9.1 与 SelectedSkillSnapshot v1 的关系

EvidenceItem v2 通过 GraphState 间接读 SelectedSkillSnapshot v1：
- `state["runtime_adapter"]`（来自 v1 snapshot）决定 guardrail 走 §5.1 哪条路径
- `state["product_id"]`（来自 v1 snapshot）决定 report renderer 是否走 table_batch_report surface

不直接读 selected_skills_json。

### 9.2 与 LaunchContract v2 的关系

EvidenceItem v2 通过 GraphState 间接读 LaunchContract v2：
- `state["launch_contract"]["needs_kb_docs"]`（来自 LaunchContract v2）决定 retrieve_evidence 是否启用 KB chunk 路径
  - needs_kb_docs=false → 仅 table_cell evidence；guardrail 不要求 kb_chunk（仅 PPI table batch 不会出现，因 PPI V0 强制 needs_kb_docs=true）
  - needs_kb_docs=true → 同时拿 KB + table_cell；guardrail 要求两者都有

不直接读 launch_contract。

### 9.3 与 v3 plan §5.9 / §5.14 的关系

v3 plan §5.9 (evidence 类型分层) + §5.14 (table_cell merge 契约) 已写决策方向。本契约是**该决策的可执行规范**——5 层流转的具体伪代码、guardrail 的具体条件、persist 的具体 SQL 改动都在本文档钉死。

---

## §10 演进策略

### 10.1 v2 → v3

**触发条件**：
- 加新 evidence_kind（如 reasoning_evidence / image_evidence）
- provenance schema 大改（如加 OCR confidence / parser version）
- evidence_links 表结构大改

**升级原则**：
- 加 source_kind enum：直接扩；evidence_utils 加新 SOURCE_KINDS；不破坏现有
- 加 provenance 字段：扩 schema；旧行 NULL → UI 降级
- 改 source_kind 语义：禁；改语义升新枚举值

### 10.2 backwards compat

- 历史 evidence_links 行（v1 无 provenance_json）→ provenance_json IS NULL 是合法状态
- 已存 chart_qc / NL retry 流程 → 不破坏（§6.3 + §6.4 已分析）
- v2 部署后所有新写 evidence_links 行：**chart_qc / NL skill 写 provenance_json=NULL**；**PPI table batch 写完整 provenance**

### 10.3 dual-mode 期管理

EvidenceItem v2 是**纯增量扩展**——v1 行为完全保留，v2 在 v1 上加新路径。不需要 dual-mode 期 / strict block / migration 脚本。

部署后立即生效；不需要 6 个月清理期。

---

## §11 不在范围

- KB 文档 / chunk 内部 schema（KB 域负责）
- chart_qc case file 内部 schema
- DDI yaml schema（rule 域）
- evidence rendering UI 完整规范（仅约定字段名 / 跳转契约 → 详见 v3 plan §6.4）
- evidence 加密 / 防篡改（依赖 DB 行级权限）
- 跨 run 共享 evidence（V0 evidence per run，不共享）
- evidence 版本化（rule_id / version 已在 finding / evidence schema 内，不需要 evidence 维度版本化）
- reasoning_evidence（V0 不实现，留待 LLM_DIMS flag 启用后）
- image_evidence（V0 不支持图像证据）

---

## §12 land 前 reviewer 审查重点

请 reviewer 重点审查：

1. **W5/W6 高风险改动**：bind_evidence_node merge + retrieve_evidence append 影响**所有** finding 路径（chart_qc / NL / PPI）；T3 是否覆盖足够多现有 case；现有 production review_runs 重跑是否 finding 数 / evidence 数完全一致
2. **§5 guardrail 严格性**：clinical_table_batch finding 必须 table_cell ≥ 1 + kb_chunk ≥ 1 的"AND" 关系是否过严——是否允许某些 deterministic finding（如简单"重复用药命中"）只有 table_cell 没有 KB 引用（V0 强制要求两者都有，是否会过早 block 太多 finding）
3. **§4.4 防御性 elif**：tools/bind_evidence 实际 table_cell 走 §4.3 pass-through，不进 _resolve_source_reference；§4.4 加 elif 是防御性，是否多余（reviewer 决定保留 / 删除）
4. **§4.5 持久化 SQL 改动**：INSERT 加列，PostgreSQL 应该兼容，但 ORM / 测试 fixture 可能依赖 column 顺序 / 数量；建议跑全量回归
5. **§3.1 source_id composite key 格式**：`{file_id}:{sheet_name}:{cell_coord}` 包含 sheet_name（中文 / 含空格）是否会破坏 idx_evidence_links_source_ref 索引性能；考虑 hash 化（但失去可读性）
6. **§3.2 provenance.raw_value 是否含 PHI**：cell raw_value 直接存（脱敏前）是否合规；是否需要在 UI 层渲染时再次脱敏；与 PoC-5 mask_* helper 的协作
7. **§6.2 部署顺序高风险步骤**：5 → 6 → 7 顺序是否需要 feature flag 包住（先关闭 PPI 路径，再上线 5/6 改动，再启 PPI）
8. **§9.2 needs_kb_docs=false 边界**：v2 设计允许 needs_kb_docs=false（理论上 table_cell only finding 通过 guardrail），实际 PPI V0 强制 needs_kb_docs=true；是否要在 publish gate 强制 PPI skill needs_kb_docs=true（防止用户误配 needs_kb_docs=false 后 evidence chain 不完整）
