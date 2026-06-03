# 病历质控0603 v5 严格评审回应

日期：2026-06-03  
对应评审：病历质控0603 v5 严格评审  
对应新版计划：`tasks/chart-qc-0603-llm-first-skill-plan-v6-2026-06-03.md`

## 1. 总体回应

这轮评审成立。v5 已经补了写入侧和 runtime option 白名单，但还漏了两个关键点：

1. 写入 DB 不等于 API 返回。`get_review_detail` 需要对称读出 `chart_qc_0603_result`。
2. 分叉点写错。要复用 `build_document_sections` 的结果，0603 不能在 `_select_loaded_skill_path` 分叉，而应在 `derive_skill_views` 后的 `_select_skill_path` 分叉。

v6 已经把这两点改成硬验收。

## 2. 已采纳的 P0/P1

### 2.1 P0：get_review_detail 读出侧 guard

v6 明确：

- `finalize_run` 写入 `analysis_result_json.chart_qc_0603_result`。
- `get_review_detail` 必须在 `result_schema_version == "chart_qc_0603_v1"` 时，把该字段放进 detail。
- 前端 0603 组件读取 detail 中的 `chart_qc_0603_result`。

验收不只看 DB：

- DB 有主结果。
- 详情 API 能返回主结果。
- 前端能读到主结果。

### 2.2 P1：分叉点改为 _select_skill_path

v6 明确：

```text
build_document_sections
  -> populate_chart_assets
  -> build_extension_facts
  -> derive_skill_views
  -> _select_skill_path
      -> chart_qc_0603
```

需要改：

- `_select_skill_path` 增加 `chart_qc_0603` 返回值。
- `derive_skill_views` 的 conditional edge 增加 `chart_qc_0603 -> ensure_current_medical_record_map`。
- 新增 `ensure_current_medical_record_map` 和 `run_chart_qc_0603` 节点。
- `run_chart_qc_0603 -> finalize`。

这样可以复用 sections，同时绕开 reasoning / evidence / aggregate / report 后段。

## 3. 已纳入的 P2

### 3.1 runtime option 端到端断言

v6 不只要求白名单，还要求端到端测试：

```python
state["runtime_options"]["rebuild_medical_record_map"] is True
```

### 3.2 quote 校验复用地图时从 section 缓存取全文

v6 明确：

- 新建地图时可从当前 state section bundle 取全文。
- 复用地图时从 `case_document_sections` 缓存取全文。
- 展示用 quote 快照，不做二次全文校验。

### 3.3 external facade 第一版不支持 0603

v6 明确：

- 0603 第一版内部 UI/API 优先。
- 不经 external skill facade 暴露。
- 如果外部调用，应不暴露或返回明确不支持，不返回空壳结果。

### 3.4 白名单内疑似锚词也降级

v6 明确：

- 病案首页 / 入院记录 / 出院记录仍是小白名单。
- 但只要命中疑似锚词或有相关告警，也降级 `review_needed`。
- 疑似召回只降级，不升级成 present/issue/pass。

## 4. v6 后的核心验收

实现前必须确保：

1. 分叉发生在 `derive_skill_views` 后。
2. `chart_qc_0603_result` 写得进 DB。
3. `chart_qc_0603_result` 从 detail API 读得回。
4. `rebuild_medical_record_map` 端到端透传到 GraphState。
5. 0603 不走 external facade。
6. 白名单内疑似锚词也不会误判缺失。

## 5. 当前文件

以 v6 为准：

```text
tasks/chart-qc-0603-llm-first-skill-plan-v6-2026-06-03.md
```

本回应：

```text
docs/chart-qc-0603-v5-strict-review-response-2026-06-03.md
```

