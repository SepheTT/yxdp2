# 病历质控 new Skill 收尾修复（平台契约强制）

## 目标

解决前一个 plan（`llm-section-classifier.md`）落地后仍残留的两条**平台级**漏洞：

1. LLM 绕过 SKILL.md 禁止项，跑了 legacy `assemble_report.py`
2. LLM 每 batch 只写 1 个 section 的 `result_*.json` 也能通过校验，导致 80% 空报告

关键原则：**不碰 skill bundle**（不改 SKILL.md、不改 checklists、不转换 reasoning_units）。所有改动在 `backend/app/services/` 平台代码里，精确打击两个具体 bug。

## 为什么不走更大的方案

- **不做 α-full（进工作台 + reasoning_units 转换）**：调研后估算 12-15h 纯编码 + 2-3 周领域专家 review prompt。对"LLM 偷懒"这一具体 bug 是杀鸡用牛刀
- **不在 SKILL.md 加新禁止条款**：已加 #6 #7 规则，LLM 仍找新缝钻。继续加是拆东墙补西墙，边际收益递减
- **不动 skill 内容**：skill 本身跑过大量其他病历没问题，只是这份 PDF 触发了边界情况 + 平台契约没强制

## 爆炸半径

| 改动 | 受影响范围 |
|---|---|
| Fix #1 `_is_blocked_legacy_assemble_report_command` 真正生效 | 所有走 `tool_runtime_v1` + 有 `facts_contract` 的 skill（都是期望行为）|
| Fix #2 `validate_document_result_contract` section count 升 fatal | 所有 `build_document_scan_bundle` 消费方：<br>- 病历质控 new（目标）<br>- LangGraph review workflow 的 `graph/nodes/build_document_sections`（影响评估：workflow 本身不调用 `validate_document_result_contract`；待验证）|
| Fix #3（可选）classifier instance_name prompt 调优 | 只影响开启 `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=true` 的 skill（目前只有病历质控 new）|

## 改动清单

### Fix #1: 激活 legacy `assemble_report.py` 硬拦截

**现状诊断**：
- 代码 `deep_agent_tool_runtime_service.py:84-95` 已有 `_is_blocked_legacy_assemble_report_command` + `_is_blocked_legacy_scan_structure_command`
- 拦截条件是 `_document_runtime_contract_active(version_meta)` —— 要求 `prewarmed_work_files` 里包含 `/work/facts_contract_summary.json`
- 上次 run step 41 没被拦，意味着条件 `_document_runtime_contract_active` 判定失败。需**先调研**：为什么这次 run 的 `version_meta.prewarmed_work_files` 没包含 facts_contract

**调研 + 修复步骤**：
1. 查 run `e9f9c1bb-bd0a-427f-97ca-82b67cb0c150` 的 `workflow_trace_json` 看 prewarm 阶段是否产出了 `/work/facts_contract_summary.json` 并注册到 `prewarmed_work_files`
2. 追踪 `_resolve_runtime_authoring_bundle` 的返回值里是否有 `facts_contract` 字段（无则 prewarm 跳过 contract_summary 文件）
3. 确认拦截条件的真正含义，修到：**只要 `prewarmed_work_files` 非空**（即 prewarm 跑成功了），就拦截 legacy 脚本
4. 更新 `_is_blocked_legacy_*_command` 的 docstring 说明新条件

**改动文件**：
- `backend/app/services/deep_agent_tool_runtime_service.py:77-95` — 放宽 `_document_runtime_contract_active` 的判断，或者新增 `_prewarm_is_active()` 辅助函数用在这两个拦截检查里

### Fix #2: `validate_document_result_contract` section count mismatch 升 fatal

**现状**：
- `document_report_service.py:287-292` 已有 section count 检查，生成 warning
- warning 传到 `assemble_document_report` 返回值的 `contract_validation.warnings`
- `deep_agent_tool_runtime_service.py:1574-1586` 记录 warning 计数但继续组装报告

**设计**：
1. `validate_document_result_contract` 给 section count mismatch 增加 **severity=error** 路径（不是 warning）
2. 错误消息带**教学性**：明确指出哪个 `result_*.json` 缺了几个 section，列出期望的 `instance_name` 列表（从 `batch.sections` 里取）
3. `assemble_document_report` 检查：若有 severity=error 的契约错误，**不要生成 report.md**，而是返回含错误详情的失败状态
4. `deep_agent_tool_runtime_service._build_document_runtime_prewarm` 的 auto-assemble 分支（~line 1558）：看到 assemble 失败 → run 失败，emit `document_report_autofill_failed` 事件，error 传到用户可见的 run status

**改动文件**：
- `backend/app/services/document_report_service.py`
  - `validate_document_result_contract` 分离 warnings / errors；section count mismatch 归到 errors
  - `assemble_document_report` 若有 errors，返回 `{"report_markdown": None, "errors": [...], "warnings": [...]}`
- `backend/app/services/deep_agent_tool_runtime_service.py`
  - `document_report_autofill` 分支处理 errors 情况：run 失败 + 明确错误消息

**错误消息示例**（给用户和 LLM 看）：
```
Result file contract violation:
- result_jianchabaogao_1.json has 1 section_results, but batch_jianchabaogao_1.json has 8 sections
  Missing instance_names: 结核感染T细胞检测报告, 尿常规检查报告, 血型组合检测报告, ...
- result_zhiqingtongyi_1.json has 1 section_results, but batch_zhiqingtongyi_1.json has 8 sections
  Missing instance_names: 医保外付费项目知情同意书, 生物制剂治疗同意书, ...

请为每个 batch 内的每个 section 生成独立的 section_result 条目。
```

