# 病历质控0603 v4 严格评审回应

日期：2026-06-03  
对应评审：病历质控0603 v4 严格评审  
对应新版计划：`tasks/chart-qc-0603-llm-first-skill-plan-v5-2026-06-03.md`

## 1. 总体回应

这轮评审成立。v4 的 B 路、早分叉、`analysis_result_json/result_schema_version` 方向没有错，但低估了标准 finalize 和 case runtime options 的实际行为。

v5 采纳两个核心修正：

1. `finalize_run` 不会免费搬运 0603 主结果和 schema，需要带 guard 的最小改动。
2. `rebuild_medical_record_map` 会被 case runtime options 白名单丢弃，需要显式加入白名单并测试透传。

这两点不修，0603 会“看起来跑完”，但主结果落不进 DB，前端分支键失效，重建地图开关也不生效。

## 2. 已采纳的 P0/P1

### 2.1 P0：finalize_run 带 guard 承载 0603

v5 明确新增 finalize 最小改动：

- `result_schema_version = state.get("result_schema_version") or existing_schema_logic`
- `state["chart_qc_0603_result"]` 存在时，写入 `analysis_result["chart_qc_0603_result"]`
- 0603 runner 必须预置 `state["report"]["final_outcome"]` 和 `state["report"]["overall_summary"]`

红线：

- 只在 state 中存在 `chart_qc_0603_result` 时生效。
- 不影响 0519。
- 不影响普通 case review。
- 不影响 table batch。

### 2.2 P1：rebuild_medical_record_map 加入白名单

v5 明确：

- API 入参仍是 `runtime_options.options.rebuild_medical_record_map`。
- `_build_case_runtime_options` 必须把它拍平到 `state["runtime_options"]["rebuild_medical_record_map"]`。
- 必须有透传单测。

### 2.3 P1：uncertain 信号与小白名单

v5 保留“不确定不伪装成缺陷”的红线，但避免第一版过于保守。

新增小白名单：

- 病案首页
- 入院记录
- 出院记录

只有在 parse 干净、无疑似召回、无相关告警、且属于小白名单时，`not_found` 才可作为高可信缺失进入 `issue`。

白名单外，单纯 `not_found` 仍不得直接判 `issue`。

### 2.4 P1：final_outcome 前端标签

v5 明确前端要补：

- run list outcome 标签。
- 详情页 final outcome 标签。
- `issue / review_needed / ok` 三值展示。

### 2.5 P1：导出第一版割舍

v5 明确 0603 第一版不做导出。

UI 需要：

- 禁用导出按钮；或
- 显示“0603 结果请在详情页查看，导出将在下一版支持”。

不能让用户导出一个空报告。

### 2.6 P2：quote 校验取全文

v5 明确：

- quote 校验不能用 `text_preview`。
- 必须回到 section 全文做去空白宽松匹配。
- 全文取不到时降级 `review_needed`。

## 3. v5 明确砍掉或不做的内容

- 不新增 runtime adapter。
- 不新增 stale DB 字段。
- 不做 0603 第一版导出。
- 不建跨表稳定 section_ref 系统。
- 不做校准分类器置信度平台。
- 不把白名单外的 `not_found` 包装成高可信缺失。

## 4. 下一轮实现前重点核实

1. `finalize_run` 的 guard 是否只影响 0603。
2. `chart_qc_0603_result` 是否能写入并从 DB 读回。
3. `result_schema_version` 是否不会被覆盖。
4. `rebuild_medical_record_map` 是否从 API 到 GraphState 完整透传。
5. 前端 outcome 标签是否支持 `issue/review_needed/ok`。
6. 0603 导出是否禁用或有明确不可用文案。
7. quote 校验是否取 section 全文。

## 5. 当前文件

以 v5 为准：

```text
tasks/chart-qc-0603-llm-first-skill-plan-v5-2026-06-03.md
```

本回应：

```text
docs/chart-qc-0603-v4-strict-review-response-2026-06-03.md
```

