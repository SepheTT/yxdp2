# ECL Phase A6（证据收敛策略改进）实现计划 — v2（2026-06-16，纳入 Codex P1-1..P1-6 + P2）

> **For agentic workers:** 实现前须用户冻结 §2（本版默认冻结 D1-A-refined + D3-A，D1-B/D3-B 移出本期）。TDD、确定性优先、ECL flag/per-skill 限定。
>
> **v2 修订（逐条核对真实代码，纳入评审）：**
> - **P1-1**：D1-A 过宽 → 拆分「从未有引用」(downgrade insufficient) vs「有 source-backed 但被判坏/伪造」(必须 block，保留 invalid-citation 语义)。`_g1_verdict` 加 `had_source_backed_attempt` 维度。**降级仅闸门、且仅当从未有 source-backed 尝试**；复读员路径（只处理 gate 幸存=已有 source-backed）剥光→**仍 block**，A4 不变量保持。
> - **P1-2**：剥坏留好须保留 **per-finding** 审计：新增 `finding.evidence_convergence.stripped_evidence=[{reason, evidence_index, ref_id_hash}]`（counts/codes/hash，无 quote/原文）。
> - **P1-3**：A5 脚本硬编码多（run_purpose/work-dir/前缀），**先做参数化任务**（§3.5），不是"直接复用"。
> - **P1-4**：A5 raw 已被 cleanup 删除清零（closeout §81），"同批 raw 旧/新闸门"不可执行 → 硬门改"**合成 fixture 旧/新对照**"，新 raw 仅软复测。
> - **P1-5**：隔离测试写错层（service 内无 flag guard）→ 改为 mock `_finalize_evidence_convergence`，在 `_ecl_active_config` / finalize callsite 层断言"不调用"。
> - **P1-6**：summary 仅 passed/blocked_present → 加 `modified_present` + `modified_count`（降级/剥证据=ECL 改过结果，不能显示 passed）。
> - **P2-1**：冻结 D1-A-refined + D3-A；D1-B/D3-B 移出本期（单独 plan，不在此半 spec）。**P2-2**：D3-A 只能宣称"降低风险"，不能宣称"修复 a5_0011"。**P2-3**：同步过期 docstring/测试（精确：闸门侧文档/测试要改；复读员 `never insufficient_info` 不变量**仍成立**，勿误改）。

**Goal:** 修 A5 closeout §4 三项 ECL 策略问题，限定证据收敛层 + per-skill bundle，ECL flag/per-skill 闸后生效，**不影响任何非 ECL skill**。

**严格范围（不做 Phase B）：** ❌ 0603 / ❌ 平台 KB / ❌ 语义检索 / ❌ 回炉重写 / ❌ agent 主推理框架。

> **交付状态（2026-06-16，更新于 Codex round-2 评审后）：**
> - **✅ 已实现 = 确定性层**：T0-T5（`_g1_verdict` / gate strip-keep+per-finding 审计 / verifier rubric / summary 三态+metrics / 隔离+doc），commit `51cd846b → 2825748e`，**119+ ECL+A5 测试绿（须 `LLM_MOCK_MODE=true`）**。round-2 评审修复：①平台保留字段 `evidence_convergence` 进 gate 前 `pop`（防 agent 伪造污染/`KeyError` 崩；`_gate_finding` 返回 trusted stripped、计数不再 re-read finding）；②新测试加 `sys.path.insert(backend)` 顶部（修 `discover` collection 失败）；③`modified_count`→`gate_modified_count`（与 verifier degraded 区分，名实一致）。
> - **⛔ DEFERRED（未实现，待用户授权真实 PHI 复测后再做）**：**§3.5 A5→A6 脚本参数化**（run-purpose/work-dir/前缀）+ **§5 新真实 raw 软复测**。脚本仍是 a5_* 常量；**真实 A6 复测前必须先做 §3.5，否则会串 `a5_real`/`storage/a5-runs`/`a5-eval` 账**。本期只交付确定性单元层，硬门走合成 F1-F5 fixture（已落地）。

---

## 1. 已核实真实代码事实（change points 之锚）

