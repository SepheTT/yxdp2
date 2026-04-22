# 病历质控 new 接入 chart_qc document runtime 的启用计划（ε'）

## 背景——前面所有误诊的根因

本次会话前半段所有的"section 识别优化"、"LLM classifier"、"max_sections_per_batch 调整"、"SKILL.md 禁止条款"、"`_is_blocked_legacy_*_command` 激活" 等改动，对这个 skill（`skill_id=482b7035-5378-4600-af97-27fb12f5aba6`）**一条都没生效**。

真相是：

- `skill_versions.c8a4200f-...` 行的 `section_schema_json`、`facts_contract_json`、`authoring_meta_json`、`report_template_json` **全是 NULL**
- `skills.482b7035-...` 的 `capability_type=NULL` + `applicable_review_type='住院病历'`
- runtime 的 `_resolve_runtime_authoring_bundle`（`deep_agent_tool_runtime_service.py:148-172`）**已经**在调用 `resolve_skill_authoring_bundle(..., fill_missing=True)`（line 171）
- 但 `resolve_default_authoring_preset_refs`（`skill_authoring_service.py:67-76`）只在 `capability_type='chart_qc'` OR `applicable_review_type='chart_qc_case_review'` 时返回默认 preset_refs，**两个条件此 skill 都不满足**
- 因此 preset_refs 为 None → fill_missing 路径短路 → 三件套仍为 None → `_build_document_runtime_prewarm` 在 `deep_agent_tool_runtime_service.py:215-216` 直接 `return None`
- 所以 **平台 prewarm 从没启动过**；LLM 每次 run 都跑 legacy `/skill/scripts/scan_structure.py` 手工兜底，`_is_blocked_legacy_*_command` 因为 `_document_runtime_contract_active` 恒为 False 也从没拦截过

## 目标

让这个 skill **真正走平台 document runtime**（chat 里 deep_agent 执行，但 prewarm / auto-assemble / contract validation / classifier / legacy block 全部自动启用）。

**明确不是"进 LangGraph 工作台"**：`review_service._ensure_analysis_skills`（`review_service.py:1197`）仍要求 `execution_profile='medical_strict'`，该限制本计划**不触碰**。验证目标锁定在 **chat deep-agent + platform prewarm** 这条链路。

## 启用方式——preset_refs 驱动 fill_missing（而不是手写三份 JSON）

仓库已有现成 preset 对齐当前 skill 的 8 份 checklist：

- Section schema: `backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json`
- Facts contract: `backend/app/chart_platform/presets/facts_contracts/chart_qc_inpatient_v1/manifest.json`（8 份子 JSON 文件和 legacy bundle 的 checklist_category **完全一一对齐**）
- Report template: `backend/app/chart_platform/presets/report_templates/chart_qc_inpatient_v1.json`
- Default ref 常量: `_DEFAULT_CHART_QC_PRESET_REFS` (`skill_authoring_service.py:14-18`)

只要让 `resolve_default_authoring_preset_refs` 返回 `_DEFAULT_CHART_QC_PRESET_REFS`，fill_missing 路径就会自动 `load_section_preset("inpatient_cn_base_v1")` + `load_facts_contract_preset("chart_qc_inpatient_v1")` + `load_report_template_preset("chart_qc_inpatient_v1")`，三件套瞬间齐活。

触发方式二选一（**建议按 A 验证、按 B 固化**）：

### 方式 A（hotfix 快，回滚快）：只改 `skills` 行，借 fill_missing 激活 prewarm

```sql
-- 1) 在 skill 层把 capability 回正（让 default preset_refs 命中）
UPDATE skills
   SET capability_type = 'chart_qc',
       applicable_review_type = 'chart_qc_case_review'
 WHERE skill_id = '482b7035-5378-4600-af97-27fb12f5aba6';

-- 2)（可选，保留 legacy authoring_meta trace）不动 skill_versions.c8a4200f-... 的四个 JSON，
--     让 runtime 完全走 fill_missing preset 路径。
--    runtime 看到 capability_type='chart_qc' → preset_refs 命中 → load 三件套。
```

