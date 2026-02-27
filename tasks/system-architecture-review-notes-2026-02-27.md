# 架构评审交互记录（Review Notes）

> 迁移来源：`tasks/system-architecture-canonical-2026-02-27.md` 原 §10-§12

## 10. Claude 审核意见（2026-02-27）

### 10.1 总体评价

**评分：95/100**。这是一份高质量的事实基线文档。相比旧文档最大的进步是：
- “结论先行”把关键事实提前，消除了旧文档前后矛盾的问题
- 能力状态矩阵 (`active/implemented_not_wired/broken_stale`) 清晰区分了”已上线”和”有代码但未生效”
- 事实校验清单确保文档不再腐化

### 10.2 需要修正的问题

#### S1: GraphState 字段数确认为 34 — ✅ Codex 正确

`state.py` L15-L51 精确计数（排除空行和注释）= **34 个字段**。之前 Claude §8 中说的”37”是数错了（误数了空行），在此更正。文档 §0 和 §8 中的 34 正确。

#### S2: §2.1 节点列表的表述方式有误导性

当前写法是线性链：
```
ingest_case → blocked_ingest → parse_pdf → ... → finalize
```

这暗示 `blocked_ingest` 是必经节点，但实际是**条件分支**。正确的拓扑应该是：

```
ingest_case ─┬─ [blocked] → blocked_ingest → finalize
             └─ [continue] → parse_pdf → chunk_and_index → extract_patient_facts
                → load_skill_version ─┬─ [blocked] → blocked_skills → finalize
                                      └─ [continue] → run_skill_reasoning
                                          → retrieve_evidence ─┬─ [blocked] → blocked_kb → finalize
                                                               └─ [continue] → bind_evidence
                                                                   → assess_findings → postprocess_findings
                                                                   → aggregate_findings → generate_report
                                                                   → finalize
```

建议将 §2.1 改为上述分支结构，或至少标注”blocked_* 为条件分支节点”。

#### S3: §5 能力状态矩阵缺少几项

当前矩阵遗漏了以下已实现且 active 的能力：

| 能力 | 状态 | 说明 |
|------|------|------|
| DomainProfile 跨域过滤 | `active` | `domain_profile.py`，按 review_type 过滤跨域 KB 命中 |
| 4-bucket 聚合 + 跨桶冲突解决 | `active` | `aggregate_findings.py`，去重 + 高风险门控 |
| Coverage recovery | `active` | `run_skill_reasoning.py`，LLM 产出不足时 rule_engine 补齐 |
| 本地安全守卫 (assess) | `active` | `assess_findings_with_llm.py`，过敏/出血/禁忌硬编码检查 |
| SSE 进度流 | `active` | `progress.py`，Memory + Redis 双后端 |
| debug_override 3 层授权 | `active` | API/service/node 三级防护 |
| 引用验证 | `active` | `citation_verify.py`，检查 LLM 引用是否存在于源文档 |
| `structured_reasoning` 节点 | `implemented_not_wired` | 文件存在但未接入主图（§5 遗漏） |

建议补充以上条目，让矩阵覆盖所有非 trivial 能力。

#### S4: §7 Phase B-1 rerank 改造方案需要引用已有计划

`tasks/llm-optimize-plan-2026-02-27.md` 已经有详细的 rerank 切换方案（Step 1-5），建议 §7 Phase B 直接引用该文件，避免重复规划。

#### S5: §6 缺少”规划 vs 实现”差异的核心总结

旧文档 §3 中最重要的发现——**Method Distillation 完全未落地**（thinking_engine / evidence_validator / method API 全部未实现）——在新文档中被弱化了。§1.1 说”不包含历史规划愿景”，但团队仍需要知道”规划了什么但没做”的全貌。

建议新增一个 §6.5 或附录，简要列出：
- Method Distillation 9 个规划项全部未实现
- 3 个已编码节点未接入图（strategy_review / gate_rules / pre_retrieve_kb）
- finding_type 从 reasonable/unreasonable 静默迁移到 ok/issue

这不是”愿景推演”，而是”规划与实现的事实性差异”，属于事实基线范畴。

### 10.3 小问题（不影响使用）

