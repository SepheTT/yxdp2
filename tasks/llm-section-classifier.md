# LLM Section Classifier — 文书结构识别 LLM 化

## 目标

将 `build_document_scan_bundle` 的 section 识别从纯 regex 升级为**可选**的 LLM 驱动模式，解决"不同医院病历排版差异大，regex + 行长 heuristic 均不可靠"的根本问题。

**用户约束**：上传病历页数 ≤ 200 页（单次 LLM 调用可覆盖）。

## 背景调整（2026-04-17 补）

原计划以为"chat 和 workbench 共用 `build_document_scan_bundle`，一处改动两边受益"。后续调研发现：

- 工作台（LangGraph review workflow）在 `review_service._ensure_analysis_skills` 这一层**只接受 `execution_profile='medical_strict'` 的 skill**
- 病历质控 new（`skill_id=482b7035`，`execution_profile='general_flexible'` + `runtime_mode=deep_agent`）**根本进不去工作台**，`POST /skill-runs` 会 422（`'is not an analysis skill'`）
- 尝试改 resolver 让 skill_scope='case' 优先进工作台 → 仍被 `_ensure_analysis_skills` 拒掉 → 已回滚

**因此本 plan 只优化 chat 路径**（`deep_agent_tool_runtime_service._build_document_runtime_prewarm` 这一条调用 `build_document_scan_bundle` 的链路）。

"让 deep_agent case skill 进工作台"是独立架构问题（要在 LangGraph 里加 deep_agent 执行分支、跳过 reasoning_units/facts_contract 节点），不在本 plan 范围。

## 爆炸半径（opt-in 设计，默认 off）

| 调用点 | 文件:行号 | 本次是否改行为 |
|---|---|---|
| **病历质控 skill chat 运行** | `deep_agent_tool_runtime_service.py:222` → `build_document_scan_bundle` | ✅ 改走 LLM（env flag 开启后）|
| 其他 deep_agent skill chat 运行 | `general_agent_runtime_service.py:182` → `build_document_scan_bundle` | 保持 regex（除非也 opt-in）|
| **药学点评 LangGraph 工作流**（medical_strict skill）| `graph/nodes/build_document_sections.py:124` → `build_document_scan_bundle` | ❌ 绝对不碰，保持 regex |
| `chart_studio.py` / `skill_authoring_service.py` / `bootstrap.py` | 只用 `load_section_preset` | 不受影响 |
| 现有单元测试（4 套件）| `test_document_*.py` | 不改，全绿 |

**默认行为**：env flag 未开启 → 所有调用保持 regex → 零行为变化。

**opt-in 激活**：设置 `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=true` 后，仅 `deep_agent_tool_runtime_service` 的 prewarm 路径传 `classifier="llm"` 给 `build_document_scan_bundle`。其他两个调用点仍传 regex。

## 架构（加法、不替换）

```python
# document_runtime_service.py
def build_document_scan_bundle(
    ...,
    classifier: str = "regex",   # 新参数，默认不变
):
    if classifier == "llm":
        titles = scan_all_section_titles_with_llm(parsed_text, section_schema=...)
    else:
        titles = scan_all_section_titles(parsed_text, section_schema=...)  # 原逻辑
    # 后续 dedupe / split / batch 生成逻辑共用，不变
```

## 文件改动清单

### 新增

- `backend/app/services/document_section_llm_classifier.py`
  - `classify_sections_with_llm(parsed_text, section_schema) -> list[title_dict]`
  - 一次性 LLM 调用，输入 parsed_text + section_schema.sections 描述
  - 输出与 regex 版相同的 title dict 列表（`char_pos`、`section_type`、`instance_name`、`matched_keyword`、`checklist_category`、`semantic_roles`、`is_required`、`is_multi_instance` 字段全部兼容）
  - JSON 解析失败 / LLM 超时 → 返回空列表触发上游降级（或抛异常由 prewarm 层捕获 fallback）

### 修改（backend）

- `document_runtime_service.py` — `build_document_scan_bundle` 增加 `classifier: str = "regex"` 参数
- `deep_agent_tool_runtime_service.py` — `_build_document_runtime_prewarm` 根据 settings flag 决定 classifier，并在 LLM 失败时捕获异常、降级为 regex
- `core/config.py` — 新增 `document_section_llm_classifier_enabled: bool`（env: `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED`, 默认 False）

### 修改（env）

- `.env`（项目根）—— 新增 `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=true`（实施人验证通过后再开；默认 plan 先 false）

### 新增测试

- `backend/tests/unit/test_document_section_llm_classifier.py`
  - mock LLM 响应，验证 title dict 结构
  - 验证 char_pos 映射到原 parsed_text 的正确位置
  - 验证 multi-instance 处理（同类型多实例保留）
  - 验证 JSON 解析失败时的 fallback 行为
  - 验证 `build_document_scan_bundle(classifier="llm")` 端到端生成兼容的 scan_summary / batch_files

### 不动