- 闸门 `_gate_finding`（`evidence_convergence_service.py:170-213`）：遇首个坏 source-backed 即 `return reason`（`:194/197/199/201/204/207`）→ 整条 block（`run_evidence_gate:248-252`）。G1 `:211-212`。
- `_NON_PASS_HARD_STATUSES`（`:57`）=`{reasonable,needs_review,unreasonable}`（含 reasonable）；包内 validator `NON_PASS_STATUSES`（`storage/skill-templates/ppi-single-agentic-v2/scripts/validate_result.py:19/133`）=`{needs_review,unreasonable}`（不含）。**闸门比 validator 严 = 阴性 reasonable 被拦根因。**
- SKILL.md:113 禁止把"未命中"标 reasonable（本应 insufficient_info）。全代码库**无阴性 attestation 概念**（search-kb 无命中只回 `{"leads":[]}`，`ppi_review_tools.py:592-635`）。
- 复读员 `_VERIFIER_SYSTEM`（`:277-282`）；`_build_verifier_messages`（`:301-314`）只发 conclusion+dimension+evidence、**不发 status**；`_apply_verdict`（`:355-370`）剥 related_only/unrelated；`run_evidence_verifier` 剥后重 G1（`:457-459`）→ blocked。**复读员只处理 gate 幸存（已有 source-backed）** → 剥光必是"有引用被判坏"，**应 block**（与 P1-1 一致、A4 不变量保持；docstring `never insufficient_info`(`test_ecl_verifier.py:5`) 仍真）。
- 激活谓词 `_ecl_active_config`（`general_task_service.py:182`）；finalize callsite `if evidence_convergence:`（`deep_agent_tool_runtime_service.py:2504`，调 `_finalize_evidence_convergence`）。**真实隔离 guard 在这两处，不在 service 内部。**
- summary `build_ecl_summary`（`:468-487`）：`status = "blocked_present" if blocked else "passed"`（`:481`）——二值。
- A5 脚本硬编码：`run_acceptance.py:39` `RUN_PURPOSE="a5_real"` + `RAW_DIR=storage/a5-runs/raw`；`eval_offline.py` `a5-eval-*`；`cleanup.py:25` `A5_RUN_PURPOSE`/`ISO_SKILL_LIKE='a5-ppi-v2-%'`/`LEGACY_EVAL_SOURCE_ID='a5-eval'`。
- A5 raw 已删：closeout §6 cleanup --execute 已跑、独立复核 `storage/a5-runs/` 不存在。**A6 无 A5 raw 可复用。**

---

## 2. 设计冻结（本版默认；用户确认即开跑）

- **D1 冻结 = D1-A-refined（状态策略，区分两类）**：
  - reasonable 且**从未有 source-backed 尝试**（0 条 _looks_source_backed 证据）→ **downgrade `insufficient_info`**（`gate_reason="G1_downgraded_unverified"`）。
  - 任意 status 且**有 source-backed 但全部被判坏/剥除**（surviving==0 且 had_source_backed_attempt）→ **block**（`gate_reason="invalid_citation"`，保留坏引用语义，**不软化成 insufficient**）。
  - needs_review/unreasonable 且从未有 source-backed → **block**（`G1_no_source_backed`）。
- **D3 冻结 = D3-A（复读员 prompt + 发 status，纯复读员层）**。
- **移出本期（不在此半 spec，要做另立 plan）**：D1-B（search-no-hit attestation provenance，让"无相互作用"可正面成立）；D3-B（finding 打 conclusion_kind）。
> 仍请用户确认这个冻结；若用户要 D1-B/D3-B，则本计划暂停、另出增量 plan。

---

## 3. 改动点（file:line + TDD）

> **Task 0（公共前置）**：`_g1_verdict(status, surviving_source_backed, had_source_backed_attempt) -> ("keep"|"block"|"downgrade", reason)`。闸门 G1 与复读员重 G1 复用，单一口径。
> - surviving>0 → ("keep", None)
> - surviving==0 且 had_source_backed_attempt → ("block", "invalid_citation")
> - surviving==0 且 not had → reasonable:("downgrade","G1_downgraded_unverified") / hard:("block","G1_no_source_backed")