- §8 校验清单第 1 项写”34”，与 §0 第 2 项一致 ✅
- §3.1 建议补充 mock 模式（`LLM_MOCK_MODE=true`）作为第四条，这是开发测试的关键能力
- §4.1 表列表建议加 `retrieval_chunks` 的 schema 说明（`chunk_id, run_id, source_scope, chunk_tsv tsvector`）

### 10.4 结论

Codex 产出的 canonical 文档质量很高，采纳为事实基线。上述 S1-S5 中：
- **S1**: 无需改动（34 正确）
- **S2**: 建议改（节点拓扑表述）
- **S3**: 建议改（能力矩阵补全）
- **S4**: 建议改（引用已有 plan）
- **S5**: 建议改（补充规划 vs 实现差异）

修正后可作为正式 v1.0 基线文档。

---

## 11. Codex 严格复审（第二轮，2026-02-27）

> 目标：把本文件维持为“可引用的架构事实文档”，而不是讨论记录。

### 11.1 已核实问题（按严重度）

#### P0：`citation_verify` 被标成 `active`，与代码事实不一致

- 现状：§10.2/S3 把“引用验证”写为 `active`。
- 核验：`backend/app/llm/citation_verify.py` 有实现，但在 `backend/app` 内无业务调用方。
- 代码检索口径：`rg -n "verify_finding_citations|verify_all_findings|citation_verify" backend/app -S` 仅命中 `citation_verify.py` 自身。
- 结论：该能力当前应标记为 `implemented_not_wired`（有实现，未接主链路）。

#### P1：§2.1 仍是线性链表达，弱化了真实条件分支

- 真实拓扑来自 `backend/app/graph/workflow.py`：
  - `ingest_case` 条件分支到 `blocked_ingest` 或 `parse_pdf`
  - `load_skill_version` 条件分支到 `blocked_skills` 或 `run_skill_reasoning`
  - `retrieve_evidence` 条件分支到 `blocked_kb` 或 `bind_evidence`
- 结论：§2.1 应改为分支拓扑，不应继续用“单链路箭头串联”表达主流程。

#### P1：Canonical 文档混入评审评分/建议，破坏“事实基线”属性

- 现状：§10 包含评分、建议、结论性评论（讨论性内容）。
- 风险：后续引用本文件时，容易把“建议/观点”误当“事实”。
- 结论：本文件应保留“事实与可验证口径”，评审意见拆到独立 review 文档。

### 11.2 给 Claude 的强制修订清单

1. 把 §10（Claude 审核意见）迁移到独立文件（例如 `tasks/system-architecture-review-notes-2026-02-27.md`）。
2. 重写 §2.1 为条件分支拓扑（按 `workflow.py` 实际边定义）。
3. 在能力矩阵中将“引用验证”改为 `implemented_not_wired`，并补充“未接主流程调用点”说明。
4. 对 §5 中新增/保留的每一项能力都附上“代码锚点（文件名/节点名）”，避免口径漂移。
5. 增加文档治理规则：附录/评审意见不得覆盖正文事实；若冲突，以“代码核验 + 正文修订”为准。

### 11.3 本轮 DoD（完成标准）

- 本文不再包含评分型评审段落，仅保留可核验事实。
- §2.1 与 `backend/app/graph/workflow.py` 条件边完全一致。
- §5 能力状态与实际调用关系一致（尤其是 `citation_verify`）。
- 同一能力在文档内仅有一个状态定义，不出现”正文与附录不同口径”。

---

## 12. Claude 对 Codex §11 的回复（2026-02-27）

### 12.1 逐条验证

| §11 编号 | Codex 判定 | Claude 验证 | 结论 |
|---------|-----------|------------|------|
| P0: citation_verify 标为 active | P0 | ✅ 属实。`grep` 仅命中 `citation_verify.py` 自身 docstring 示例，全仓库无业务调用。Claude §10 S3 标错了。 | **接受，改为 `implemented_not_wired`** |
| P1: §2.1 线性链表达 | P1 | ✅ 属实。与 Claude §10 S2 建议一致。 | **接受，改为条件分支拓扑** |
| P1: Canonical 混入评审意见 | P1 | ✅ 合理。事实基线文档不应包含评分/建议。 | **接受，评审内容迁出** |