- `document_section_service.scan_all_section_titles`（原 regex 版保留）
- `graph/nodes/build_document_sections.py`
- 其他所有现有测试
- 前端代码（全部走后端产出的 `/work/scan_summary.json`，无感知）

## LLM classifier 设计

### Prompt 结构

```
# 系统提示
你是住院病历文书结构识别助手。给定病历全文和"文书类型定义"，
输出每个文书实例的起始字符位置 + 类型。

# 用户输入
section_defs: [
  {section_type: "病案首页", keywords: ["病案首页", "住院病案首页"], is_multi_instance: false, ...},
  {section_type: "入院记录", ...},
  ...
]

parsed_text: """<<<PAGE 1>>>
...整份病历文本...
"""

# 要求
返回 JSON 数组（按 char_pos 升序）：
[
  {
    "section_type": "病案首页",
    "instance_name": "住院病案首页",
    "char_pos": 0,
    "page_no": 1,
    "matched_keyword": "病案首页"
  },
  ...
]

判断规则：
- 标题可能嵌在长行里、前后粘连正文（OCR 常见），只要上下文显示这里开始一份新文书，就算
- 正文里引用另一份文书的同名词（如"详见入院记录"）不算 section 起点
- 多实例文书（如日常病程记录、查房记录、知情同意书）每次出现都是独立 section
- is_multi_instance=false 的文书（如病案首页、入院记录、出院记录）全文只出现一次
```

### LLM 选型

复用 `_call_llm_raw_messages`（`general_task_service.py`），走当前 MiniMax-M2.5 + chocwell。

### 输出解析

- 要求模型输出严格 JSON 数组
- parse 失败 → 捕获异常 → 由 `_build_document_runtime_prewarm` 上层降级为 regex + 在 trace 里标记 `llm_classifier_failed`

### 成本 / 延迟

- 单次 call，input ~50-100K tokens，output 几百-几千 tokens
- 预计 +20-40 秒延迟
- 成本预计每次运行 +几分钱（按 MiniMax chocwell 代理定价）

## 实施步骤

1. 写 classifier 模块（`document_section_llm_classifier.py`）
2. 写 classifier 单元测试（mock LLM）
3. 扩展 `build_document_scan_bundle` 接受 classifier 参数
4. 加 config flag（`document_section_llm_classifier_enabled`）
5. 接入 prewarm（`_build_document_runtime_prewarm` 根据 flag 选择 classifier，失败降级）
6. `.env` 先不开 flag；手动验证：
   - (a) flag off：回归现有 chat 跑通（regex 路径，应和现状一致）
   - (b) flag on：对当前济南儿童医院病历（`kb_doc=22ee3672`）实跑，对比 scan_summary.json 的 sections 列表
7. 回到 chat 再跑一次病历质控 skill，检查 report 是否能识别到主要文书 + checklist 跑起来
8. 绿跑后把 `.env` flag 保留 on；做测试套件回归确认 LangGraph review workflow 仍然绿

## 验收标准

- ✓ flag off 时：所有路径（chat、工作台、其他 skill）行为和现在一致
- ✓ flag on 时：济南儿童医院病历能识别到 ≥ 7 类主要文书（病案首页、入院记录、首次病程、日常病程、上级医师查房、出院记录、知情同意书），section 总数在合理范围（10-30）
- ✓ chat 里跑病历质控 skill，`/work/scan_summary.json` 含正确 section 列表，后续 batch 流程能产出正常 report（不再是"92 噪声"或"0 sections 降级手动切段"）
- ✓ 工作台路径（medical_strict skill）完全不受影响，回归测试绿
- ✓ 现有 `test_document_*.py` 全绿（不改它们）
- ✓ LLM 失败 / 超时 → 自动降级为 regex，trace 标记 `llm_classifier_failed`，不中断流程

## Rollback

出问题时 `DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED=false` → 立即回到 regex。无 schema 迁移、无数据污染，纯环境变量切换。

## 后续（不在本 plan 内）

- **病历质控 skill 进工作台**：需要在 LangGraph workflow 里给 `execution_profile=general_flexible + skill_scope=case` 加新分支（跳过 reasoning_units / facts_contract 节点，复用 deep_agent_tool_runtime 执行），并放宽 `review_service._ensure_analysis_skills` 校验。独立 2-3 天的架构工作。
- **把 SKILL.md 的 "scan_structure=0 时手动切段" fallback 改成"拒绝出报告"**：防止 LLM 在 classifier 失败时自由发挥掩盖问题（CLAUDE.md 要求"evidence-constrained"）。小改动但要对齐质控策略。

## Review（按 CLAUDE.md 要求，实施后回填）

- TBD

## Lessons

- (2026-04-17) 最初误以为"workbench 和 chat 共用 build_document_scan_bundle，一次改两处受益"；漏看了 `review_service._ensure_analysis_skills:1197` 这个更上游的 `execution_profile == 'medical_strict'` 校验。以后做跨路径复用分析时要顺着实际调用栈从入口往下追，不能只看函数共用。
