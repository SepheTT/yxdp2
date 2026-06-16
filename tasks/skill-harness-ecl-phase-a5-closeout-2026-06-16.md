# ECL Phase A5（真实处方验收）收口报告 — 2026-06-16

**结论：A5 机器层验收通过，作为试点已达目的。** 真实 PPI 处方 + 真实 LLM（chocwell `qwen3.6-27b`，registry=true）跑通了证据收敛全链路（闸门 G1–G6 / 独立复读员 / 写回 / 摘要 / 清理），n=20 指标有稳定趋势，定向误杀抽检找到 2 个有价值的 ECL 设计问题。本阶段**不修**这些策略，固化为 A6 / A4-followup 输入后清理收口。

> 本文件仅含 counts-only 与无原文结论。**不含任何病例原文、KB quote、患者字段、药品明细。** 维度名（ddi / indication / dose_frequency_route_duration）是 skill schema 字段，非患者数据。

---

## 1. 机器层验收证据（全程真实 LLM，去标识处方）

| 环节 | 证据（counts-only） |
|---|---|
| **flag-OFF 基线** | 收集 20 条去标识处方的原始 result.json（`schema_version=ppi_single_agentic_findings_v1`、`output_object_json=NULL`、无 `evidence_convergence_summary`，即无 ECL 污染） |
| **flag-ON（ECL 触发）** | 1 条：ECL finalize hook 真触发 → `output_object_json` 写回 + `result.json` 带 `evidence_convergence_summary`（双出口同源 A4d 成立）；summary=`blocked_present` / finding_count=5 / blocked=1 / degraded=0 / verifier=`evidence_verifier` |
| **Phase 3 离线评估** | 对 20 条 raw 跑确定性闸门（真实 KB）+ 复读员（真实 qwen）：见 §2 |
| **fail-closed / 输入护栏** | runner 与 eval 均硬断言"非 mock + endpoint==已授权 chocwell qwen"；result.json 缺失/schema 不符/flag-OFF 带 ECL 摘要/flag-ON 缺摘要均 exit≠0；闸门 parse 级失败→run failed、content 级→单条 blocked |
| **cleanup dry-run** | 识别全部 a5_real run + 隔离 skill/version/snapshot + artifact dirs；审计行分两类：run audit 3 + eval audit 51（11 旧 `a5-eval` + 40 新 `a5-eval-eb433651`） |

**运行健壮性（真实记录）**：a5_real 共 success 21 / failed 5。失败 5 条 = 1 条 flag-ON 上游**瞬时 400**（重试即过，26+/27 成功率，合成复刻 200 证明请求结构合法）+ 2 条记录（`a5_0012`/`a5_0013`）**确定性 content-specific provider 400**（连续失败、~900B 非体积异常，已用 `--continue-on-error` 跳过、记账，不计入 20 条干净基线）。主 agent 对单次瞬时 400 不重试属**生产侧脆弱点**（非 A5、未动生产代码），由 resumable runner 兜住。

---

## 2. n=20 指标摘要（counts-only）

| 指标 | n=20 | n=5（前次，趋势对比） |
|---|---|---|
| 评估处方 / findings | 20 / 73（input_invalid 0） | 5 / 21 |
| 闸门拦截 | **15（20.6%）** | 7（33%） |
| gate_reason 分布 | `G1_no_source_backed`×13 + `G2_quote_mismatch`×2 | G1×6 + G2×1 |
| 复读员 | 查 40，剥离证据 1 + 降级 blocked 1，unavailable 0 | 查 9，剥离 0 |
| degraded | 1（1.4%） | 0 |
| verifier 延迟 | per-call p50 0.91s / p95 1.25s / max 2.19s（«60s）；整轮 p95 3.04s / max 3.18s（«180s） | p95 1.25s / 3.24s |
| 超时 / 超预算 / caps 触顶 | 0 / 0 / 0 | 0 / 0 / 0 |
| Phase-4 产品门 | 全过 | 全过 |

**读法**：拦截以**闸门驱动**为主（主因 G1=硬结论无可核验证据），样本扩大后拦截率由 33%→~20% 趋稳；复读员效果小但真实（~1% 降级）；A4 占位 caps（60s/180s/20/8）一个没碰=安全但偏松，**换模型须重测+重校 caps**（指标随模型变；详见对话中"换模型"分析）。

---

## 3. 误杀抽检（7 条定向小抽样，无原文判定表）

抽样口径：从 n=20 拦截里取 counts 指向的最小范围——3 条 G1 + 2 条 G2（gate 层，确定性可复现）+ 复读员降级 2 条（verifier 层，nondeterministic）。**本地查看病例内容，未入 git，报告无原文。**