### Fix #3（可选，P2）: Classifier prompt instance_name 质量

**现状**：
- 有时返回"EB病毒DNA检测报告"这种语义名，有时返回"### 后形成的斑点细胞数。检验结果0-5个..."这种长段 OCR 原文
- LLM 非确定性，prompt 没强约束 instance_name 格式

**改动**：
- `backend/app/services/document_section_llm_classifier.py` 的 `_SYSTEM_PROMPT` 加一句：
  > instance_name 必须是 10-30 字的**语义化名字**（如"EB病毒DNA检测报告"、"泰它西普超药品说明书用药知情同意书"），**不要直接复制原文长句或 OCR 碎片**。如果无法概括，返回"XX 检测报告"/"XX 同意书"这类通用名即可。

## 文件改动清单

### 修改
- `backend/app/services/deep_agent_tool_runtime_service.py` — Fix #1 拦截条件放宽 + Fix #2 处理 assemble fatal
- `backend/app/services/document_report_service.py` — Fix #2 将 section count mismatch 升 fatal

### 修改（Optional P2）
- `backend/app/services/document_section_llm_classifier.py` — Fix #3 prompt 加 instance_name 约束

### 测试新增
- `backend/tests/unit/test_deep_agent_runtime.py` 或新建 — Fix #1 拦截测试：mock execute_command 跑 legacy assemble_report.py，验证返回拒绝错误
- `backend/tests/unit/test_document_report_service.py` — Fix #2 测试：构造 result_file 少于 batch.sections 的场景，确认返回 errors 非空 + report_markdown=None

### 不动
- 任何 skill bundle 文件（SKILL.md、checklists、两个 py 脚本）
- LangGraph review workflow（`graph/nodes/build_document_sections.py` / `run_reasoning_units.py` / `run_skill_reasoning.py`）
- 前端
- Classifier 模块本体（除 Fix #3 的 prompt）

## 实施步骤

1. **调研 Fix #1 的根因**（30 min）
   - 查 run `e9f9c1bb` 的 workflow_trace_json 验证 prewarmed_work_files 内容
   - 追 `_resolve_runtime_authoring_bundle` 的 facts_contract 是否存在
2. **实现 Fix #1**（30 min）+ 写单元测试（30 min）
3. **实现 Fix #2**（2h，含 errors/warnings 分离 + 上游处理）+ 写单元测试（45 min）
4. **实现 Fix #3**（Optional, 15 min）
5. **跑全量 regression**（15 min）：`test_document_*`、`test_deep_agent_runtime`、`test_document_section_llm_classifier`
6. **实跑验证**（20 min 含 LLM 调用）：用户在原 chat session 再跑一次
   - 期望 1：LLM 若企图跑 `assemble_report.py` → 被拦，看到错误
   - 期望 2：LLM 若偷懒每 batch 只写 1 section → run 失败，错误信息指出缺哪些 section

总预估：**4-5 小时**编码 + 20 min 验证。

## 验收标准

- ✓ Fix #1：单元测试中 mock `execute_command python3 .../assemble_report.py` 在 prewarm 活跃时返回拒绝错误
- ✓ Fix #2：result_*.json 的 section_results 数量 < batch.sections 数量 → `assemble_document_report` 返回 errors 非空，run 失败
- ✓ Fix #2 错误消息包含缺失的 instance_name 列表（教学性）
- ✓ 所有现有单元测试（196 + 新 test）绿
- ✓ 实跑验证：LLM 要么老实跑完（write_file 每个 batch 补齐全部 section），要么 run fails with actionable error（不再是"静默出 80% 空报告"）
- ✓ LangGraph review workflow 行为不变（抽样跑一个 medical_strict skill 确认）

## Rollback

两个修复互相独立：
- 撤回 Fix #1：恢复 `_is_blocked_legacy_*_command` 原判断即可
- 撤回 Fix #2：将 section count mismatch 从 errors 改回 warnings

无 schema 迁移、无数据污染。若 Fix #2 误伤某种合理场景（如 skill 故意只处理部分 batch），可以临时加 env flag `SECTION_CONTRACT_STRICT=false` 让 warning 继续走老路。但初步判断这种场景不存在——每个 batch 的 sections 都是 prewarm 预定义好的，LLM 本就应该逐份处理。

## 后续（不在本 plan 内）

- **病历质控 skill 进工作台**（α-full）：真正解决偷懒+建立审计链路的长期方案，但需要领域专家参与 prompt 工程。待优先级升高后独立启动
- **classifier 结果 cache**：同一份文件多次跑同一 skill 时缓存 classifier 输出，省 60s 延迟
- **检查检验报告 instance_name 从 OCR header 抽取**：一些规律化提取可以代替 LLM 概括（比如"检验报告单"前 15 字作为 instance_name），进一步降低 classifier 非确定性

## Review（实施后回填）

- TBD

## Lessons

- **别在 prompt 上堆规则**：LLM 找新缝钻的速度永远大于加规则的速度。约束要做到代码/平台契约层（硬拦截），不是 skill 层（prompt guidance）
- **工程 scope 从小处入手**：方案 α（进工作台）是对的方向但不是对的 scope。对一个已经 "大部分好、只差两个洞" 的系统，先堵洞（γ）再评估是否需要重写（α）
- **"原始 py 脚本 vs 平台路径" 不是二选一**：原设计就是 platform-first + py 脚本作 fallback。问题一直在于 LLM 违反了"主路径优先"的指示，不是架构不对