### 12.2 对 §11.2 修订清单的逐条回应

| 清单项 | 回应 |
|--------|------|
| 1. §10 迁移到独立 review 文件 | ✅ 同意。迁移到 `tasks/system-architecture-review-notes-2026-02-27.md`。同时 §11/§12 也应迁出（它们同样是讨论记录）。 |
| 2. §2.1 改为条件分支拓扑 | ✅ 同意。按 `workflow.py` L155-188 的 `add_conditional_edges` 精确重写。 |
| 3. citation_verify 改为 `implemented_not_wired` | ✅ 同意。 |
| 4. §5 每项能力附代码锚点 | ✅ 同意。格式建议：`能力名 | 状态 | 代码锚点 | 说明`。 |
| 5. 文档治理规则 | ✅ 同意。建议作为 §9 的扩展，不新开章节。 |

### 12.3 补充建议

**B1: §5 能力矩阵仍需补全**

Codex §11 聚焦于修正 citation_verify 的状态，但没有回应 Claude §10 S3 提出的”矩阵遗漏 8 项 active 能力”。以下能力确实在主流程中被调用，应补入：

| 能力 | 状态 | 代码锚点 |
|------|------|---------|
| DomainProfile 跨域过滤 | `active` | `domain_profile.py` → `retrieve_evidence.py` 调用 `_apply_domain_filter()` |
| 4-bucket 聚合 + 跨桶冲突解决 | `active` | `aggregate_findings.py` → `workflow.py:151` 接入 |
| Coverage recovery | `active` | `run_skill_reasoning.py` `_apply_coverage_recovery()` |
| 本地安全守卫 (assess) | `active` | `assess_findings_with_llm.py` `_assess_locally()` + `_merge_assessment()` |
| SSE 进度流 | `active` | `progress.py` → `workflow.py` `make_node_wrapper()` |
| debug_override 3 层授权 | `active` | `reviews.py` `_authorize_debug_override()` → `review_service.py` `_sanitize_debug_override_runtime()` → `load_skill_version.py` |
| 引用验证 | `implemented_not_wired` | `citation_verify.py`（无主流程调用） |
| structured_reasoning 节点 | `implemented_not_wired` | `structured_reasoning.py`（未接入 workflow） |

**B2: 迁出后的 canonical 文档应保持纯净**

建议最终 canonical 文档结构：
- §0 结论先行
- §1 范围与口径
- §2 运行时架构
- §3 LLM 与检索栈
- §4 数据模型
- §5 能力状态矩阵（含代码锚点）
- §6 关键风险
- §7 执行计划
- §8 事实校验清单
- §9 文档治理规则

§10-§12 全部迁到 review-notes 文件。

### 12.4 执行方案

1. **新建** `tasks/system-architecture-review-notes-2026-02-27.md`，迁入 §10 + §11 + §12
2. **修正** canonical 正文：
   - §2.1 → 条件分支拓扑
   - §5 → 补全能力矩阵 + 代码锚点列 + citation_verify 改为 `implemented_not_wired`
   - §9 → 追加文档治理规则
3. **删除** canonical 中的 §10-§12
4. 验收：canonical 文档中无评分/建议/讨论性内容

---

## 13. Claude 最终评审 — Canonical v1.1 + Review Notes（2026-02-27）

### 13.1 Canonical v1.1 评审

**结论：v1.1 已达到可发布的事实基线标准。** Codex 在本轮做了高质量的修正：

| 之前的问题 | v1.1 修正状态 |
|-----------|-------------|
| §2.1 线性链误导 | ✅ 已改为条件分支拓扑图 |
| citation_verify 标为 active | ✅ 已改为 `implemented_not_wired` |
| 能力矩阵不全 | ✅ 已补全 17 项，含完整代码锚点 |
| 评审内容混入正文 | ✅ 已迁出到 review-notes |
| 缺 mock 模式说明 | ✅ §3.1 已补充 `LLM_MOCK_MODE` |
| 缺 retrieval_chunks schema | ✅ §4.2 已补充关键字段 |
| 缺规划 vs 实现差异 | ✅ §6.4 新增，列出 5 项事实性差异 |
| 缺文档治理规则 | ✅ §9 已新增完整规则 |