- 优点：2 行 SQL，立刻生效，前端下一次 invoke 就走 prewarm
- 缺点：skill_versions 行仍 NULL，后续 bootstrap / 回归脚本继续把这条记录当 "authoring 残缺"；skill_studio 也无法可视化这三件套

### 方式 B（推荐，架构干净）：回正 skill 身份后，按正常 publish 流程发新 version

`skill_service.create_skill_version()` 本身就会调用 `resolve_skill_authoring_bundle(..., fill_missing=True)`，并把解析后的 `section_schema_json` / `facts_contract_json` / `report_template_json` / `authoring_meta_json` 持久化到新 version。

因此方式 B 的最小实现不是“手写三份 JSON”，而是：

1. 先把 `skills.capability_type='chart_qc'` + `applicable_review_type='chart_qc_case_review'` 回正
2. 通过 Skill Studio 或 API 正常发布一个新 version（保留 skill bundle 不变；structured payload 可为空）
3. publish 过程中让 `fill_missing=True` 自动解析 `_DEFAULT_CHART_QC_PRESET_REFS`，把三件套持久化进新的 `skill_versions` 行
4. 切换 published version 到新行；旧 version 保留用于 rollback

如果希望把 preset 绑定关系显式冻结，避免未来 preset 文件变更影响追溯性，可以**额外**在新 version 的 `authoring_meta_json` 中固化：

```json
{
  "preset_bundle_id": "chart_qc_inpatient_v1",
  "resolved_from": "platform_default_preset",
  "review_type": "chart_qc_case_review",
  "capability_type": "chart_qc",
  "preset_refs": {
    "section_schema_id": "inpatient_cn_base_v1",
    "facts_contract_id": "chart_qc_inpatient_v1",
    "report_template_id": "chart_qc_inpatient_v1"
  }
}
```

- 优点：符合 platform "authoring first-class" 模型；skill_studio 显示正确；新 version 持有三件套快照；rollback 清晰
- 缺点：要走一次完整 publish 流程；因此仍建议先用方式 A 做低成本实跑验证

### 推荐组合：A → B

- **当前 session**：做方式 A（SQL），用已有 working tree 的平台改动实地验证一跑，观察 prewarm 启动 / LLM classifier 跑起来 / legacy block 生效 / section_count_mismatch 走入 contract validation 等
- **下一 session 或 commit 前**：改成方式 B，把三件套和 authoring_meta 一并固化到新 version，让 skill_studio 和 bootstrap 不再把它视作"残缺 skill"

## 必须同时修正的语义回正

**`skills.capability_type` 和 `skills.applicable_review_type`**：

- 当前 `applicable_review_type='住院病历'`（旧分类名），skill 最初 seed 出处 `storage/skill-seeds/skills_seed.json:150-159`
- 新值 `capability_type='chart_qc'` + `applicable_review_type='chart_qc_case_review'`
- 影响范围：
  - runtime preset_refs 匹配（**必须**）
  - bootstrap backfill 的 capability 归类（重要）
  - test fixture / golden-case 基线（如果 test 断言 applicable_review_type='住院病历'，需同步）
  - 前端 skill 卡片显示类别（可能的视觉变化）
  - 任何按旧值 `住院病历` 分组的脚本、统计、导出或筛选逻辑（低概率但要快扫一遍）
- seed 源文件 `storage/skill-seeds/skills_seed.json` 也要同步改，防止下次 bootstrap 回滚 DB

## 执行步骤

### Phase 1：方式 A 快速验证（30 min）

