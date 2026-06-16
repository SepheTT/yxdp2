# ECL Phase A6（证据收敛策略改进）实现计划 — 2026-06-16

> **For agentic workers:** 实现前先让用户确认 §2 的两个设计分叉（D1 状态 vs provenance、D3 rubric 形态）。本计划遵循 TDD、确定性优先、ECL flag/per-skill 限定。

**Goal:** 修掉 A5 closeout（`tasks/skill-harness-ecl-phase-a5-closeout-2026-06-16.md` §4）暴露的 3 个 ECL 策略问题，全部限定在证据收敛层内、ECL flag + per-skill 激活内生效，**不影响任何非 ECL skill**。

**Architecture:** 改动集中在 `backend/app/services/evidence_convergence_service.py`（确定性闸门 + 复读员）+ PPI v2 bundle（per-skill SoT `storage/skill-templates/ppi-single-agentic-v2/`）。两层都只在 `_ecl_active_config(version)` 返回非 None（全局 flag ON + 该 version 声明 `evidence_convergence_json.enabled=true`）时被调用。

**Tech Stack:** Python（psycopg / sqlite KB / instructor 不涉及）；单测 `unittest`（`backend/tests/unit/`）；真实复测复用 A5 脚本 `scripts/a5/*`。

**严格范围（不做 Phase B）：** ❌ 不接 0603、❌ 不做平台 KB、❌ 不做语义检索、❌ 不回炉重写 bundle、❌ 不动 agent 主推理框架。只动闸门/复读员策略 + 必要的 per-skill bundle 契约。

---

## 1. 已核实的真实代码事实（亲自 Read，change points 之锚）

- **闸门 `_gate_finding`**（`evidence_convergence_service.py:170-213`）：G6 先剥 lead；对每条 source-backed 证据**遇首个失败即 `return reason`**（`:194/197/199/201/204/207`）→ 整条 finding 被 block（`run_evidence_gate:248-252`）。G1 在 `:211-212`：`status in _NON_PASS_HARD_STATUSES and surviving_source_backed==0 → "G1_no_source_backed"`。
- **`_NON_PASS_HARD_STATUSES`**（`:57`）= `{reasonable, needs_review, unreasonable}` —— **含 reasonable**。
- **bundle validator**（`storage/skill-templates/ppi-single-agentic-v2/scripts/validate_result.py:19/133`）：`NON_PASS_STATUSES = {needs_review, unreasonable}` —— **不含 reasonable**。**⇒ 闸门比包内 validator 严：reasonable 无证据，validator 放行、闸门 block。这是 A5 阴性 reasonable 被拦的根因。**
- **SKILL.md:113**：`禁止把"未命中工具结果"解释成"必然合理"` —— 即 no-hit 阴性**本应 insufficient_info，不该标 reasonable**。A5 的 a5_0001/a5_0014 是 agent 违反此条 + 闸门再 block。
- **无任何"阴性 attestation / search-no-hit provenance"概念**（subagent 核 5 文件）：`search-kb` 无命中只回 `{"leads": []}`（`ppi_review_tools.py:592-635`），无 `no_hit` 标记；owner_type 无 `negative_result`。
- **复读员**：`_VERIFIER_SYSTEM`（`:277-282`）rubric；`_build_verifier_messages`（`:301-314`）**只发 conclusion+dimension+evidence，不发 status / 结论类型**；`_apply_verdict`（`:355-370`）剥 `related_only/unrelated`；`run_evidence_verifier` 剥完**重跑 G1**（`:457-459`）`if not _source_backed_evidence(finding): status="blocked"; gate_reason="G1_no_source_backed"`。**⇒ 推断类结论的"相关但非直接陈述"证据被剥→重 G1→blocked（A5 的 a5_0011）。**
- **激活谓词** `_ecl_active_config`（`general_task_service.py:182`）：全局 flag + version.evidence_convergence_json.enabled。闸门/复读员只在它非 None 时跑 → **天然不碰非 ECL skill**。

