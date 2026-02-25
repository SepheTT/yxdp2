# Codex 二次 Code Review 修复方案

> 由 Claude Code 对照源码验证后制定，2026-02-25

## Context

Codex 对 Claude 上轮修复后的代码进行了二次复审（`tasks/review by codex.md`），报告了 10 个发现（F-01 ~ F-10）。经逐一对照源码验证：

- **8 个确认为真实问题**（F-01 ~ F-08）
- **2 个是已有 P3 待办**（F-09 错误码、F-10 服务拆分），跳过
- F-04（trigger_conditions 解析）为中等影响——dict 迭代得到 keys 不会崩溃但药物提取失效

## 额外执行约束（必须遵守）

1. **F-04 修复方式约束：** 禁止使用“把 dict 的 `values()` 直接转字符串”作为主方案。必须优先显式读取 `target_medications` / `target_medication_text` / `title` 等结构化字段，再做 legacy list 兼容解析。
2. **F-06 稳定性约束：** SSE `onerror` 必须带“单次回查 + 终态幂等”保护，避免网络抖动触发多次 `onComplete/onError`。
3. **F-05 API 语义约束：** `format=pdf` 未实现时返回 `501 Not Implemented`（不是 400）；前端需禁用或标注 PDF 按钮为“暂未实现”，避免用户下载损坏文件。
4. **F-07 审计链约束：** 重跑必须同时记录 `retry_reason` 与 `retry_parent_run_id`，确保可追溯完整重跑链路。

## 验证结论汇总

| ID | 优先级 | 发现 | 验证结果 |
|---|---|---|---|
| F-01 | P0 | 跨 review_type 的 skill fallback | ✅ 真实 — `_find_bound_doc_fallback_skill` SQL 无 `applicable_review_type` 过滤 |
| F-02 | P1 | bind_evidence 只检查 legacy `"reasonable"` | ✅ 真实 — 漏 canonical `"ok"`，证据降级逻辑对新枚举失效 |
| F-03 | P1 | audit_persist 只计数 `"insufficient_info"` | ✅ 真实 — 漏 canonical `"insufficient"`，审计统计偏低 |
| F-04 | P1 | trigger_conditions 按 list 解析但实为 dict | ⚠️ 部分真实 — `assess_findings_with_llm.py` 迭代 dict 得到 keys，药物提取失效；`retrieve_evidence.py` 已正确处理 |
| F-05 | P1 | PDF 导出返回 markdown + PDF MIME | ✅ 真实 — Phase 1 占位符，用户下载到损坏文件 |
| F-06 | P1 | SSE onerror 将 CLOSED 视为完成 | ✅ 真实 — 网络抖动时误判完成并跳转详情页 |
| F-07 | P2 | retry reason 被 `_ = payload` 忽略 | ✅ 真实 — 审计链断裂，无法追溯重跑原因 |
| F-08 | P2 | warning_text 落库但详情 API 未返回 | ✅ 真实 — 降级信息对用户不可见 |
| F-09 | P3 | API 错误码不一致 | 已在 `tasks/todo.md`，跳过 |
| F-10 | P3 | review_service.py 过大 | 已在 `tasks/todo.md`，跳过 |

---

## 实施计划（5 个 PR，按优先级排序）

### PR-A (P0): 修复跨 review_type skill fallback — F-01

**文件:** `backend/app/graph/nodes/load_skill_version.py`

**问题:** `_find_bound_doc_fallback_skill(conn)` (lines 216-234) 的 SQL 只过滤 `sv.is_published = 1`，不过滤 `s.applicable_review_type`。当目标 review_type 的 skill 无 KB 绑定时，会加载其他类型的 skill（如肺炎规则用于卒中点评）。

**改动:**
1. 函数签名 `_find_bound_doc_fallback_skill(conn)` → `_find_bound_doc_fallback_skill(conn, review_type: str)`
2. SQL WHERE 子句加 `AND s.applicable_review_type = %s`，传参 `(review_type,)`
3. 调用处 (≈line 259) 传入当前循环的 `review_type`

**对照:** `_find_auto_published_skill` 和 `_find_selected_published_skill` 都已正确过滤 `applicable_review_type`，本修复使 fallback 函数保持一致。

---

### PR-B (P1): 枚举统一闭环 — F-02 + F-03

**问题根因:** `finding_postprocess.py` 已做了 canonical 映射（reasonable→ok, insufficient_info→insufficient），但下游节点仍按 legacy 值判断。

**文件与改动:**

1. `backend/app/graph/nodes/bind_evidence.py`
   - line 80: `== "reasonable"` → `in ("reasonable", "ok")`
   - line 99: `== "reasonable"` → `in ("reasonable", "ok")`

