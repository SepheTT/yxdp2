# External API Run Result Audit Console — Plan (2026-05-17, rev3)

> rev2 修订点（基于二次 review）：
> - 把 `doctor_report.markdown` / `legacy result` 从"防御性兜底"升级回"必修"：历史 commit `eff319cb fix: project case review external api results` 之前的 result_json 真实包含 markdown，DB 里现存数据**不可信**
> - 新增 artifact 安全投影（当前 inspect 直接返回 `storage_key`，与"不暴露内部 storage path"的目标冲突）
> - 新增 `request_summary` 白名单（不返回 raw request_json，但要回答"调用方传了什么"，否则审计闭环不全）
> - 明确 list 为 **recent-only 审计视图**，加时间范围 `created_from / created_to`，不做 cursor/total（V0 妥协，UI 文案明示）
> - counts 字段改回真实键名 `{issue, needs_plan, ok, insufficient}`（rev1 写的 `actionable/high_risk/medium/low` 是凭空想象的，已删）
> - 前端抽 `ExternalRunResultView` / `CaseReviewReportResultView` 共享组件，避免 global 页与 skill detail 双份渲染
> - global page 必须从 URL query 初始化 filter state（Skill detail "查看全部" 跳链才能生效）
> - 删除"console.log 一条真实 finding"开发建议，改用 contract + fixture
> - Manual 验收第 5 步改为查具体敏感字段名而非泛搜 `.pdf`
>
> rev3 修订点（基于再次 review）：
> - 修正 unknown/unversioned result 语义：`dict` 结果即使缺 `schema_version` 也要递归 sanitize 后 generic 展示，不能一律 `raw_unavailable`
> - `raw_unavailable` 仅用于非 dict、解析异常、或无法安全投影的脏数据；避免审计台对非 case-review skill 失去可用性
> - `request_summary.file_count / file_content_types` 的事实源明确改为 artifact rows，而不是只从 `request_json` 猜
> - PR-B 前端不再是可选 polish；**Backend-only 不算闭环**，DoD 必须包括全局页 + Skill detail tab 可看结构化结果
> - 前端测试不再依赖纯 source-scan；必须通过组件级 render / 纯渲染 helper / Browser 手工验收之一证明 UI 真能用

## 背景

External API 调用通道底层已经在写：

- `external_skill_runs.result_json` 已写入；**新写入** 时 facade 通过 `_project_external_doctor_report` (`backend/app/external/adapters.py:463`) 剥离 markdown，但该投影是 commit `eff319cb` 才加的，**历史 row 仍可能包含 `doctor_report.markdown`**
- `inspect_external_skill_run()` 已返回 `result_present`、`artifacts`（**含 storage_key！**）、`internal`、`error_json`，但 **不返回 `result_json` 本身**
- `list_external_skill_runs()` 仅支持 `tenant_id / status / limit(<=100)` 筛选，无时间范围、无分页

管理后台无法看到"外部调用方拿到了什么 result"，也无法按 skill/exposure 聚合审计。

## 目标 / 非目标

**目标**：补 admin 后台"安全结果审计台"——按 skill / exposure / tenant / 时间范围聚合 + 安全投影后的 result / request_summary / artifact metadata + 0516 case_review_report 结构化渲染。

**完成定义（DoD）**：PR-A 只完成后端投影能力，不能单独宣称产品闭环；只有 PR-B 完成后，全局 External APIs 页面与 Skill detail External API tab 都能看到同一条 run 的安全结构化结果，才算该能力可用。

**非目标**：
- 不改 external API 协议、不重发 0516
- 不引入 max_parallel
- 不做大盘统计报表
- 不暴露 `request_json` 原文 / `adapter_trace_json` / `request_fingerprint_json` / `storage_key` / `stored_path` / 任何内部文件系统路径
- 不做全量分页（V0 仅 recent-only + 时间范围；上线后量大再补 cursor）

## 安全投影边界（强约束）