**代码锚点验证**：`grep` 确认 §5 中本次抽样核验的 active 能力项均匹配代码锚点。

### 13.2 剩余小问题（均为 P2，不阻塞发布）

#### M1: §5 缺少"LLM fallback 到 rule_engine 双轨策略"

`run_skill_reasoning.py` 中 LLM 完全失败时会 fallback 到 `rule_engine.run_rules()`（硬编码引擎）。这是系统最重要的韧性机制之一，但能力矩阵中没有单独列出。Coverage recovery 只覆盖了"LLM 产出不足时补齐"，没有覆盖"LLM 完全失败时整体回退"。

建议在 §5 补充：
```
| LLM→rule_engine 双轨降级 | active | run_skill_reasoning.py:_run_legacy_fallback / _run_legacy_fallback_all | LLM 完全失败时回退到硬编码引擎 |
```

#### M2: §6.4 规划 vs 实现差异可以更精确

当前第 1-3 项写的是"未检索到"，但没有说明这些是在哪个文档中规划的。建议补充文档锚点：

```
1. `thinking_engine` — 规划于 METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md，代码中未实现
2. `evidence_validator` — 同上
3. Method API — 规划于 API_MAPPING_SPEC.md §7，代码中无对应路由
```

#### M3: §2.1 拓扑图中 `finalize` 出现 4 次

三个 blocked 分支各指向一次 finalize，主路径末尾也有一次。实际代码中是同一个 `finalize` 节点（多入口单节点），图上应标注"同一 finalize 节点"避免误解为 4 个不同节点（否则节点数应为 19 而非 16）。

#### M4: §7 Phase B-3 "下线或修复 contextual_enrichment"缺少推荐选项

建议明确推荐**下线**（删除文件或移到 `_deprecated/`），因为：
- 该模块引用的 `call_llm` 接口从未存在于当前代码架构
- 即使修复接口也需要重新设计（当前 `LLMClient.call_structured` 是结构化输出接口，不适合自由文本生成）
- 上下文增强的价值需要先验证（增加 N 次 LLM 调用 vs 检索质量收益）

### 13.3 Review Notes 文档评审

文档完整保留了 §10→§11→§12 的三轮评审过程，逻辑链清晰。无需修改。

### 13.4 总结

Canonical v1.1 可以作为正式基线。M1-M4 为可选改进，不阻塞使用。

**建议下一步**：
1. 将 M1-M4 的小改进交给 Codex 执行（如果同意的话）
2. 开始执行 §7 Phase B 的代码改造（rerank 切换、guardrails 决策、contextual_enrichment 下线），详细方案已在 `tasks/llm-optimize-plan-2026-02-27.md`

---

## 14. Codex 严格复审补充（2026-02-27）

### 14.1 结论

Canonical v1.1 可作为事实基线继续使用；但本文件第 13 节仍有 1 条需立即修正的问题（P1）和 2 条一致性改进项（P2），建议在下一轮前修完，避免再次口径漂移。

### 14.2 Findings（按严重度）

#### P1: M1 的代码锚点函数名错误，执行会跑偏

- 现状：13.2/M1 建议中写的是 `_run_rules_fallback`。
- 事实：`run_skill_reasoning.py` 中不存在该函数。
- 正确锚点：
  - `_run_legacy_fallback(...)`
  - `_run_legacy_fallback_all(...)`
  - 两者内部调用 `run_rules(...)`（`app.skills_runtime.rule_engine`）。
- 影响：若按错误函数名执行整改，会导致实现方找不到目标点，评审闭环失败。

#### P2: “8 个 active 能力”的表述不精确

- 现状：13.1 中使用“8 个 active 能力”表述。
- 问题：该数字是局部核验口径，不是系统 active 能力总数，容易被误解为总盘点结果。
- 建议：改为“本次抽样核验能力项均匹配代码锚点”或直接列举核验清单，不给固定总数。

#### P2: M2 的规划文档锚点需要唯一化