---

## 2. 实现前须用户确认的设计分叉

### D1（对应改进 #1）：阴性/无证据 reasonable —— 选「状态策略」还是「provenance 策略」？
| | **D1-A 状态策略（推荐）** | **D1-B provenance 策略** |
|---|---|---|
| 做法 | 闸门/复读员对 **reasonable 且无 surviving source-backed** → **降级为 `insufficient_info`**（不是 blocked）。needs_review/unreasonable 无证据**仍 blocked**（断言问题必须有据）。 | 新增 `provenance.channel="search_no_hit"` attestation：agent 检索无命中时记录"已查 X、owner_types Y、无命中"，闸门认它对**阴性 dimension（ddi 等）**满足证据要求 → reasonable 可成立。 |
| 改面 | 仅闸门/复读员（确定性、纯代码）。 | 闸门 + bundle（search-kb 回 no-hit token / SKILL.md 指示 attest / output_contract 定 provenance）+ agent 行为依赖。 |
| 与铁律 | 一致：finding 变 insufficient_info（本就免证据），不再是"非 insufficient 无证据"。 | 一致：阴性结论由 attestation 背书。 |
| 与 SKILL.md:113 | 一致（no-hit→insufficient_info）。 | 放宽（允许 attest 后标 reasonable）。 |
| 风险 | reasonable 的"无问题"被降成 insufficient_info，临床侧可能想看到正面"无相互作用"。 | "查无"≠"无"（KB 不全），attestation 是弱证据；agent 须真去查、真去 attest，行为不可靠。 |
| 工作量 | 小（§3.1）。 | 中（闸门 + bundle + agent，§3.1-alt）。 |

> **推荐 D1-A**：最小、确定性、与铁律和 SKILL.md 一致；把 a5_0001/a5_0014/a5_0022 统一从"blocked（像出错）"变"insufficient_info（诚实：未核实）"。D1-B 作为后续可选增强（让"无相互作用"可正面成立）单列，不在本期默认范围。**用户拍 A 还是 A+B。**

### D3（对应改进 #3）：复读员推断类 rubric —— 给多少上下文？
- **D3-A（推荐）**：扩 `_VERIFIER_SYSTEM` rubric + `_build_verifier_messages` **加发 `status`**，让复读员区分"断言问题型"（needs_review/unreasonable，要求 direct/indirect_partial 直接支撑）vs"确认无问题/阴性型"（reasonable，允许 indirect_partial 逻辑支撑、不因"非逐字直述"就剥）。
- **D3-B**：bundle/agent 给每条 finding 打 `conclusion_kind`（assertion / inference），复读员按 kind 选 rubric。更准但要 bundle+agent 改动。
> **推荐 D3-A**（纯复读员层，无 bundle 依赖）。D3-B 作可选。**用户确认。**

### D2（改进 #2）无分叉：直接实现"剥坏留好再跑 G1"。

---

## 3. 改动点（per-improvement，file:line + TDD 任务）

> 公共前置（Task 0）：抽共享判定 `_g1_verdict(status, has_source_backed) -> ("keep"|"block"|"downgrade")`，供闸门 G1 与复读员重 G1 复用，避免两处口径漂移。

### 3.1 改进 #1 —— 阴性/无证据 reasonable 降级（D1-A）

**Files:** `backend/app/services/evidence_convergence_service.py`；测试 `backend/tests/unit/test_ecl_negative_downgrade.py`（新建）。