### 必须 sanitize 的字段（递归剥离）
- `result.doctor_report.markdown` —— legacy run 残留风险
- 任何层级出现的 `markdown` key（防御性，case_review_report v1 已知不该有）
- 任何层级出现的 `stored_path` / `storage_key`
- 任何 absolute filesystem path 形态字符串（不主动 detect，但**白名单**式投影从源头避免）

### result 字段：白名单 + 黑名单组合
- **白名单优先**：按 `result.schema_version` 路由
  - `case_review_report/v1`：保留 `schema_version / final_outcome / overall_risk_level / overall_summary / counts / actionable_findings / findings / artifacts / doctor_report`；其中 `doctor_report` 仅保留 `headline / counts / items`，**强制 `doctor_report.pop("markdown")`**
  - 其他 schema：通用 sanitize（递归 pop `markdown / storage_key / stored_path`），其余原样返回
  - `schema_version` 缺失但 `result_json` 是 dict：视为 `unversioned` generic JSON，递归 sanitize 后返回；不能隐藏为 `raw_unavailable`
- **黑名单兜底**：递归遍历 dict/list，统一 pop 上述黑名单 key
- **不可安全展示**：仅当 `result_json` 非 dict、无法解析、或 sanitize 过程异常时返回 `{"schema_version": "unknown", "raw_unavailable": true}`，并保留错误摘要供排障；不得把合法 dict 结果误判为 unavailable

### artifact 字段：纯白名单
仅返回 `artifact_id / client_file_id / original_name / content_type / sha256 / size_bytes / created_at`。
**禁止**返回 `storage_key`。

### request_summary：纯白名单
- 来源分两类：`external_skill_id / mode / client_reference_id / has_patient_context / input_keys` 来自 `request_json`；`file_count / file_content_types` 来自 artifact rows
- `external_skill_id`、`mode`、`client_reference_id`
- `has_patient_context: bool`（不返回 patient_context 原文）
- `file_count: int`（从 artifact rows 计数，不从 request_json 猜）
- `file_content_types: list[str]`（从 artifact rows 去重）
- `input_keys: list[str]`（顶层 key 名，不含值）
- **明确不返回**：自由文本 / patient_context 原文 / PDF 内容 / 任何 storage path / 任何 raw input value

---

## PR 拆分

**PR-A（Backend）**：list 筛选 + inspect 三层安全投影（result / artifact / request_summary）+ backend 单测
**PR-B（Frontend）**：External APIs 页面共享渲染组件 + Skill detail External API tab recent runs + URL query 初始化。PR-B 是产品闭环的硬门槛，不允许只合并 PR-A 后声称"后台能看结果"。

---

## PR-A：Backend

### 改动文件
- `backend/app/services/external_skill_facade_admin_runtime_service.py`
- `backend/app/api/v1/external_admin.py`
- `backend/tests/unit/test_external_skill_facade_pr5.py`（或新增专项 file，建议 `test_external_admin_inspect_safe_projection.py`）

### Todo

#### list 筛选
- [ ] `list_external_skill_runs()` 增加 kwargs：`external_skill_id / skill_id / exposure_id / created_from / created_to`
- [ ] 保留现有 `tenant_id / status / limit`（默认 50，最大 100）
- [ ] 路由层 `/admin/external/skill-runs` 同步加 `Query(None)` 参数
- [ ] **不**做 offset/cursor/total_count（V0 妥协，UI 上明示"最近 N 条"）
- [ ] 性能口径：V0 不加索引；若 `external_skill_id` / `(skill_id, created_at)` 上线后数据量 > 50k 行再补 `idx_external_runs_external_skill_created` / `idx_external_runs_skill_created`，本 PR 在 task plan 里记录但不实施

