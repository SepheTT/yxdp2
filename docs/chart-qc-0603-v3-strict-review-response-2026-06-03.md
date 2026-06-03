# 病历质控0603 v3 严格评审回应

日期：2026-06-03  
对应评审：病历质控0603 v3 严格评审  
对应新版计划：`tasks/chart-qc-0603-llm-first-skill-plan-v4-2026-06-03.md`

## 1. 总体回应

这轮评审确认了一个重要事实：v3 选择 B 路是对的，而且当前代码已有可用钩子，落地不需要新建大平台。

v4 采纳以下结论：

- 0603 继续使用 `clinical_case` adapter。
- 在 `_select_loaded_skill_path` 处早分叉。
- 主结果存 `review_runs.analysis_result_json`。
- 用 `review_runs.result_schema_version = "chart_qc_0603_v1"` 做详情/API/前端分支。
- stale 信息放进 0603 result payload，不新增 DB 字段。
- `rebuild_medical_record_map` 走现有 `runtime_options.options`。

v4 重点修正：

> `uncertain` 的源信号必须来自当前代码能拿到的真实信号，或 0603 第一版轻量新增的疑似相关召回；单纯 `not_found` 不得直接变成高可信缺失 issue。

## 2. 已采纳的 P0

### 2.1 P0-1：uncertain 源信号不存在

采纳。

v3 写了“未分类文书、弱标题匹配、冲突标题”等 uncertain 条件，但现有切分输出并不直接提供这些信号。

v4 修改为：

第一版只允许三类 uncertain 来源：

1. 现有 parse/OCR/section bundle 能拿到的真实告警。
2. 病例特征提示应当有某类文书，但文书未命中。
3. 0603 自建轻量疑似相关文本召回。

红线：

- 单纯 `not_found` 不能直接判高可信 `absent`。
- 没有真实告警或疑似召回时，核心必需文书缺失倾向 `review_needed`。
- `known_limits.md` 必须写明第一版没有校准分类置信度。

### 2.2 P0-2：早分叉点钉死

采纳。

v4 明确分叉点：

```text
_select_loaded_skill_path
```

0603 路径：

```text
build_document_sections
  -> populate_chart_assets / build_extension_facts / derive_skill_views
  -> _select_loaded_skill_path
  -> ensure_current_medical_record_map
  -> run_chart_qc_0603
  -> finalize
```

不新增 adapter，不在 aggregate 之后晚分叉。

## 3. 已采纳的 P1/P2

### 3.1 通用列表需要 sane summary

采纳。

0603 不造假 legacy findings，但应写一个合理 summary 和 final_outcome，避免 run 列表显示成误导性的“信息不足”。

### 3.2 前端用 result_schema_version 分支

采纳。

0603 详情组件按：

```text
result_schema_version == "chart_qc_0603_v1"
```

分支渲染。

### 3.3 section_schema 归属

采纳。

0603 使用自己的最小 section_schema，自然隔离 0519 的 section_schema_hash 和语义前提。

### 3.4 stale 用 payload，不新列

采纳。

运行时地图时间戳放进 `analysis_result_json.chart_qc_0603_result.medical_record_map`，不新增 DB 字段。

### 3.5 runtime_options 复用

采纳。

`rebuild_medical_record_map` 走现有 `runtime_options.options`，不新增独立 API 字段。

## 4. v4 明确砍掉的内容

- 不新增 runtime adapter。
- 不新增 stale DB 字段。
- 不建跨表稳定 section_ref 系统。
- 不做校准分类器置信度平台。
- 不把 `not_found` 包装成高可信 `absent`。

## 5. 下一轮实现前应重点核实

1. `_select_loaded_skill_path` 如何读取 skill 身份并分叉到 0603。
2. `analysis_result_json` 和 `result_schema_version` 的写入路径。
3. `final_outcome` 可接受枚举。
4. parse/OCR/section bundle 真实可得告警字段。
5. 0603 疑似相关文本召回的最小关键词集。
6. 前端详情页如何按 `result_schema_version` 切到 0603 组件。

## 6. 当前文件

以 v4 为准：

```text
tasks/chart-qc-0603-llm-first-skill-plan-v4-2026-06-03.md
```

本回应：

```text
docs/chart-qc-0603-v3-strict-review-response-2026-06-03.md
```