2. `backend/app/graph/nodes/audit_persist.py`
   - line 16: `== "insufficient_info"` → `in ("insufficient_info", "insufficient")`

---

### PR-C (P1): trigger_conditions dict 处理 + PDF 导出守卫 — F-04 + F-05

**F-04 改动:**

文件: `backend/app/graph/nodes/assess_findings_with_llm.py`

`_extract_medication_name` (≈line 166) 和 `_extract_finding_subject` (≈line 188) 改为“dict 优先、legacy 兼容”：

```python
trigger = finding.get("trigger_conditions")
if isinstance(trigger, dict):
    # 优先结构化字段
    meds = trigger.get("target_medications") or []
    med_text = str(trigger.get("target_medication_text") or "").strip()
    title = str(trigger.get("title") or "").strip()
    ...
else:
    # legacy list[str] 解析
    ...
```

禁止仅靠 `dict.values()` 拼串，否则会产生 `['阿司匹林']` 之类噪声文本并降低命中率。

**F-05 改动:**

文件: `backend/app/services/report_service.py`

将 `fmt == "pdf"` 分支从返回伪 PDF 改为抛出异常：
```python
if fmt == "pdf":
    raise ValueError("PDF export is not yet implemented. Use 'markdown' or 'doctor_markdown'.")
```

文件: `backend/app/api/v1/reviews.py` — 导出端点的 ValueError 捕获区分：
- 包含 "not yet implemented" → HTTP 501
- 包含 "not found" → HTTP 404

前端同步：
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` 暂时禁用 PDF 按钮或标记“暂未实现”
- 避免用户拿到损坏 PDF 文件

---

### PR-D (P1): SSE 断连处理 — F-06

**文件:** `frontend/src/lib/api.ts` (≈line 689-694)

**当前逻辑:** `onerror` 中 `readyState === CLOSED` 直接调用 `onComplete("unknown")`

**改为:** `onerror` 调用 `getReviewDetail(runId)` 查询真实状态后决定：
- 终态 (`success`/`failed`/`blocked`) → 调用 `onComplete()` 并传入真实状态
- 非终态 → 调用 `onError("连接中断，点评仍在进行中。请刷新页面查看最新状态。")`
- 查询失败 → 调用 `onError("连接中断，无法获取点评状态。请刷新页面重试。")`

**额外约束（必须实现）:**
- 增加 `let finalized = false`（或等价状态）防止重复调用终态回调
- `onerror` 内增加“只回查一次”的 guard，避免断线重连风暴导致多次请求
- 正常流结束时，`onmessage` 的 `type=complete/error` 优先设置终态并关闭连接

---

### PR-E (P2): retry reason 透传 + warnings 详情透出 — F-07 + F-08

**F-07 改动:**

1. `backend/app/api/v1/reviews.py` — 删除 `_ = payload`，传 `payload.reason` 给 service：
   ```python
   new_run_id, status = retry_review(conn, run_id, reason=payload.reason)
   ```

2. `backend/app/services/review_service.py` — `retry_review` 接收 `reason` 参数，写入：
   - `runtime_options_json["retry_reason"]`
   - `runtime_options_json["retry_parent_run_id"] = run_id`

**F-08 改动:**

1. `backend/app/services/review_service.py` — `get_review_detail` 返回字典加：
   ```python
   "warnings": loads_json(run.get("warning_text"), []) if run.get("warning_text") else [],
   ```

2. `backend/app/schemas/reviews.py` — `ReviewDetailResponse` 加字段：
   ```python
   warnings: list[dict] = Field(default_factory=list)
   ```

---

## 实施顺序

```
PR-A (P0) → PR-B + PR-C + PR-D (P1, 可并行) → PR-E (P2)
```

PR-B、PR-C、PR-D 无文件重叠，可同时进行。

## 验证方案

1. **PR-A:** 检查 fallback SQL 包含 `applicable_review_type` 过滤 + 运行现有测试
2. **PR-B:** 验证 canonical 枚举值 (`"ok"`, `"insufficient"`) 能触发降级/计数
3. **PR-C:** 验证 dict 格式 trigger_conditions 的药物提取正确（不出现 dict/list 字符串噪声）；`format=pdf` 返回 HTTP 501；前端 PDF 按钮禁用或明确提示
4. **PR-D:** 模拟 SSE 断连，仅触发一次状态回查，不会重复 `onComplete/onError`；`npm run build` 通过
5. **PR-E:** 验证 retry 带 `reason` 且记录 `retry_parent_run_id`；详情 API 返回 warnings 字段
6. **全量回归:** `PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v`