#### inspect 三层安全投影
- [ ] 新增私有函数 `_project_admin_external_result(result_json: dict | None) -> dict | None`
  - 入参：raw `result_json`（DB 取出）
  - 出参：sanitize 后 dict
  - 行为：白名单按 `schema_version` 路由；黑名单递归 pop `markdown / storage_key / stored_path`
  - `case_review_report/v1`：走强 contract 投影，剥离 `doctor_report.markdown`
  - `schema_version` 缺失但 `result_json` 是 dict：递归 sanitize 后返回 generic JSON，并补 `schema_version="unversioned"` 供前端路由
  - 未知 `schema_version` 且 `result_json` 是 dict：递归 sanitize 后返回 generic JSON，不隐藏业务结果
  - `result_json` 非 dict / 解析异常 / sanitize 异常：返回 `{"schema_version": "unknown", "raw_unavailable": true}`，**不**抛错
- [ ] 新增私有函数 `_project_admin_artifacts(rows) -> list[dict]`
  - 白名单：`artifact_id / client_file_id / original_name / content_type / sha256 / size_bytes / created_at`
  - **不**返回 `storage_key`
- [ ] 新增私有函数 `_build_request_summary(request_json: dict | None, artifact_rows: Sequence[Mapping[str, Any]]) -> dict | None`
  - 白名单：`external_skill_id / mode / client_reference_id / has_patient_context / file_count / file_content_types / input_keys`
  - `file_count / file_content_types` 必须来自 artifact rows；`request_json` 只负责 caller payload 的顶层结构摘要
  - 不返回 raw value
- [ ] `inspect_external_skill_run()` 改造：
  - SELECT `result_json / request_json`（已在 row 里，无需改 SQL）
  - SELECT artifacts 时 **继续** SELECT `storage_key`（内部需要做 sanity check），但 return 前走 `_project_admin_artifacts()`
  - 返回字段新增：`result: dict | None`（成功 run 才有）、`request_summary: dict | None`
  - 保留 `result_present`、`artifacts`、`internal`、`error_json`（旧 UI 兼容）

#### Backend 单测（关键）
- [ ] `test_list_external_skill_runs_filters_by_external_skill_id`
- [ ] `test_list_external_skill_runs_filters_by_skill_id`
- [ ] `test_list_external_skill_runs_filters_by_exposure_id`
- [ ] `test_list_external_skill_runs_filters_by_created_range`
- [ ] `test_list_external_skill_runs_preserves_tenant_and_status_filters`（回归）
- [ ] `test_inspect_returns_safe_result_for_case_review_v1`：构造 result 含 actionable_findings，inspect 返回完整字段
- [ ] `test_inspect_strips_legacy_doctor_report_markdown`：**手动往 DB 写 legacy result** `{"doctor_report": {"markdown": "LEAKED 病历摘录..."}}`（模拟 eff319cb 之前的历史 row）→ inspect 返回 `result.doctor_report` 不含 `markdown`，且 response JSON 序列化后字符串 `"LEAKED"` 零命中
- [ ] `test_inspect_strips_markdown_at_any_depth`：构造 result `{"foo": {"bar": {"markdown": "x"}}}` → 输出递归剥离
- [ ] `test_inspect_artifact_projection_omits_storage_key`：DB 写入含 storage_key 的 artifact → inspect 返回不含
- [ ] `test_inspect_request_summary_whitelist_only`：DB 写入含 `patient_context: {...PHI...}` 的 request_json → inspect 返回 `request_summary.has_patient_context=true` 但**完整 response JSON 不含 PHI 字符串**
- [ ] `test_inspect_omits_adapter_trace_and_fingerprint`
- [ ] `test_inspect_unversioned_dict_result_falls_back_to_generic_sanitized_json`：schema_version 缺失但 result 是 dict → 返回 sanitized generic JSON，补 `schema_version="unversioned"`，不丢业务字段
- [ ] `test_inspect_unknown_schema_dict_falls_back_to_generic_sanitized_json`：未知 schema_version 但 result 是 dict → 返回 sanitized generic JSON，不 `raw_unavailable`
- [ ] `test_inspect_non_dict_result_is_raw_unavailable`：result_json 非 dict → `raw_unavailable: true`，不抛错
- [ ] `test_inspect_request_summary_file_counts_come_from_artifacts`：request_json 不含文件字段，但 artifacts 有 2 行 → `file_count=2` 且 content types 来自 artifacts
- [ ] `test_inspect_failed_run_returns_error_json_and_no_result`