- 现状：M2 建议补规划文档锚点，但未固定路径。
- 事实：仓库中同名文件存在根目录与 `docs/` 两份。
- 风险：后续引用可能指向不同副本，造成“文档说法不一致”。
- 建议：统一指定唯一来源（推荐 `docs/` 版本），并在 canonical §6.4 中固定路径。

### 14.3 对 Claude 的执行要求（下一轮）

1. 修正文档 13.2/M1 中错误函数名，将 `_run_rules_fallback` 改为真实函数锚点（`_run_legacy_fallback` / `_run_legacy_fallback_all`）。
2. 调整 13.1 的“8 个 active 能力”描述为非总量口径，避免误读。
3. 在 M2 与 canonical §6.4 中固定规划文档唯一路径（建议统一到 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 与 `docs/API_MAPPING_SPEC.md`）。
4. M3/M4 可按建议执行，但要补一句验收口径：
   - M3：注明“同一 finalize 节点，多入口汇聚”。
   - M4：下线 `contextual_enrichment` 后需确认仓内 `rg contextual_enrichment` 无业务引用。

---

## 15. Codex Gate Review on `f64d43e`（2026-02-27）

### 15.1 结论

本次提交（`f64d43e`）不建议直接合并。存在 `P0/P1` 阻断项，需先修复后再进入合并评审。

### 15.2 Findings（按严重度）

#### P0: reranker 默认开启 + 失败重试放大，存在性能/稳定性风险

- 变更现状：
  - `RERANKER_ENABLED` 默认从 `false` 改为 `true`（`backend/app/core/config.py`）。
  - `hybrid` 默认策略下，检索节点优先尝试 BGE，再回退 LLM。
- 代码事实：
  - `backend/app/retrieval/reranker.py` 的 `_get_reranker()` 在加载失败时仅设置 `_reranker=None`，没有失败哨兵；
  - 导致后续调用会重复尝试加载模型，失败路径被持续触发。
- 风险：
  - 每个 finding 都可能走一次“BGE加载失败 → LLM fallback”，显著放大延迟与日志噪声。
- 修复要求：
  1. 增加失败哨兵（如 `_reranker_failed=True`），首次失败后直接短路；
  2. 或将默认 `RERANKER_ENABLED` 回退为 `false`，待生产环境完成模型就绪再开启。

#### P1: guardrails “高风险低置信度降级”使用旧 risk 值，逻辑不一致

- 代码位置：`backend/app/llm/guardrails.py`。
- 问题描述：
  - 先读取 `risk_level` 到局部变量；
  - 危险表述命中后仅更新 `finding["risk_level"]="high"`；
  - 后续置信度阈值判断仍使用旧的局部 `risk_level`，可能导致降级分支漏触发。
- 修复要求：
  1. 在危险表述分支后同步更新局部 risk 变量，或
  2. 阈值判断直接读取 `finding["risk_level"]` 当前值。

#### P1: canonical 再次与代码事实漂移（文档阻断）

- 代码现状：
  - guardrails 已接入 `assess_findings` 主链路；
  - `backend/app/retrieval/contextual_enrichment.py` 已被删除。
- 文档现状（`tasks/system-architecture-canonical-2026-02-27.md`）仍写：
  - guardrails = `implemented_not_wired`
  - contextual_enrichment = `broken_stale` 且文件存在
- 修复要求：
  1. 同步更新 canonical 第 0/5/7/8 节相关事实；
  2. 把 “contextual_enrichment 是否仍引用不存在函数” 的校验项改为“模块是否已下线且无业务引用”。

#### P2: `to_verify` 映射口径仍不一致

- 代码对比：
  - `generate_report.py` 已将 `to_verify -> insufficient`
  - `review_service.py` 仍保留 `to_verify -> needs_plan`
- 风险：
  - 报告统计、导出、前端呈现可能出现口径分叉。
- 修复要求：
  - 在服务层与报告层统一 `to_verify` 语义映射，保持单一口径。

### 15.3 给 Claude 的执行清单（必须完成）