| record/finding | gate_reason | 人工判定 | 原因分类（无原文） |
|---|---|---|---|
| a5_0001 #2 | G1_no_source_backed | 该拦 | 阴性 DDI 结论标 reasonable 却零证据（应为 insufficient_info） |
| a5_0014 #2 | G1_no_source_backed | 该拦 | 阴性 DDI 结论自承未检索到，仍标 reasonable |
| a5_0022 #1 | G1_no_source_backed | 该拦 | 剂量合理性结论断言具体说明书数值范围却零引用（凭记忆） |
| a5_0002 #0 | G2_quote_mismatch | 该拦 | 唯一引用主题与结论不符 + 非 KB 逐字子串 |
| a5_0006 #1 | G2_quote_mismatch | **疑似误杀** | 本有一条逐字匹配且主题相关的有效引用，因第二条证据 quote 不匹配被整条拦 |
| a5_0011 #0 | verifier→G1 | **疑似误杀** | 阴性/缺失类适应证推断，证据为相关清单（非直接陈述），被复读员剥离→拦 |
| a5_0021 #1 | verifier→G1 | 无法判断 | 复读员剥离剂量证据致整条拦；未取被剥 quote，判不了正确剥离 vs 误杀 |

**汇总：4 该拦 / 2 疑似误杀 / 1 无法判断。** 口径：7 条是定向小抽样、非全量统计，**误杀率不外推**；复读员非确定（本次降 2、eval 当时 1），gate 层确定可复现；以上为**产品层判定**，阴性结论该不该拦属临床+产品策略问题，仍需临床方签核。

---

## 4. ECL 改进待办（A6 / A4-followup 输入，本阶段不修）

抽检暴露两个"过度拦截"模式 + 一个策略缺口：

1. **阴性 / 缺失类结论需要专门 provenance 或状态策略。** "无相互作用""无适应证"等结论本质难有"直接陈述"证据，不能简单按"硬结论无直接证据"拦。根因一半在 agent（把阴性标成 `reasonable` 而非 `insufficient_info`）、一半在 ECL（缺"已检索、无命中"这类阴性 provenance / 状态通道）。涉 a5_0001 / a5_0014（gate）+ a5_0011（verifier），同一病根。

2. **gate 应从"一条坏证据 block 整条"改为"剥坏证据、保留好证据、再跑 G1"。** 现闸门遇首个不匹配的源证据即整条 block，即使另有逐字有效引用（a5_0006）。应改为只剥单条坏证据（类比复读员对 `related_only` 的处理），剥完再以剩余证据跑 G1。

3. **verifier 对推断类结论的判定需单独 rubric / 策略确认。** 复读员把"相关但非直接陈述"的证据按 related_only 剥离，会连带拦掉临床合理的推断型结论（a5_0011）。需为推断类结论单独定义"何为足够支撑"的 rubric，并确认是产品策略还是临床策略。

> **明确：A5 本阶段不修以上策略。** 仅作为下一阶段（A6 或 A4-followup）的输入。换模型场景另需"重跑 eval + 重校 caps"复测清单（指标随模型变，机制不变）。

---

## 5. 隔离资产 & 工程记录（清理目标）

- 隔离 skill：`a5-ppi-v2-3a849c62`（skill_id `bb50d47a-b5f3-4e23-817b-b0dcbab55f15` / version_id `0fb8d1f4-5ed5-442d-98b5-43d371dbdb06`），**不碰 canonical PPI**。
- 真实数据全程 gitignored（`storage/a5-runs/` + `storage/artifacts/<run_id>/` 在 STORAGE_ROOT、工作树外）；提交零 PHI。
- 脚本：`scripts/a5/{ingest,manifest,publish_isolated,cleanup,runtime_guard,metrics,eval_offline,run_acceptance}.py`；**45 个 A5 单测绿**。
- commit 链：`774dd488`(plan) → `352c60a1`(脚本) → `8857d3c0`(入口护栏) → `5aae9d17`(skip-existing-raw) → `0f28d33b`(eval 安全门) → `28241b1a`(eval 审计可清) → `6fa6ee46`(continue-on-error/target-raw-count)。

## 6. 收口动作

- [x] 本收口文档（counts-only / 无原文）。
- [x] `python scripts/a5/cleanup.py --execute`（2026-06-16 已执行）：删除 26 个 a5_real run（+events）、隔离 skill ×1 + version ×1、26 个 artifact 目录、snapshot ×1、`storage/a5-runs/`，以及 llm_call_audit **3 run + 51 eval**（11 旧 `a5-eval` + 40 `a5-eval-eb433651`）；脚本内置断言通过。
- [x] **独立复核清零（非脚本自断言，单独 DB/FS 查询，2026-06-16）**：

  | 检查项 | 结果 |
  |---|---|
  | `general_runs` where `run_purpose='a5_real'` | **0** ✓ |
  | `skills` where `skill_code LIKE 'a5-ppi-v2-%'` | **0** ✓ |
  | 隔离 `skill_version` `0fb8d1f4-…` | **0** ✓ |
  | `llm_call_audit` where `source_id LIKE 'a5-eval%'`（eval audit） | **0** ✓ |
  | `llm_call_audit` for flag-ON run（run audit） | **0** ✓ |
  | `storage/a5-runs/` | 不存在 ✓ |
  | 抽样 `storage/artifacts/<run_id>/` | 不存在 ✓ |
  | snapshot `storage/skill-bundles/<version_id>/` | 不存在 ✓ |

  > 主 agent 的 `source_kind='unknown'` 审计行无法按 run_id 归因，按设计**不追删**（仅 metadata、无原文）。canonical PPI skill 未受影响。

- [x] **A5 干净收口**：隔离资产清零、工作树干净（closeout 文档已提交 `dbab8f77`，main 未碰）；ECL 策略改进转 §4，作为 A6 / A4-followup 输入。