### 验收
- `curl /admin/external/skill-runs?external_skill_id=chart_qc_0516.v1&created_from=2026-05-01` 只返回 0516 且在时间范围内的记录
- `curl /admin/external/skill-runs/<id>` 返回 `result.actionable_findings` + `request_summary.has_patient_context=true` + `artifacts[].original_name`
- response JSON 全文搜索：`storage_key` / `stored_path` / `markdown` / patient_context 实际 PHI 字符串 → 全部零命中
- 所有新增单测通过

---

## PR-B：Frontend

### 改动文件
- `frontend/src/lib/api.ts`（client + 类型）
- `frontend/src/app/(admin)/external-apis/page.tsx`（global 页）
- `frontend/src/components/skill-editor/ExternalApiPanel.tsx`（skill detail tab）
- `frontend/src/components/external-runs/ExternalRunResultView.tsx`（**新建**，共享渲染）
- `frontend/src/components/external-runs/CaseReviewReportResultView.tsx`（**新建**，专渲 v1）
- `frontend/src/lib/external-facade.test.ts`（**已存在**，手写 tsx test runner，追加 case）

### Todo — 类型与 API client
- [ ] `listAdminExternalRuns({ external_skill_id?, skill_id?, exposure_id?, created_from?, created_to?, ... })`
- [ ] `AdminExternalRunInspection` 顶层新增 `result: ExternalRunResult | null` 与 `request_summary: RequestSummary | null`
- [ ] `ExternalRunResult` discriminated union 按 `schema_version`：
  ```ts
  type ExternalRunResult =
    | CaseReviewReportV1
    | { schema_version: 'unknown'; raw_unavailable: true }
    | { schema_version: 'unversioned'; [k: string]: unknown }
    | { schema_version: string; [k: string]: unknown };  // 其他 schema fallback
  ```
- [ ] `CaseReviewReportV1` 字段按 backend contract + 现有单测 fixture 确定（不要"console.log 一条真实 finding"那种开发方式）

### Todo — 共享渲染组件
- [ ] `ExternalRunResultView`：根据 `schema_version` 路由
  - `case_review_report/v1` → 渲染 `<CaseReviewReportResultView result={...} />`
  - `unversioned` / 其他 schema → JSON `<pre>` fallback + "未知 schema，已安全降级展示" 提示
  - `raw_unavailable: true` → 灰色提示 "result 数据不可用（schema 异常或 legacy 脏数据）"
- [ ] `CaseReviewReportResultView`：
  - 顶部 badge：`final_outcome` / `overall_risk_level` / `overall_summary`
  - counts 展示：**仅展示 result 实际包含的键**（`issue / needs_plan / ok / insufficient` 是 v1 的真实键），**不要假设有 high_risk/medium/low**；缺失键不显示
  - `actionable_findings` 列表，每条卡片字段按 contract + fixture 取（不要凭空假设 `checkpoint_id / rule_id` 一定有，先按 contract 确认，无则不渲染该行）
  - evidence quotes 折叠区，顶部一行提示："以下为外部调用方所见 result，含病历摘录，仅供审计"
  - "查看 JSON" 切换按钮（fallback / debug）

