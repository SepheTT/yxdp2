# 二次全面 Code Review 报告（2026-02-25）

## 1. 审查范围与方法

本次为“Claude 修改后”的二次复审，覆盖：

- 后端：`api/v1`、`services`、`graph` 工作流、`retrieval`、`worker`
- 前端：`src/lib/api.ts`、`reviews/new`、`reviews/[runId]`、`reviews/list`
- 重点维度：
  1. 业务逻辑完整性与边界
  2. 数据流正确性
  3. 错误处理
  4. 模块职责
  5. RESTful/API 语义
  6. 性能风险

已执行的最小验证命令：

```bash
python3 -m unittest discover -s backend/tests/unit -p 'test_*.py' -v
```

结果：测试未能运行，通过率不可评估（缺少 `httpx`、`psycopg` 依赖）。

---

## 2. 当前业务主链路理解（复核结论）

主流程仍是：

1. 上传文件 -> `POST /reviews`
2. 写入 `review_case/review_run`，后台线程执行 `ReviewWorkflow`
3. 工作流节点：`ingest -> parse -> chunk -> facts -> load_skill -> reasoning -> retrieve -> bind -> assess -> postprocess -> aggregate -> report -> finalize`
4. 结果写入 `findings/evidence_links/audit_runs/review_runs`
5. 前端通过 SSE 订阅进度并跳转详情页

整体链路可跑通；上轮不少问题已修复（如 evidence N+1、skills 列表 N+1、progress 线程安全桥接），但仍有关键一致性与契约问题。

---

## 3. 主要发现（按严重度排序）

| ID | 优先级 | 发现 | 影响 | 证据 |
|---|---|---|---|---|
| F-01 | P0 | `load_skill_version` 存在跨 review_type 的错误回退 | 可能把“肺炎规则”用于“卒中点评”，直接导致业务结论错误 | `backend/app/graph/nodes/load_skill_version.py:216-233`, `backend/app/graph/nodes/load_skill_version.py:258-262` |
| F-02 | P1 | 枚举迁移未在 `bind_evidence` 完整落地（仍按 legacy 值判断） | 对 canonical `ok` 不会降级到待核验，出现“无充分 KB 证据却仍为 ok”的结果漂移 | `backend/app/graph/nodes/bind_evidence.py:80-82`, `backend/app/graph/nodes/bind_evidence.py:99-101` |
| F-03 | P1 | 审计统计仍按 legacy `insufficient_info` 计数 | canonical `insufficient` 被漏计，审计报表失真 | `backend/app/graph/nodes/audit_persist.py:16` |
| F-04 | P1 | 多处 helper 仍按“旧 trigger_conditions=list[str]”解析 | 现在主流是 dict 结构，导致药物名提取失败，检索 query 退化，证据命中率下降 | `backend/app/graph/nodes/retrieve_evidence.py:114-128`, `backend/app/graph/nodes/assess_findings_with_llm.py:162-176`, `backend/app/graph/nodes/run_skill_reasoning.py:372-384` |
| F-05 | P1 | `export?format=pdf` 实际返回 Markdown 文本但标记 PDF MIME | 前端下载到“伪 PDF”，用户侧是损坏文件/不可打开 | `backend/app/services/report_service.py:12-14` |
| F-06 | P1 | 前端 SSE `onerror` 将 CLOSED 直接视为完成 | 网络抖动/中间层断开时会误判完成并跳详情页，造成“任务还没完页面已跳转” | `frontend/src/lib/api.ts:689-694` |
| F-07 | P2 | retry 请求体 `reason` 仍未进入业务链路 | 重跑审计缺失“为什么重跑”，排障与合规追溯能力不足 | `backend/app/api/v1/reviews.py:125-127`, `backend/app/services/review_service.py:874-894` |
| F-08 | P2 | `warning_text` 已落库但详情 API 未透出 | 用户看不到“降级但成功”的关键信息，影响结果可解释性 | `backend/app/graph/nodes/finalize_run.py:35-46`, `backend/app/services/review_service.py:1063-1076` |
| F-09 | P3 | API 错误码与 REST 语义仍不一致 | `not found` 与参数错误被混在 400/422，客户端难做正确分支处理 | `backend/app/api/v1/reviews.py:128-129`, `backend/app/api/v1/kb.py:66-79`, `backend/app/api/v1/kb.py:95-97` |
| F-10 | P3 | `review_service.py` 仍承担过多职责（>1200 行） | 可维护性与回归风险高，后续改动容易互相影响 | `backend/app/services/review_service.py` |