### 3.1 改进 #1 —— reasonable 降级（仅"从未有引用"），坏引用仍 block（P1-1）
**Files:** `evidence_convergence_service.py`；测试 `backend/tests/unit/test_ecl_negative_downgrade.py`（新建）。
**Change points:** `_gate_finding` 末尾用 `_g1_verdict` 出 verdict + reason；`run_evidence_gate`（`:248-252`）按 verdict 落 status（block→blocked / downgrade→insufficient_info）+ 分别计数；`run_evidence_verifier` 重 G1（`:457-459`）改用 `_g1_verdict`（其 had_source_backed_attempt 恒 True → 恒 block，A4 不变量保持）。
- [ ] **T1.1 红测**：reasonable+0 源证据 → `insufficient_info`+`G1_downgraded_unverified`；needs_review+0 源证据 → `blocked`+`G1_no_source_backed`；**reasonable+1 个伪造 quote 源证据（被 G2 剥光）→ `blocked`+`invalid_citation`（不是 insufficient！P1-1 关键用例）**。
- [ ] **T1.2 实现 `_g1_verdict` + 闸门落值**；绿。
- [ ] **T1.3 复读员重 G1**：reasonable+1 源证据，mock 判 related_only 剥光 → `blocked`（had_source_backed_attempt=True；验证复读员 `never insufficient_info` 仍真）。
- [ ] **T1.4 commit。**

### 3.2 改进 #2 —— 剥坏留好 + per-finding 审计（P1-2）
**Files:** 同；测试 `test_ecl_gate_strip_keep.py`（新建）。
**Change points（`_gate_finding:186-208`）:** 遇坏 source-backed **不 return**，改为：记 `{reason, evidence_index, ref_id_hash}` → 从 `finding["evidence"]` 物理剥除 → continue；循环后算 surviving + had_source_backed_attempt → `_g1_verdict`。**per-finding 审计**：剥过的 finding 写 `finding["evidence_convergence"]={"stripped_evidence":[{reason,evidence_index,ref_id_hash}]}`（counts/codes/hash，无 quote/原文）；被剥光后 block/downgrade 的 finding 同时保留该列表（根因可见）。gate_trace（`:256-264`）加 `evidence_stripped` 计数 + `strip_by_reason`；`by_reason` 仅留 finding 级（G1/downgrade/invalid_citation）。
- [ ] **T2.1 红测（a5_0006 形态）**：finding=[ev_good 有效 + ev_bad 坏 quote] → 保留（status 不变、非 block）、`evidence` 只剩 ev_good、`finding.evidence_convergence.stripped_evidence` 含 1 条 {G2,...}、gate_trace.evidence_stripped==1。
- [ ] **T2.2 红测**：finding 仅[坏证据] → 剥光 → `_g1_verdict`（had=True → block invalid_citation）；且 stripped_evidence 仍在 finding 上（根因可见，P1-2）。
- [ ] **T2.3 实现** strip-and-continue + per-finding 审计；绿。
- [ ] **T2.4 回归**：现存 A4 gate 测试中"单坏证据→finding 级 G2/G3/G4 block"的断言须改预期：单坏且无其它源证据 → 仍 block 但 reason 变 `invalid_citation`（finding 级），坏证据原因进 stripped_evidence；多证据混合 → strip-keep。逐条核对改预期、绿。
- [ ] **T2.5 commit。**

### 3.3 改进 #3 —— 复读员推断 rubric（D3-A，软指标，P2-2）
**Files:** 同；测试 `test_ecl_verifier_rubric.py`（新建，mock 复读员）。
**Change points:** `_VERIFIER_SYSTEM`（`:277-282`）扩 rubric（对 reasonable/确认无问题型：逻辑支撑即 indirect_partial，勿因"非逐字直述"判 related_only；对 needs_review/unreasonable 维持从严）；`_build_verifier_messages`（`:301-314`）user payload **加 `status`**（不发病例外信息）。`_apply_verdict` 剥除规则**不变**（保确定性）—— rubric 靠 prompt 让复读员少误判，非改剥除逻辑、非改 `_ALLOWED_STRENGTHS`、非动 `_call_verifier` fail-closed 校验。
- [ ] **T3.1 测（mock）**：`_build_verifier_messages` 输出含 `status`；system prompt 含新 rubric 条款。
- [ ] **T3.2 实现**；绿。
- [ ] **T3.3 软 smoke（可选，真实 qwen，无 PHI 合成 inference fixture F5）**：观察 indirect_partial 保留率较旧版↑。**口径（P2-2）：只记录"降低被误剥风险"，不宣称"修复 a5_0011"。** 非硬门。
- [ ] **T3.4 commit。**