**Change points:**
- 新增 `_g1_verdict(status, has_source_backed)`：`needs_review/unreasonable & 无据 → "block"(G1_no_source_backed)`；`reasonable & 无据 → "downgrade"(→insufficient_info, gate_reason="G1_downgraded_unverified")`；有据 → "keep"。
- `_gate_finding`（`:210-213`）：用 `_g1_verdict` 替换裸 G1；**不在 `_gate_finding` 直接改 status**（保持它返回 reason 的契约）——改为返回结构 `(verdict, reason)` 或新增返回"downgrade"信号，由 `run_evidence_gate`（`:248-252`）落 status：block→`status="blocked"`、downgrade→`status="insufficient_info"`+`gate_reason="G1_downgraded_unverified"`，分别计数。
- `run_evidence_verifier` 重 G1（`:457-459`）：同样走 `_g1_verdict`——reasonable 剥到 0 源证据 → insufficient_info（不是 blocked）。
- `_NON_PASS_HARD_STATUSES`（`:57`）：保留给"哪些状态要过 G1 检查"，但 verdict 由 `_g1_verdict` 决定 block/downgrade。

- [ ] **T1.1 写红测**：合成 reasonable+0 源证据 finding → 期望 `run_evidence_gate` 后 `status=="insufficient_info"`、`gate_reason=="G1_downgraded_unverified"`，**非 blocked**；needs_review+0 源证据 → 仍 `blocked`/`G1_no_source_backed`。
- [ ] **T1.2 实现** `_g1_verdict` + 闸门落值；跑绿。
- [ ] **T1.3 复读员重 G1**：合成 reasonable+1 源证据，mock 复读员判 related_only（剥光）→ 期望 verifier 后 `insufficient_info` 非 blocked；needs_review 同场景 → blocked。
- [ ] **T1.4 commit**。

### 3.2 改进 #2 —— 闸门"剥坏证据、保留好证据、再跑 G1"

**Files:** 同上 service；测试 `backend/tests/unit/test_ecl_gate_strip_keep.py`（新建）。

**Change points（`_gate_finding:186-208`）:**
- 把"遇首个坏 source-backed 即 `return reason`"改为：**记录该证据的 strip-reason、从 `finding["evidence"]` 物理剥除该条、continue**；不再 early-return。
- 循环结束后：`surviving_source_backed` = 通过全部 G3/G2/G5/G4 的条数；走 `_g1_verdict`。
- **语义迁移（须写进测试 + 更新 metrics）**：G2/G3/G4/G5 从"finding 级终止 reason"变"证据级 strip reason"。finding 级 `gate_reason` 仅在 `_g1_verdict=block/downgrade` 时出现（G1 / G1_downgraded）。
- gate_trace（`:256-264`）：新增 `evidence_stripped` 计数 + `strip_by_reason` 直方图；`by_reason` 仅保留 finding 级（G1/downgrade）。
- `metrics.py`（`scripts/a5/metrics.py`）：`gate_reason_histogram` 现读 finding-level gate_reason，语义不变；新增可选 `gate_evidence_stripped` 汇总（非阻断）。

- [ ] **T2.1 写红测**：finding 带 [有效源证据 ev_good + 坏 quote ev_bad]（即 a5_0006 形态）→ 期望闸门后 finding **保留（status 不变、非 blocked）**、`evidence` 只剩 ev_good、gate_trace.evidence_stripped==1、strip_by_reason 含 G2。
- [ ] **T2.2 写红测**：finding 仅 [坏证据]（无有效）→ 剥光 → `_g1_verdict`（hard→block / reasonable→downgrade）。
- [ ] **T2.3 实现** strip-and-continue；跑绿。
- [ ] **T2.4 回归**：原 A4 gate 测试（`test_*` 现存 G2/G3/G4 单坏证据用例）须更新预期：单坏证据且无其它源证据时仍 block（行为不变）；多证据混合时改为 strip-keep。逐个核对、改预期、跑绿。
- [ ] **T2.5 commit**。

### 3.3 改进 #3 —— 复读员推断类 rubric（D3-A）

**Files:** 同上 service；测试 `backend/tests/unit/test_ecl_verifier_rubric.py`（新建，mock 复读员 + 一条真实 smoke 可选）。