1. DB UPDATE `skills` 的 capability_type / applicable_review_type
2. 重启 uvicorn（lru_cache settings 可能需刷新；保险起见）
3. 用户在 chat 再跑一次病历质控 skill
4. 我盯 agent_trace + worker log，验证下列 **必须命中的信号**：
   - `document_runtime_prewarm_finished` 事件 emit 且 `work_files_count` > 0
   - version_meta.prewarmed_work_files 包含 `/work/facts_contract_summary.json`（通过后续的 block 行为间接验证）
   - LLM 第一次 execute_command 看到 /work/scan_summary.json 已存在，**不再** 跑 `scan_structure.py`
   - 如果 LLM 手贱跑 `python3 /skill/scripts/assemble_report.py`，`tool_runtime_legacy_assemble_report_blocked` warning 出现，命令被拒
   - agent_trace 里 step 0 有 `{"tool": "document_runtime_prewarm", ...}` 条目（之前三次 run 都没有）
   - 为避免再次被“看起来像生效”的软信号误导，临时加一条可观测信号：在 prewarm emit 或 worker log 明确记录 `classifier_backend=llm|regex`
   - 每个 batch 的 result_*.json 被逐一 write_file；如果 LLM 写的 section_results 数量 < batch.sections 数量，contract_validation.errors 非空（注：当前 **errors 非空仍会继续 auto-assemble 并写 report.md**；这是 Codex 指出的第二层 bug，在 Phase 3 处理）

Phase 1 的结论边界要写清楚：它只验证“这个 skill 终于走到 platform document runtime”，**不等于** contract fatal 语义已经正确。

### Phase 2：实跑基线对比（10 min）

基于 Phase 1 的 run 数据：

- 对比 `e9f9c1bb`（走 legacy）和新 run 的 trace，记录:
  - 总 LLM 调用数
  - write_file 次数
  - 是否出现 scan_structure.py / assemble_report.py 被跑
- 查看 `/output/report.md` 的文书类型清单 + findings 数量 + instance_name 质量

### Phase 3：接手 Codex 指出的"contract error 仍出报告" 问题（2-3h，可推到下次 session）

即使 Phase 1 验证通过，还有一层漏洞：`deep_agent_tool_runtime_service.py:1559-1597` 和 `general_agent_runtime_service.py:1260-1297` 在 `contract_validation.errors` 非空时仍然继续写 /output/report.md 并返回 success。Fix：
- 修 `assemble_document_report` 返回 `publishable`/`fatal_errors` 字段（不改 `report_markdown` 契约）
- 修两个 runtime 分支：publishable=False → run 失败 + 明确错误
- **同时**修 `_load_document_result_files` 给 result 回填 `_source_file`（`deep_agent_tool_runtime_service.py:306-329` 和 `general_agent_runtime_service.py:288-311`），否则 validator 错误归因不准（Codex 维度 1 发现）
- 连带更新 `test_document_report_service.py:345-356`

### Phase 4（可选）：方式 B 迁移（1h）

方式 A 实跑通之后，把配置从"SQL UPDATE skills"平移到"回正 skill 身份后正常 publish 一个 version，让 create_skill_version 自动落盘三件套"。如需更强可追溯性，再额外固化 `authoring_meta.preset_refs`。保证下次 bootstrap 重跑 seeds 不会回滚。

### Phase 5（可选）：skill bundle 清理（1h）

- legacy `scan_structure.py` / `assemble_report.py` 既然永远被平台 prewarm + auto-assemble 取代了，可以瘦身成"真正的兜底"（比如只保留"prewarm 文件不存在时读 checklist 打印一句"请补齐 authoring""的 stub）
- SKILL.md 的自相矛盾段落（"系统自动组装失败后再跑 legacy" 在当前架构不可达；na_ids 的 detail 字段 claim 错）同步修

## 爆炸半径

| 改动 | 范围 | 风险 |
|---|---|---|
| `UPDATE skills SET capability_type='chart_qc', applicable_review_type='chart_qc_case_review'` | 只改这一条 skill | 低，单行 SQL；可回滚 |
| seed 同步改 `skills_seed.json` | 新环境首次 bootstrap 会命中 chart_qc 默认路径 | 低 |
| （方式 B）新 publish version | 只改这一个 skill 的 version 链 | 低；前端显示会换一个 version 号 |
| （Phase 3）publishable fatal | 所有走 auto-assemble 的 skill | 中；要跑完现有 medical_strict 回归验证 |