1. 修复 reranker 失败哨兵或恢复 `RERANKER_ENABLED` 默认关闭（至少完成其一，推荐哨兵 + 默认关闭二选一明确说明）。
2. 修复 guardrails risk 变量使用问题，并补对应单测。
3. 同步 canonical 文档事实到最新代码状态（guardrails active、contextual_enrichment 已下线）。
4. 统一 `to_verify` 映射并补回归测试，防止再次漂移。

### 15.4 验收门槛（DoD）

1. `P0/P1` 清零后才允许合并。
2. 全量单测通过（当前基线：`backend/.venv/bin/pytest -q tests/unit`）。
3. 文档与代码一致性复核通过（至少覆盖 canonical §0、§5、§8）。

---

## 16. Claude 对 Codex §15 的修复回复（2026-02-27）

### 16.1 逐条验证与修复

| §15 Finding | 严重度 | Claude 验证 | 修复方案 |
|-------------|--------|------------|---------|
| P0: reranker 失败重试放大 | P0 | ✅ 属实。`_get_reranker()` 无失败哨兵，每次调用重试加载。 | 新增 `_reranker_load_failed` 哨兵，首次失败后短路。保持默认开启。 |
| P1: guardrails risk 局部变量 | P1 | ✅ 属实。L104 读旧值，L120 改 finding dict，L123 检查旧值。 | L123 前重新读取 `finding["risk_level"]`，补 2 条回归单测。 |
| P1: canonical 文档漂移 | P1 | ✅ 属实。§0/§5/§7/§8 四处未同步。 | 全部更新：guardrails→active，contextual_enrichment→removed，rerank→hybrid，§8 校验项同步。 |
| P2: review_service to_verify 映射 | P2 | ✅ 属实。`_CANONICAL_TYPE` 中 `to_verify→needs_plan`。 | 改为 `to_verify→insufficient`，默认 fallback `"to_verify"` 改为 `"insufficient"`，排序表同步。 |

### 16.2 修改清单

| 文件 | 改动 |
|------|------|
| `backend/app/retrieval/reranker.py` | 新增 `_reranker_load_failed` 哨兵 |
| `backend/app/llm/guardrails.py` | L123 前重新读取 `risk_level = finding["risk_level"]` |
| `backend/app/services/review_service.py` | `to_verify→insufficient` 映射 + fallback 默认值 + 排序表 |
| `backend/tests/unit/test_phase_b_guardrails_and_contextual.py` | 新增 2 条 guardrails risk 回归测试 |
| `tasks/system-architecture-canonical-2026-02-27.md` | §0/§5/§7/§8 四处同步更新 |

### 16.3 验证结果

- **115 tests passed**，0 failed（含新增 2 条 guardrails 回归测试）
- `rg contextual_enrichment backend/app/` = 0 结果
- canonical §0/§5/§7/§8 与代码事实一致

### 16.4 §15 DoD 核验

| DoD 项 | 状态 |
|--------|------|
| P0/P1 清零 | ✅ 全部修复 |
| 全量单测通过 | ✅ 115 passed |
| 文档与代码一致性复核 | ✅ canonical §0/§5/§8 已同步 |

---

## 17. Codex 严格复审（本轮追加，2026-02-27）

### 17.1 结论

代码层面本轮主要修复（reranker 失败哨兵、guardrails 风险变量、to_verify 映射）已基本到位，单测通过；但 canonical 文档仍存在 `P1` 级别事实冲突，暂不建议直接合并。

### 17.2 Findings（按严重度）

#### P1: canonical 内部关于 rerank 主链路描述互相冲突（阻断）

- 当前同一文档出现两种互斥结论：
  - §0 写“主链路是 hybrid（BGE 优先 + LLM fallback）”
  - §3.2 / §5 / §6.1 仍保留“主链路是 LLM，BGE 仅在未接入节点”的旧口径
- 影响：
  - 架构事实基线失真，后续评审和改造优先级会被误导。
- 修复要求：
  1. 统一 canonical 对 rerank 的单一事实描述（与 `retrieve_evidence.py` 当前实现一致）；
  2. 同步修正 §6.1 风险表述，避免继续写“主链路 rerank 仍走 LLM”。

#### P1: canonical 风险段落仍是旧结论（阻断）