**Change points:**
- `_VERIFIER_SYSTEM`（`:277-282`）：扩 rubric —— 明确"对**确认无问题/阴性型结论（reasonable）**，逻辑上支撑即可给 indirect_partial、勿因'非逐字直述'判 related_only；对**断言问题型（needs_review/unreasonable）**维持从严"。仍只降不升、仍只输出原 JSON schema（不改 `_ALLOWED_STRENGTHS`、不改 `_call_verifier` 校验，避免破坏 fail-closed）。
- `_build_verifier_messages`（`:301-314`）：user payload **加 `status`** 字段（让复读员知道结论类型）。**不发病例外信息**（仍只 conclusion/dimension/status/evidence 片段）。
- `_apply_verdict`（`:355-370`）：strip 阈值不变（related_only/unrelated 剥）——rubric 升级靠 prompt 让复读员**少误判**为 related_only，而非改剥除规则（保持确定性的剥除语义）。

- [ ] **T3.1 写测（mock 复读员）**：验 `_build_verifier_messages` 输出含 `status`；验 reasonable 型 finding 走新 rubric 文案路径（断言 system prompt 含新条款、payload 含 status）。
- [ ] **T3.2 实现** prompt + payload 改动；跑绿。
- [ ] **T3.3（可选 smoke，真实 qwen）**：对 a5_0011 形态的合成 inference finding（通用临床文本、无 PHI）跑真实复读员，观察 indirect_partial 保留率较旧 rubric 上升（**软指标、非确定、不作硬门**）。
- [ ] **T3.4 commit**。

### 3.4 摘要/计数（Task 4）
- [ ] `build_ecl_summary`（`:468-487`）：新增 `downgraded_to_insufficient_count`（与 blocked 区分）；`degraded_count` 维持。更新对应测试。
- [ ] `metrics.py`：报告区分 `blocked` / `downgraded_to_insufficient` / `gate_evidence_stripped`。commit。

---

## 4. 隔离验证（不能影响非 ECL skill）—— 硬门

- [ ] **T-ISO.1**：复用 A4 的 flag-OFF seam 测试（`backend/tests/integration/test_ppi_v2_registration.py::test_flag_off_v2_routes_tool_runtime_with_no_ecl_pollution`）——flag OFF 时 `_ecl_active_config=None`，闸门/复读员**不被调用**，本期改动全部不触达 → 断言 output_object_json NULL、无 convergence 事件、无 ECL 字段。本期代码改完此测须仍绿。
- [ ] **T-ISO.2**：新增"非 ECL skill"单测：构造 `evidence_convergence_enabled=False`（或 version 无 evidence_convergence_json）→ 断言 `_g1_verdict`/strip 等新路径**不进入**（`_ecl_active_config` 返回 None，整条 finalize hook skip）。
- [ ] **T-ISO.3**：全量 ECL 单测 + 受影响包（A5 的 45 测）回归绿。

---

## 5. 复测口径（改完怎么证明有效，分确定性 / 真实两层）

**确定性层（硬门，必须过）：**
- §3 各红测全绿；T2.4 现存 gate 测试预期更新后全绿；T-ISO 全绿。
- **离线再评对照**：复用 A5 脚本——`scripts/a5/ingest.py`（xlsx 仍在）→ `publish_isolated.py` 发一个 **A6 隔离 skill**（`a6-ppi-v2-<uuid>`，注意把 cleanup 的 `ISO_SKILL_LIKE`/`LEGACY_EVAL` 改成 a6 前缀或新增）→ 小批 flag-OFF 收 ~10 条 raw（**需用户授权真实 PHI，按 A5 同样的 `--confirm-real`/`--continue-on-error` 纪律**）→ `eval_offline.py` 对照。
- **期望 delta（确定性可断言，对同一批 raw 跑旧 vs 新闸门）**：
  - 阴性/无证据 reasonable：`G1_no_source_backed`（blocked）↓、`G1_downgraded_unverified`（insufficient_info）↑（a5_0001/a5_0014/a5_0022 形态迁移）。
  - 多证据 finding：`G2_quote_mismatch` 等**finding 级**终止 ↓、`gate_evidence_stripped` ↑、原 a5_0006 形态 finding 不再被整条拦。
  - blocked_rate 预计下降（部分 block→downgrade / strip-keep）；**这是预期，不是回归**。