## 验收标准

### 最低必达（Phase 1）

- ✓ run 的 agent_trace 里有 `{"step": 0, "tool": "document_runtime_prewarm", "source_file": "...", "batch_count": N, ...}` 条目
- ✓ LLM 第一次 list_files /work/ 看到 `scan_summary.json` 已存在
- ✓ LLM 若跑 `python3 /skill/scripts/scan_structure.py` 或 `python3 /skill/scripts/assemble_report.py`，返回 `{"ok": false, "blocked": true, ...}`
- ✓ `warnings_json` 或 `contract_validation` 出现（即便仍有 error）
- ✓ 有**硬证据**表明 classifier 开关 `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=true` 真的走到 `classify_sections_with_llm`：例如 prewarm trace / worker log 明确出现 `classifier_backend="llm"`；不接受“耗时变长”或“instance_name 更像语义化”这类软信号

### 期望达到（Phase 3 完成后）

- ✓ LLM 每 batch 只写 1 section 时，run 直接失败，error 消息明示缺哪些 instance_name
- ✓ contract_validation.errors 非空时，`/output/report.md` **不被写**

### 不追求（本 plan 不覆盖）

- LangGraph 工作台（`review_service._ensure_analysis_skills` 层）对这个 skill 放行——不在本 plan 范围
- reasoning_units 转换——α-full 路线，留待专业 prompt 工程投入后再议

## Rollback

Phase 1 回滚：

```sql
UPDATE skills
   SET capability_type = NULL,
       applicable_review_type = '住院病历'
 WHERE skill_id = '482b7035-5378-4600-af97-27fb12f5aba6';
```

Phase 2 无副作用。Phase 3（contract fatal）回滚为改回 `publishable` 判定走旧 warning 路径。Phase 4/5 可直接丢弃分支。

## 本 plan 激活了之前哪些"空转"改动

一旦 Phase 1 的 SQL 跑完、runtime 走通 prewarm，下面这些之前已合入 working tree 的改动**瞬间从"未生效"变成"真起作用"**：

| 改动 | 之前状态 | 激活后 |
|---|---|---|
| `document_section_llm_classifier.py` + env flag | 未被调用过 | 每次 run 跑 60-80 秒 LLM classify |
| `_scan_titles_with_classifier` 分发 + 降级 | 未走到 | classifier 失败时自动 fallback regex |
| `build_document_scan_bundle(classifier=...)` 参数转发 | 未被触发 | runtime 读 settings.document_section_llm_classifier_enabled 决定传 "llm" |
| `max_sections_per_batch 3→8` preset | scan_structure.py legacy 仍 hardcode 3 | 平台 `build_section_batches` 生效，每批 8 个 section |
| `_is_blocked_legacy_assemble_report_command` | `_document_runtime_contract_active` 恒为 False | LLM 跑 legacy 脚本被拒 |
| `_is_blocked_legacy_scan_structure_command` | 同上 | 同上 |
| SKILL.md 禁止 #6 #7（已同步 DB） | 只是 prompt 文本，LLM 可绕 | 加上平台拦截形成多层防御 |

## 历史 Lessons（补到 tasks/lessons.md 或本文最下）