### Todo — Global External APIs 页面
- [ ] **URL query 初始化**：页面 mount 时从 `useSearchParams()` 读 `external_skill_id / skill_id / exposure_id / tenant_id / status / created_from / created_to`，回填 filter state；filter 变化时写回 URL（`router.replace`）
- [ ] Recent runs 工具栏：增加 `external_skill_id`（free text）+ `skill_id`（free text 或 selector）+ 时间范围 picker
- [ ] **明示 "最近 N 条审计视图（最多 100 条）"** 文案在列表上方
- [ ] Inspect 面板分区（5 块）：
  1. **Run summary**（external_run_id / tenant / external_skill_id / status / created_at / worker_*）
  2. **Request summary**（external_skill_id / mode / client_reference_id / has_patient_context / file_count / file_content_types / input_keys）—— **新增**，回应审计闭环；`file_count/file_content_types` 明确来自 artifact metadata
  3. **Internal run**（review_run_id / general_run_id → 跳转路径必须在实现前用当前 router 文件核准，禁止凭猜测；路径定义在 component 内常量）
  4. **Result**（`<ExternalRunResultView result={inspection.result} />`）
  5. **Artifacts**（顶层 artifacts 数组，文件名 / size / mime / sha256；**绝不展示 storage_key**）
  6. **Error**（status=failed/aborted 时显示 `error_json`）

### Todo — Skill detail External API tab
- [ ] `ExternalApiPanel.tsx` 在 `status` 子 tab 下追加 "最近外部调用" 小面板
- [ ] 默认 `listAdminExternalRuns({ skill_id: currentSkill.skill_id, limit: 10 })`
- [ ] 每条显示：`created_at / external_skill_id / status / external_run_id`
- [ ] "Inspect" 复用 `<ExternalRunResultView />`（弹窗或 inline expand）
- [ ] "查看全部" 链接：`/external-apis?skill_id=<skill_id>`（依赖 global page URL query 初始化）

### Frontend 测试（追加到 `external-facade.test.ts`，沿用手写 test runner）
- [ ] 测试方式要求：不接受单纯 source-scan 证明 UI 可用。若不引入 React Testing Library，则至少抽出纯渲染/格式化 helper，并用 mock inspection/result 验证输出字符串；同时保留 Browser/DevTools 手工验收。
- [ ] `listAdminExternalRuns` 调用包含 `skill_id / external_skill_id / exposure_id / created_from / created_to` query string
- [ ] `ExternalRunResultView` 在 mock result `{doctor_report: {markdown: 'LEAKED'}}` 时：**渲染输出字符串不含 `LEAKED`**（用 JSDOM 或纯函数 render-to-string）
- [ ] `CaseReviewReportResultView` 对 `actionable_findings: []` 显示空态，不崩溃
- [ ] `CaseReviewReportResultView` 对 counts 缺 `high_risk` 键时不渲染该项（不假设字段存在）
- [ ] schema_version != `case_review_report/v1` 或 `schema_version="unversioned"` 时走 sanitized JSON fallback
- [ ] `raw_unavailable: true` 时显示降级提示
- [ ] global page URL query → filter state 初始化（snapshot test：模拟 `?skill_id=xxx` 后 filter 中应回填）

### 验收
- `/external-apis?skill_id=<0516_skill_id>` 直接打开就是过滤后的列表
- Inspect 看到 Result + Request summary 两块
- Generic / unversioned skill run 也能看到 sanitized JSON fallback，而不是灰掉不可用
- 页面 DOM 全文检索：`storage_key` / `stored_path` / 实际 PHI 字符串 → 零命中
- 0516 skill detail External API tab 能看到同一条 run 并跳回 global
- `npm run build` 通过；至少完成一次 Browser/DevTools 手工检查，确认 UI 入口、过滤器、Inspect 面板和 Skill detail tab 均可用

---

## 全局 Manual 验收（修订版）
- [ ] Step 1：用 0516 external API 真跑一次（脚本 `scripts/publish_chart_qc_0516_skill.py` + curl）
- [ ] Step 2：`/external-apis` 不筛选能看到这条 run
- [ ] Step 3：按 `external_skill_id=chart_qc_0516.v1` 筛选只剩这条
- [ ] Step 4：点 Inspect → 看 Result 区结构化展示 `actionable_findings`、Request summary 区显示 `has_patient_context / file_count`
- [ ] **Step 5（修订）**：DevTools 全文搜以下字符串，**每一项零命中**：
  - `storage_key`
  - `stored_path`
  - `"markdown"`（带引号，避免误命中 lucide 图标）
  - 已知 patient_context PHI 实际值（如测试用的患者姓名 / 身份证号片段）
  - 任何形如 `/storage/` `/tmp/` `/var/` 的绝对路径
  - **不查 `.pdf`**（artifact original_name 合法包含）