### 3.4 摘要/计数（P1-6）
**Change points（`build_ecl_summary`，实现已落）:** 新增 **`gate_modified_count`**（= GATE 降级/invalid_citation-block/剥证据的 finding 数；**verifier-only strip 不留 gate 标记、单独归 `degraded_count`，二者不混**）；`status` 改三态：`blocked_present`（有 block）> `modified_present`（无 block 但 `gate_modified_count>0` 或 `degraded_count>0`）> `passed`。另加 `downgraded_to_insufficient_count`、`invalid_citation_count`、`evidence_stripped_count`。
- [x] **T4.1 测**：仅降级无 block → `modified_present`+`gate_modified_count>0`；仅剥证据无 block → 同；仅 verifier degraded 无 gate 标记 → `modified_present` 但 `gate_modified_count==0`（名实一致）；有 block → `blocked_present`；零改动 → `passed`。现有 summary 测试预期已更。
- [ ] **T4.2 `metrics.py`**（`scripts/a5/metrics.py`→参数化后的 A6 版）：报告区分 blocked / downgraded_to_insufficient / invalid_citation / evidence_stripped。commit。

### 3.5 A5→A6 脚本参数化（P1-3，真实复测前置）—— ⛔ DEFERRED（未实现，真实 PHI 复测前必做）
**Files:** `scripts/a5/{run_acceptance,eval_offline,cleanup,publish_isolated,manifest}.py`（参数化，**不破坏 A5 默认值**——A5 已收口，默认仍 a5_*）；测试 `test_a6_script_params.py`（新建）。
**Change points（全部加参数、默认保持 a5 以不回归）:**
- run_acceptance：`--run-purpose`(默认 a5_real)、`--work-dir`(默认 storage/a5-runs)、`--skill-code-prefix`(校验用)。RAW_DIR 由 work-dir 派生。
- eval_offline：`--work-dir`、`--eval-source-prefix`(默认 a5-eval)。
- publish_isolated：`--skill-code-prefix`(默认 a5-ppi-v2)。
- cleanup：`--run-purpose`、`--skill-code-like`、`--eval-source-prefix`、`--legacy-eval-source`、`--work-dir`（全默认 a5）。
- A6 复测一律显式传 `a6_real` / `storage/a6-runs` / `a6-ppi-v2-` / `a6-eval`，**与 A5 账彻底隔离**。
- [ ] **T5.1 测**：默认参数 == 旧 a5 行为（回归）；传 a6 参数时 run_purpose/work-dir/前缀全切到 a6；cleanup 用 a6 参数 dry-run 只命中 a6、不碰 a5/canonical。
- [ ] **T5.2 实现** + commit。

---

## 4. 隔离验证（不影响非 ECL skill）—— 硬门（P1-5 改对层）
- [ ] **T-ISO.1**：mock `deep_agent_tool_runtime_service._finalize_evidence_convergence`；flag OFF（`evidence_convergence_enabled=False`）→ `_ecl_active_config` 返 None → finalize callsite（`:2504` `if evidence_convergence:`）**不调用** finalize → 断言本期所有新路径零触达。
- [ ] **T-ISO.2**：global flag ON 但 version 无 `evidence_convergence_json`（非 ECL skill）→ `_ecl_active_config` 返 None → finalize 同样不调用。
- [ ] **T-ISO.3**：复用 `test_ppi_v2_registration.py::test_flag_off_v2_routes_tool_runtime_with_no_ecl_pollution`（flag OFF 真实 routing 无 ECL 污染）改完仍绿。
- [ ] **T-ISO.4**：全量 ECL 单测 + A5 的 45 测回归绿。

---

## 5. 复测口径（P1-4 改为 fixture 硬门 + 新 raw 软）

**硬门 = 合成 no-PHI fixture 旧/新对照（确定性、committed）。** A5 raw 已删，无法对同批跑旧/新；改固化 5 个无 PHI fixture（通用临床/指南文本，`backend/tests/fixtures/ecl_a6/`），每个标注"旧闸门结果（A5 已知）→ 新闸门期望"：

| fixture | 形态(来自 A5 抽检) | 旧(A5) | 新(A6)期望 |
|---|---|---|---|
| F1 | reasonable / ddi / 0 证据（阴性"无相互作用"） | blocked G1 | **insufficient_info / G1_downgraded_unverified** |
| F2 | reasonable / dose.. / 0 证据（凭记忆断言范围） | blocked G1 | **insufficient_info / G1_downgraded_unverified** |
| F3 | reasonable / 1 伪造 quote 源证据 | blocked G2 | **blocked / invalid_citation**（P1-1：不软化成 insufficient） |
| F4 | needs_review / [有效+坏 quote] 2 源证据 | blocked G2 | **保留 needs_review、剥 1 条、stripped_evidence 记 G2** |
| F5 | needs_review / indication / 1 indirect 证据（推断型） | verifier 剥→blocked | **软**：新 rubric 下 indirect_partial 保留率↑（mock 测断言 payload 带 status + prompt 条款；真实只记趋势） |