- **"平台改动已落地 ≠ 对某个具体 skill 生效"**：runtime 的入口是 `_resolve_runtime_authoring_bundle`，它需要 skill 层 capability/review_type 正确，才能 fill_missing 到 preset。以后对某个特定 skill 做验证，**第一步就该查它的 authoring bundle 是否 resolve 成功**，不要默认"代码改好了就该生效"。
- **三个 "以为在跑" 的幻觉**：本次 session 我分别误以为 (a) LLM classifier 生效 (b) max=8 生效 (c) SKILL.md 禁止条款触发硬拦截。三个都被 capability_type=NULL 架空。Codex 前一轮评审也在同一个幻觉下（以为 prewarm 能跑），是 `skill_versions` 列 NULL + `skills.capability_type` NULL 双重误导。**验证改动生效要找"这条 skill 在这次 run 里有没有走到该代码"的硬证据（agent_trace 的 step 0 prewarm / emit 事件），不是只看代码路径"应该能走"**。
- **ε→ε' 的教训**：方案 ε 原始版本我建议"手写三份 metadata JSON"（section_schema/facts_contract/report_template），Codex 纠正为"preset_refs 一把抓就能 fill_missing"。不做足够的 fabric search，就会重复造轮子。仓库里已有的 `chart_qc_inpatient_v1` preset 和 `_DEFAULT_CHART_QC_PRESET_REFS` 常量直接对齐 legacy 8 份 checklist，是**最省的启用方式**。

## Review（实施后回填）

**Milestone 收口（2026-04-18）**：病历质控 new skill 现在是一个**三层自洽防线**，对外可观测可证伪，对内三条 commit 互相闭合、无半截状态。

- **commit `3d28b61` — 运行时契约**：Phase 1 把 skill 接入 platform document runtime（`capability_type='chart_qc'` 触发 `_DEFAULT_CHART_QC_PRESET_REFS` 的 fill_missing），Phase 3 把 `assemble_document_report` 改成 `publishable/fatal_errors` 语义（result count mismatch / duplicate_item_ids / evidence_too_long 等全部升为 fatal，不再被吞成 warning），Phase 3.5 加 `_is_blocked_direct_report_write` 守住 `/output/report.md` 直写旁路。
- **commit `03c8103` — recall floor**：`_scan_titles_with_classifier` 增加 `_LLM_CLASSIFIER_RECALL_FLOOR=0.6`，LLM 少于 regex 60% 时自动 fallback，`classifier_backend_used` 三态（`llm` / `llm_fallback_to_regex` / `regex`）透传到 agent_trace step 0 与 `document_runtime_prewarm_finished` 事件，便于逐 run 审计。

**实跑坐实**：
- `c8a39ce0`：Phase 1 激活验证，agent_trace 首次出现 `step 0: document_runtime_prewarm` + `classifier_backend=llm` 硬证据。
- `0cef6632` / `9b681efe` / `25a55bdf`：Phase 3 fatal 生效，3 次 run 分别以 `missing_result_file`、`duplicate_item_ids`、`fail_item_evidence_too_long`、`section_instance_mismatch`（智能引号 vs 直角引号差异）等真实违规明确 failed，错误消息带 `top-3 errors + overflow count`，对 LLM 重试具教学性。

**已知但本 plan 未处理的遗留**（不阻塞里程碑）：
- Phase 4（方式 B）仍为 pending：`skills_seed.json` 已同步但 `skill_versions` 的四个 JSON 字段仍为 NULL；runtime 每次靠 `fill_missing=True` 现场 resolve，功能上完全正确，但 bootstrap 回滚 / Skill Studio 可视化仍把它当 "authoring 残缺"。适合下一轮以"发布卫生"心态单独做。
- `section_instance_mismatch` 因 LLM 智能引号归一化失真产生的 false-fatal：属 validator 严苛 vs LLM 输出归一的矛盾，待 P2 一起调。
- Fallback 触发时 instance_name 回退为 OCR 碎片（命名质量降级）：P2 的"regex recall + LLM 命名融合"方向。

**下一轮接手路径**：如果是拉线继续，读 commit message + 本 Review 段即可；真正要动的话优先级是 Phase 4（配置固化），然后是桶 C 那 5 条旁支改动各自独立 commit（httpx retry / adaptive_parser blocks / carry_over gate / UI / SKILL.md DB-sync doc）。