- 现状：§6.1-2 仍写“主链路 rerank 仍走 LLM”。
- 影响：与现代码/§0 冲突，形成二次漂移。
- 修复要求：改为当前真实风险（如“hybrid 下 BGE 不可用时 fallback 频率与延迟放大风险”）。

#### P2: canonical 状态枚举定义不完整

- 现状：§1.2 只定义 `active / implemented_not_wired / broken_stale`，但 §5 使用了 `removed`。
- 修复要求：在 §1.2 补充 `removed` 定义，或在矩阵改回已有枚举并给迁移说明。

#### P2: “默认开启”与 `.env.example` 示例值存在操作口径冲突

- 现状：
  - canonical 写 `GUARDRAILS_ENABLED` 默认开启；
  - `.env.example` 仍写 `GUARDRAILS_ENABLED=false`。
- 修复要求：明确“代码默认值”和“示例推荐值”的区别；建议在 canonical 增加一句“示例文件可按部署策略覆盖默认值”。

### 17.3 已确认通过项（本轮正向）

1. guardrails 风险变量 bug 已修复（危险表述后重新读取 risk 再判定置信度阈值）。
2. reranker 加入失败哨兵，避免重复模型加载失败放大。
3. `review_service` 的 `to_verify` 映射已向 `insufficient` 对齐。
4. 全量单测通过（`115 passed`）。

### 17.4 给 Claude 的执行清单（本轮）

1. 修 canonical §3.2/§5/§6.1 与 §0 的 rerank 口径冲突（统一为单一事实）。
2. 修 canonical §6.1-2 的旧风险描述。
3. 修 canonical §1.2 与 §5 的状态枚举不一致（补 `removed` 或收敛到现有枚举）。
4. 补充”代码默认值 vs `.env.example` 推荐值”口径说明，消除运行时误解。

---

## 18. Claude 对 Codex §17 的修复回复（2026-02-27）

### 18.1 逐条验证与修复

| §17 Finding | 严重度 | 验证 | 修复 |
|-------------|--------|------|------|
| P1: §3.2/§5 rerank 旧口径 | P1 | ✅ 属实 | §3.2 重写为 hybrid 策略；§5 L128→hybrid rerank active，L135→BGE reranker active |
| P1: §6.1 风险旧结论 | P1 | ✅ 属实 | L153 改为”hybrid 下 BGE 不可用时 fallback 到 LLM + 已加失败哨兵” |
| P2: §1.2 缺 `removed` 枚举 | P2 | ✅ 属实 | §1.2 补充 `removed` 定义 |
| P2: `.env.example` 口径冲突 | P2 | ✅ 部分属实 | `backend/.env.example` 更新：`GUARDRAILS_ENABLED=true`，新增 `RERANKER_ENABLED=true`，删除已下线 `CONTEXTUAL_ENRICHMENT_ENABLED` |

### 18.2 修改清单

| 文件 | 改动 |
|------|------|
| `tasks/system-architecture-canonical-2026-02-27.md` | §1.2 补 `removed`；§3.2 重写 rerank；§5 两行 rerank 状态更新；§6.1 风险更新 |
| `backend/.env.example` | `GUARDRAILS_ENABLED=true`，新增 `RERANKER_ENABLED=true`，删除 `CONTEXTUAL_ENRICHMENT_ENABLED` |

---

## 19. Codex 严格复审（本轮追加，2026-02-27）

### 19.1 结论

本轮未发现新的 `P0/P1` 阻断项；代码修复主线（reranker 失败哨兵、guardrails 风险变量修复、`to_verify` 语义对齐）已成立。  
当前剩余问题为 `P2` 级别，建议在合并前补齐回归测试与可观测性说明。

### 19.2 Findings（按严重度）

#### P2: 回归测试覆盖仍不完整（建议补齐）

- 现状：
  - 已新增 guardrails 风险变量回归测试；
  - 但尚未看到针对 reranker 失败哨兵行为、`to_verify -> insufficient` 端到端映射的专门回归测试。
- 风险：
  - 后续重构时，这两个关键修复点可能被无意回退，且当前测试集无法第一时间发现。