- [ ] Step 6：进到 0516 skill detail → External API tab → 看到同一条 run → 点"查看全部"跳回 global，filter 已预填
- [ ] Step 7：**手动 SQL 注入一条 legacy result**（带 `doctor_report.markdown="历史泄漏内容"`）到 DB → inspect → Result 区不显示 markdown，Step 5 字符串检索不命中
- [ ] Step 8：backend `python -m unittest discover -s backend/tests` + frontend `npm run build`，无回归

---

## 推荐执行顺序
1. PR-A：先写 `_project_admin_external_result / _project_admin_artifacts / _build_request_summary` 三个纯函数 + 单测，跑通后再接 `inspect_external_skill_run` 主体改造
2. PR-A：补 list 五个筛选维度 + 路由层
3. 让 Claude 严格 review PR-A
4. PR-B：先写 `ExternalRunResultView / CaseReviewReportResultView` 共享组件 + frontend 测试（mock 数据）
5. PR-B：接 global page（含 URL query 初始化）
6. PR-B：接 Skill detail tab
7. Manual 8 步验收
8. PR-B review

## 风险与遗漏检查清单（与二次 review 一一对应）

| 检查项 | 状态 |
|---|---|
| legacy result_json 含 markdown 历史脏数据 | ✅ 已纳入 sanitize + 专项单测 + Manual Step 7 |
| artifacts.storage_key 暴露 | ✅ 已纳入 `_project_admin_artifacts` 白名单 |
| request 信息完全缺席导致审计半闭环 | ✅ 已纳入 `request_summary` 白名单 + 单测；文件统计从 artifacts 来 |
| schema_version 缺失导致合法 generic skill result 被隐藏 | ✅ 改为 unversioned generic sanitized fallback，非 dict 才 raw_unavailable |
| list 无分页但声称"所有调用记录" | ✅ 改为 "recent-only 审计视图（≤100 条）" + 时间范围 + UI 文案明示 |
| filter 字段索引性能 | ✅ V0 不加，task plan 记录阈值后置策略 |
| 前端假设 counts 含 `actionable/high_risk/...` | ✅ 改为只展示实际键，真实键 = `issue/needs_plan/ok/insufficient` |
| 前端假设 finding 含 `checkpoint_id/rule_id` | ✅ 按 contract + fixture 确认，缺则不渲染 |
| 渲染逻辑双份维护 | ✅ 抽 `ExternalRunResultView` 共享 |
| Skill detail "查看全部" 跳链失效 | ✅ global page 必须从 URL query 初始化 filter state |
| 只做后端导致 UI 无法使用 | ✅ DoD 明确 PR-B 是硬门槛，backend-only 不算闭环 |
| Manual Step 5 `.pdf` 零命中标准过松/过严 | ✅ 改为查具体敏感字段名 |
| admin 查看 PHI 是否需审计日志 | ⏸ V0 不做（admin 本就可访问 review_runs；后续若合规要求再补 audit_log entry） |
| 内部 run 跳转 URL | ✅ 实现前必须用当前 router 文件核准；核准后再在 component 内定义常量 |

## 一句话结论
"API 调用结果审计台" = inspect 三层安全投影（result sanitize / artifact 白名单 / request_summary 白名单）+ list 五维筛选（recent-only + 时间范围）+ case_review_report/v1 结构化渲染（共享组件）；再次 review 的 P1 已纳入，尤其是 generic/unversioned result 不隐藏、request_summary 文件统计从 artifacts 来、PR-B 前端为硬门槛；剩余 PHI 查看审计日志按 V0 不做、上线后再评估。