- [ ] 硬门：F1-F4 确定性单测全绿（旧/新对照写进断言）；F5 mock 断言 + 可选真实趋势。
- [ ] **新 raw 软复测（需用户授权真实 PHI）**：参数化脚本（§3.5）发 a6 隔离 skill → 小批 flag-OFF 收 ~10 条 a6 raw（`--confirm-real`/`--continue-on-error` 同 A5 纪律）→ a6 eval。**口径**：因无 A5 raw 对照，新 raw 只看"新闸门下 blocked/downgraded/stripped 分布合理 + 误杀再抽检两模式消除且无反向 over-correction"，**不声称 delta 纯由策略变化**（agent 输出/样本会变）。
- [ ] **误杀再抽检**（同 A5 口径、本地查看、无原文）：对 a6 新 blocked 集抽 5-7 条，确认①阴性 reasonable→insufficient（不再 block）、②多证据连坐消除、③**无新增"该拦变漏放"反向误差（R1）**。

**复测后 cleanup**：参数化 cleanup 用 a6 参数 `--execute` + 独立复核清零表（同 A5）。

---

## 6. 风险
| 风险 | 缓解 |
|---|---|
| **R1 over-correction 漏放** | needs_review/unreasonable block 路径不动；坏引用仍 block（invalid_citation，P1-1）；§5 误杀再抽检专查反向误差 |
| **R2 gate 语义迁移破坏现存测试/下游/UI** | T2.4 逐条改预期；per-finding stripped_evidence 保根因（P1-2）；metrics/summary 三态同步（P1-6）；closeout 口径更新 |
| **R3 复读员 rubric 非确定** | 确定性层只验 payload+prompt；效果软指标，只宣称降风险不宣称修复（P2-2） |
| **R4 误伤非 ECL skill** | 全在 `_ecl_active_config` 闸后；T-ISO 在 finalize callsite 层断言不调用（P1-5） |
| **R5 A5/A6 串账** | 脚本参数化（§3.5）+ a6 独立前缀/work-dir + cleanup a6 参数测试（P1-3） |
| **R6 summary 仍显 passed 掩盖修改** | modified_present 三态（P1-6） |
| **R7 过期 docstring/测试误导** | T-DOC 同步（闸门侧改；复读员 never-insufficient 不变量仍真、勿误改，P2-3） |

- [ ] **T-DOC**：精确同步——闸门侧 docstring/测试名（reasonable 现可 downgrade）；`build_ecl_summary` 文档；**保留** `run_evidence_verifier`/`test_ecl_verifier.py:5` 的 `never insufficient_info`（仍成立）。commit。

## 7. 回滚
- **kill-switch**：`EVIDENCE_CONVERGENCE_ENABLED=false` 或 version 去 `evidence_convergence_json.enabled` → `_ecl_active_config=None` → 整条 ECL（含本期）即时旁路；非 ECL skill 本不受影响。
- **代码**：全集中 `evidence_convergence_service.py`（+ 脚本参数化，默认不变）；T0-T5 各独立 commit 可单 revert；`_g1_verdict` 新增函数，revert 即恢复旧 G1。
- **数据**：a6 复测产物由 a6 参数 cleanup `--execute` 清零 + 独立复核；canonical PPI 全程不碰。

## 8. 缺失内容补齐对照（评审 §5）
- 旧/新 evaluator 对照 → §5 fixture 表（F1-F5，committed no-PHI）。
- per-finding strip audit schema → §3.2 `finding.evidence_convergence.stripped_evidence`。
- A6 脚本参数化清单 → §3.5。
- A6 cleanup 独立复核 → §5 末 + §7。
- summary 状态新语义 → §3.4 三态。
- fixture 列表 + 验收命令 → §5 表 + 新 raw 软复测命令（脚本参数化后给全量命令行）。

## 9. Self-review
- 覆盖 closeout §4 三项 + 评审 6×P1 + 3×P2 ✓；无占位（每 Task 给红测对象+行号+预期）✓；类型一致（`_g1_verdict` 三态两处复用，had_source_backed_attempt 维度贯穿闸门/复读员）✓；范围守住（service + per-skill bundle + 脚本参数化，flag/per-skill 闸后，T-ISO 守非 ECL）✓。
- 待用户拍：冻结 D1-A-refined + D3-A（是否同意 / 还是要 D1-B/D3-B 另立）；是否授权真实 PHI 软复测。