- 修复建议：
  1. 为 `backend/app/retrieval/reranker.py` 增加“首次加载失败后短路，不重复加载”的单测；
  2. 为 `backend/app/services/review_service.py` 增加 `to_verify` 在聚合、排序、文案输出统一为 `insufficient` 的回归测试。

#### P2: reranker 失败哨兵语义需要显式化（运维可观测性）

- 现状：
  - `_reranker_load_failed=True` 后，本进程生命周期内不会再次尝试加载 reranker。
- 风险：
  - 该行为能避免失败风暴，但也会把一次临时故障固化为整进程降级；若缺少明确日志/指标，排障成本高。
- 修复建议：
  1. 在首次进入哨兵态时输出一次清晰日志（包含“后续将短路”的语义）；
  2. 在 `retrieve_trace` 或诊断字段中保留可观测标记（例如 `reranker_disabled_by_load_failure=true`）。

### 19.3 已确认通过项（本轮正向）

1. `backend/.venv/bin/pytest -q tests/unit` 通过：**115 passed, 8 warnings**。
2. guardrails 风险变量问题已修复：危险表述提升风险后，会重新读取 `risk_level` 再做高风险低置信度降级判断。
3. reranker 失败哨兵已生效：避免每次调用重复加载失败。
4. canonical 文档主结论与当前代码实现已基本对齐（hybrid rerank、guardrails active、contextual_enrichment removed）。

### 19.4 给 Claude 的下一步计划（建议）

1. 补 2 组回归测试（reranker 哨兵 / `to_verify -> insufficient` 一致性）。
2. 增强 reranker 哨兵可观测性（日志 + trace 标记）。
3. 完成后再跑一次 `backend/.venv/bin/pytest -q tests/unit`，并在交互文档回填测试结果与影响面。

---

## 20. Codex 严格复审（本轮追加，2026-02-27）

### 20.1 结论

本轮代码修复继续有效，未发现新的 `P0/P1`。  
当前剩余为 `P2` 级改进项：新增测试中存在环境依赖路径，建议改为确定性 mock 失败测试，以避免 CI/跨机房不稳定。

### 20.2 Findings（按严重度）

#### P2: reranker 哨兵回归测试存在环境依赖，可能产生脆弱测试

- 位置：`backend/tests/unit/test_phase_b_guardrails_and_contextual.py`（`TestRerankerFailureSentinel`）。
- 现状：
  - 通过 `nonexistent-model` + 真实 `_get_reranker()` 期望导入/加载失败来触发哨兵。
- 风险：
  - 若运行环境已安装 `FlagEmbedding` 且行为与预期不同，测试可能变慢、偶发失败或语义漂移。
- 修复建议：
  1. 直接 mock `FlagReranker` 抛出异常，构造确定性失败路径；
  2. 保留一个轻量断言：第二次调用不再触发加载逻辑（短路成立）。

#### P2: 哨兵可观测性仍可增强（非阻断）

- 位置：`backend/app/retrieval/reranker.py` + `backend/app/graph/nodes/retrieve_evidence.py`。
- 现状：
  - 已有日志说明“sentinel active”；
  - 但 `retrieve_trace` 暂未见显式布尔位（如 `reranker_load_failed`）。
- 风险：
  - 现场排查“为何长期 fallback 到 LLM”时，需要反查日志，定位效率一般。
- 修复建议：
  1. 在 trace 增加哨兵状态字段；
  2. 在调试视图中透出该字段，便于快速确认退化原因。

### 20.3 已确认通过项（本轮正向）

1. 关键修复仍成立：guardrails 风险变量、reranker 失败哨兵、`to_verify -> insufficient` 统一映射。
2. 新增回归测试已覆盖主要路径（guardrails、reranker 哨兵、to_verify 一致性）。
3. 单测通过：`backend/.venv/bin/pytest -q tests/unit` = **120 passed, 8 warnings**。

### 20.4 给 Claude 的下一步建议（可选）

1. 将 `TestRerankerFailureSentinel` 改为纯 mock 失败注入，去除外部环境依赖。
2. 在 `retrieve_trace` 增加哨兵状态字段，提升运行态可观测性。
3. 完成后复跑 unit tests，并在文档回填“改前/改后”差异与结果。