---

## 4. 对 6 个关注维度的结论

### 4.1 业务逻辑与边界情况

- 核心风险：`F-01` 跨类型 skill 回退，会产生错误业务结论（高优先级）。
- 边界遗漏：`F-02/F-04` 体现了“枚举迁移 + 数据结构迁移”未完全闭环。

### 4.2 数据流转正确性

- `F-03/F-08` 显示“计算 -> 落库 -> 返回”链路仍有断点：审计计数不准、warnings 不可见。

### 4.3 错误处理完善性

- `F-06/F-09`：前端把连接错误当完成，后端错误码语义粗粒度，导致调用侧误判。

### 4.4 模块职责划分

- `F-10`：`review_service` 同时做 command/query/report/doctor 聚合，改动面过大。

### 4.5 RESTful 规范

- 动作型接口保留可以接受（历史兼容），但状态码语义仍需统一（`F-09`）。

### 4.6 潜在性能瓶颈

- 上轮 N+1 已修复（确认）。
- 当前更大风险在“数据正确性导致重跑频繁”，并非纯 SQL 性能。

---

## 5. 修改建议（按 PR 执行）

### PR-A（P0）：修复跨类型 skill 回退

1. 将 `_find_bound_doc_fallback_skill` 改为“同 `review_type` 内回退”。
2. 若该类型无已发布且已绑定文档 skill，标记 `blocked` + 明确错误信息，不跨类型借用。

### PR-B（P1）：完成枚举与结构迁移闭环

1. `bind_evidence` 支持 canonical：`ok -> needs_plan` 降级逻辑（同时兼容 legacy）。
2. `audit_persist` 计数改为 canonical+legacy 统一归一后统计。
3. `retrieve_evidence` / `assess_findings` 的 `_extract_medication_name` 先读 dict（`target_medications/target_medication_text`），再兼容 list。

### PR-C（P1）：修复导出与 SSE 终态判定

1. `format=pdf` 若未实现真实 PDF：直接返回 400 + 明确错误；或接入真实 PDF 渲染。
2. 前端 SSE：仅在收到 `type=complete/error` 终态事件后结束；`onerror` 做重连兜底或回查 run 状态，不直接 `onComplete("unknown")`。

### PR-D（P2）：补齐审计与可观测性

1. `retry_review` 透传 `reason`，写入审计字段（可先放 `review_runs.runtime_options_json` 的 `retry_reason`）。
2. 详情 API 返回 `warnings`，前端详情页展示 warning 区块。

### PR-E（P3）：错误码与模块治理

1. `ValueError` 分层映射：参数错 400/422，资源不存在 404，冲突 409。
2. 拆分 `review_service.py`：`review_command_service`、`review_query_service`、`doctor_report_service`。

---

## 6. 回归测试建议（最小集）

1. **业务正确性**：同一 run 下，不同 `review_type` 绝不加载其他类型 skill。
2. **枚举迁移**：`ok/needs_plan/issue/insufficient` 与 legacy 输入都得到一致输出统计。
3. **证据降级**：`ok` 在 KB 证据不足场景必须降级为待核验。
4. **SSE 稳定性**：模拟网络断开，页面不应误跳转完成态。
5. **导出契约**：`pdf` 导出要么是可打开 PDF，要么明确返回“不支持”错误。

---

## 7. 复审结论

当前版本相较上轮已有明显改进，但仍存在 1 个 P0 与多项 P1/P2 风险，主要集中在“枚举/数据结构迁移未彻底闭环”和“终态契约处理”。建议先完成 `PR-A + PR-B + PR-C` 再进入下一轮迭代。