**真实层（软指标，记录不作硬门）：**
- 复读员 rubric：a5_0011 形态 inference finding 的"被剥→blocked"比例较旧版下降（nondeterministic，多跑几次看趋势）。
- **误杀再抽检**：对新 blocked 集重抽 5-7 条（同 A5 口径，本地查看、无原文汇报），确认两个过度拦截模式（阴性 reasonable、多证据连坐）已消除，且**未新增**该拦变漏放（over-correction）的反向误差。

**复测前置：** 真实 PHI 复测须用户单独授权（同 A5）；不授权则只交付确定性层 + 合成 fixture 结论。

---

## 6. 风险

| 风险 | 说明 | 缓解 |
|---|---|---|
| **R1 over-correction（漏放）** | reasonable 降级 + 剥坏留好 会让更多 finding "活下来"，可能放过本该 block 的。 | needs_review/unreasonable 的 block 路径**不动**（断言问题仍须证据）；§5 误杀再抽检专门查反向误差。 |
| **R2 gate 语义迁移破坏现存测试/下游** | G2/G3/G4 从 finding 级变证据级 reason，现存断言 + metrics 直方图会变。 | T2.4 逐条更新；metrics 区分 finding 级 vs 证据级；closeout/eval 报告口径同步。 |
| **R3 复读员 rubric 非确定** | prompt 改动效果不可确定性验证。 | 确定性层只验"payload 带 status + prompt 含新条款"；效果走软指标，不作硬门。 |
| **R4 误伤非 ECL skill** | 改在共享 service。 | 全在 `_ecl_active_config` 闸后；T-ISO 三测兜底。 |
| **R5 D1-A 把"无问题"降成 insufficient_info 不合临床预期** | 临床想看到正面"无相互作用"。 | 列为 D1 决策点交用户；若选 A+B 则用 attestation 让阴性可正面成立。 |
| **R6 cleanup/前缀串味** | A6 隔离 skill 用 `a6-` 前缀，A5 的 cleanup 只认 `a5-`。 | 复测脚本新增 a6 前缀常量或参数化；复测后同样 `--execute` 清理 + 独立复核清零。 |

## 7. 回滚策略

- **即时 kill-switch**：`EVIDENCE_CONVERGENCE_ENABLED=false`（全局）或该 skill version 去掉 `evidence_convergence_json.enabled` → `_ecl_active_config=None`，**整条 ECL（含本期改动）即时旁路**，非 ECL skill 本就不受影响。
- **代码回滚**：本期改动全部集中在 `evidence_convergence_service.py`（+ 可选 bundle）。按 commit 粒度（T1/T2/T3/T4 各独立 commit）可单项 revert。`_g1_verdict` 为新增函数，revert 即恢复旧 G1。
- **数据回滚**：复测产生的 a6 隔离 skill/run/audit/raw 由复测版 cleanup `--execute` 清零（独立复核），不留痕；canonical PPI 全程不碰。

---

## 8. Self-review（spec 对照）
- 覆盖 A5 closeout §4 三项：#1→§3.1+D1、#2→§3.2、#3→§3.3+D3 ✓
- 无占位：各 Task 给了红测对象 + 改动行号 + 预期 ✓
- 类型一致：`_g1_verdict` 三态在闸门与复读员两处复用、口径单一 ✓
- 范围守住：仅 service + per-skill bundle，flag/per-skill 闸后，T-ISO 守非 ECL skill；无 Phase B ✓
- 待用户拍：D1（A / A+B）、D3（A / B）、是否授权真实 PHI 复测。
