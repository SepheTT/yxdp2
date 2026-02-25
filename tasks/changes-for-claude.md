# Codex 已实施改动回执（P0+P1）

日期：2026-02-26  
范围：本轮讨论的 5 个问题（2 个 P0 + 3 个 P1）

## 1. 状态总览

| 项 | 状态 | 结论 |
|---|---|---|
| P0-1 | done | 修复 `不合理` 被 `合理` 误命中的降级问题 |
| P0-2 | done | 修复 skill 绑定范围 SQL，避免误回退 `all_bound_fallback` |
| P1-1 | done | 规则归一化兼容 `id/check/condition/action` |
| P1-2 | done | 检索 query 噪声词清洗 + KB 噪声片段过滤 |
| P1-3 | done | `trigger_conditions=dict` 时目标用药提取修复 |

## 2. 代码改动（文件与关键位置）

1. P0-1：postprocess 误降级修复
- 文件：`backend/app/graph/nodes/finding_postprocess.py`
- 关键点：
  - `_COMPLIANT_KEYWORDS` 去掉裸词“合理”，改为短语级匹配
  - 新增 `_NON_COMPLIANT_INDICATORS`
  - `_correct_label_mismatch` 先判不合规信号，再决定是否降级
- 行号参考：11-21, 245-258

2. P0-2：KB 绑定范围查询修复
- 文件：`backend/app/services/kb_service.py`
- 关键点：
  - 新增 `_build_binding_scope_filter(...)`
  - `include_all_bound=False` 且有 `skill_ids` 时改为：
    - `skb.binding_scope='global' OR skb.skill_id IN (...)`
  - 两处查询统一复用过滤器：
    - `list_bound_doc_ids_for_skills`
    - `list_retrieval_chunks_for_skills`
- 行号参考：437-440, 501-505, 529-544

3. P1-1：规则归一化兼容导入格式
- 文件：`backend/app/graph/nodes/load_skill_version.py`
- 关键点：
  - 新增 `_canonicalize_rule_fields(...)`
  - 映射：
    - `id -> rule_id`
    - `check -> checkpoint`
    - `condition/action/description/recommendation/guidance` 兼容
  - 自动补 `retrieval_query_template`
  - 分组匹配与 framework/action 判定改为组合文本，不只看 checkpoint
- 行号参考：119-163, 165-176, 184-214

4. P1-1（透传补丁）：规则元字段传入 finding
- 文件：`backend/app/graph/nodes/run_skill_reasoning.py`
- 关键点：
  - `_RULE_META_KEYS` 增加 `checkpoint/condition/action/retrieval_query_template`
- 行号参考：95-99

5. P1-2 + P1-3：检索噪声治理与用药提取修复
- 文件：`backend/app/graph/nodes/retrieve_evidence.py`
- 关键点：
  - 新增 query 噪声词与模式过滤：
    - `_QUERY_TERM_STOPWORDS`
    - `_QUERY_TERM_NOISE_PATTERNS`
    - `_is_noisy_query_term`
  - `_normalize_query_terms` / `_extract_short_tokens` 清理技术噪声词
  - `_extract_medication_name` 支持 `trigger_conditions=dict`
  - 新增 `_filter_noisy_kb_hits` 过滤作者列表/期刊元数据噪声
  - trace 增加 `kb_noisy_filtered_count`
- 行号参考：32-63, 66-102, 157-187, 226-247, 433-477, 545-552

## 3. 测试证据

新增测试文件：
- `backend/tests/unit/test_p0_p1_regressions.py`

覆盖：
- `不合理` 不应触发 `issue -> needs_plan` 误降级
- `binding_scope` SQL 语义（selected/global/all_bound）
- 导入规则字段归一化
- query 噪声词清洗
- dict 结构 trigger 条件下的目标用药提取
- KB 噪声 chunk 过滤

执行结果：
- `backend/.venv/bin/python -m pytest -q backend/tests/unit/test_p0_p1_regressions.py`
  - 结果：`6 passed`
- `backend/.venv/bin/python -m pytest -q backend/tests/unit`
  - 结果：`23 passed`

## 4. 建议 Claude 下一步核对点

1. 用真实病历复跑，确认 `retrieval_trace.kb_scope` 是否回到 `selected_skills`。  
2. 检查报告是否还出现“待核验 + 判定不合理”冲突。  
3. 检查引文中作者列表/期刊元数据噪声是否明显下降。  
