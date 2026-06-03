# 病历质控0603 v6 严格评审回应

日期：2026-06-03  
对应评审：病历质控0603 v6 严格评审  
对应新版计划：`tasks/chart-qc-0603-llm-first-skill-plan-v7-2026-06-03.md`

## 1. 总体回应

这轮评审确认 v6 已无剩余 P0，可以进入实现准备。剩下两个 Phase 0 必须定准的二义：

1. 0603 前端到底走哪个详情 endpoint。
2. `_select_skill_path` 用哪个身份字段识别 0603。

v7 已经收口：

- 0603 第一版优先走 skill run detail。
- 前端读取 `detail.analysis_result.chart_qc_0603_result`。
- 分叉身份优先使用 0603 独立 `facts_contract_id`。
- 明确不用 `capability_type`，因为 0519 和 0603 都是 `chart_qc`。

## 2. 已采纳的 P1

### 2.1 详情路径：skill run detail

skill run detail 已经原样返回 `analysis_result`。因此只要 `finalize_run` 写入：

```text
analysis_result_json.chart_qc_0603_result
```

前端就可以读取：

```text
detail.analysis_result.chart_qc_0603_result
```

v7 决策：

- 第一版不主动改 `get_review_detail`。
- 如果实现时发现 UI 实际走 `get_review_detail`，再加读出 guard。
- Phase 0 必须确认实际 endpoint。

### 2.2 分叉身份：facts_contract_id

v7 决策：

- 0603 package 必须设置独立 facts contract，例如 `chart_qc_0603_v1`。
- `_select_skill_path` 读取 `state["facts_contract_id"]`。
- 命中 0603 contract 时返回 `chart_qc_0603`。
- 明确不用 `capability_type`。

### 2.3 单独运行

因为 `_select_skill_path` 是整 run 路由，0603 第一版必须单独运行。

v7 已加入：

- 0603 第一版不支持混跑其他 skill。
- UI/后端创建 run 时应防止混跑。

## 3. v7 后的实现重点

1. `facts_contract_id == chart_qc_0603_v1` 在 `_select_skill_path` 可用。
2. `derive_skill_views` conditional edge 加 `chart_qc_0603`。
3. `finalize_run` 写入 `chart_qc_0603_result`。
4. skill run detail 能读回 nested `analysis_result.chart_qc_0603_result`。
5. 前端按 `result_schema_version` 分支后读取 nested 路径。
6. 不使用 `capability_type`，不主动改 `get_review_detail`。

## 4. 当前文件

以 v7 为准：

```text
tasks/chart-qc-0603-llm-first-skill-plan-v7-2026-06-03.md
```

本回应：

```text
docs/chart-qc-0603-v6-strict-review-response-2026-06-03.md
```

