# PPI DDI / Compatibility / Admin-Constraint Distillation — 2026-05-27

Branch: `feat/ppi-ddi-compatibility-distillation`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ppi-ddi-distillation`
Anchor skill: `PPI 表格批量点评` (published) `skill_id = 59cbeef4-3b3a-431c-a314-eb18b4ef4d16`
Downstream consumer: `PPI-Single点评` (`skill_id = 42406ece-ea88-46bb-b681-52df9bee4886`) via `bootstrap.py::_overlay_ppi_single_package_asset`.

## Phase 1 — Read-only fact verification (complete)

- 18 KB documents (11 PPI 说明书包 + 7 PPI 相关指南-知识库上传) confirmed bound to PPI 表格批量点评 with `binding_scope=specific_skill, enabled=t, parse_status=success, index_status=success`.
- 11 PPI 说明书包 doc_ids enumerated in `tasks/ppi-ddi-distillation/scan_keywords.py::DOCS` for downstream tooling.
- PPI-Single 自身仅绑 `seed-case-platform-reference-kb` + `seed-ppi-prescription-review-reference-kb`，DDI 资产通过 `clinical_table_batch_review` package 的 authoring/runtime bundle overlay 进入运行时。
- 现状缺陷确认（必须修复）：现有 12 条 `ddi_catalog.interacting_drugs` 中，8 条（phenytoin/diazepam/ketoconazole/itraconazole/nelfinavir/atazanavir/citalopram/imipramine）的 `source_refs` 指向 `质子泵抑制剂审方规则专家共识.pdf` 的论文摘要段（sem_p1_1），不是真正的相互作用陈述。本次蒸馏全面替换为 per-drug paragraph 锚定。
- 现有 3 条 `administration_constraints.entries`（注射用奥美拉唑/兰索拉唑/泮托拉唑）的字段完整性 OK，但缺少注射用艾司奥美拉唑/雷贝拉唑/艾普拉唑 + 各自的精确 min/max infusion + reconstitution constraints。
- `engine.py::_administration_constraint_violations` 已支持 route/duration/diluent allow-list/min-max-infusion-minutes/max-reconstituted-hours 五个字段检查，无需新增 op。
- `record_findings_projection.py` 已对 `ppi_omeprazole_clopidogrel_ddi_v1` / `ppi_high_risk_ddi_watchlist_v1` 做 conclusion + management 投影；watchlist 扩展 drugs 不需要新增投影逻辑。

## Phase 2 — Coverage manifest（18 文档全扫描）

`scripts/poc/sync_ppi_clinical_dicts.py` 把 chunks 全部导出到 `tasks/ppi-ddi-distillation/chunks_<alias>.json`，再用 `scan_keywords.py` 按 38+ 关键词扫到 184 个候选 chunk。5 个并行子代理（A–E）共抽取 **275 条候选资产**，覆盖矩阵如下：

| alias | doc_title | total_chunks | candidate_chunks | extracted_assets | 说明 |
| --- | --- | --- | --- | --- | --- |
| omeprazole | 奥美拉唑.md | 8 | 8 | 20 | DDI: ketoconazole/itraconazole/clarithromycin/digoxin/cyclosporine/theophylline/cisapride/quinidine/caffeine/diazepam/phenytoin/warfarin/nifedipine; 注射用奥美拉唑钠 IV 配伍/输注约束 |
| lansoprazole | 兰索拉唑.md | 7 | 7 | 7 | DDI: diazepam/phenytoin/acetaminophen/atazanavir contraindicated; 注射用兰索拉唑 IV 配伍/复溶/1.2μm 过滤器 |
| pantoprazole | 泮托拉唑.md | 5 | 5 | 4 | DDI: ketoconazole; 注射用泮托拉唑钠 IV 配伍/复溶/滴注 15–60 分钟/4 小时复溶时限 |
| rabeprazole | 雷贝拉唑.md | 4 | 4 | 3 | DDI: digoxin (升高血浓度)/ketoconazole (停用本药); 制酸剂分时给药 (requires pharmacist review) |
| ilaprazole | 艾普拉唑.md | 8 | 5 | 3 | DDI: ketoconazole/itraconazole; midazolam CYP3A4 弱抑制 31–41% |
| esomeprazole_label_a | 埃索美拉唑.md | 13 | 8 | 7 | DDI: ketoconazole/itraconazole/diazepam/citalopram/imipramine/phenytoin/cisapride/clarithromycin (含量化数据) |
| esomeprazole_label_b | 艾司奥美拉唑.md | 1 | 0 | 0 | 文档极简（174 字节别名说明书），无可抽内容；运行时通过埃索美拉唑别名复用 |
| vonoprazan | 伏诺拉生.md | 1 | 0 | 0 | 文档极简（168 字节占位说明），无可抽 DDI/配伍内容 |
| clopidogrel | 氯吡格雷.md | 13 | 13 | 1 | 仅 chunk 10 的 CYP450 活化路径段（requires_pharmacist_review，PPI 未在原说明书 DDI 段被点名）；其他 12 chunks 在 rejected_chunks |
| warfarin | 华法林.md | 10 | 10 | 0 | 全部 chunks 在 rejected_chunks — 华法林说明书 DDI 段枚举 aspirin/cimetidine/quinidine/erythromycin/rifampin 等，但未点名任何 PPI；以 PPI 说明书侧的引用为准 |
| digoxin | 地高辛.md | 6 | 6 | 0 | 同上，地高辛说明书 DDI 段未点名 PPI；以 PPI 侧 + 优化/审方共识为准 |
| pediatric_ppi_consensus | 儿童 PPI 共识(2019) | 8 | 8 | 12 | 儿童特异：肠溶颗粒/微囊不可粉碎咀嚼、餐前 30–60 分钟、注射用 PPI 静滴/静推区分、终端滤器、SRMD q12h/q8h 序贯口服；class-level pH-mediated 吸收 (ketoconazole/diazepam/digoxin/phenytoin/warfarin) |
| oral_antithrombotic_gi | 口服抗栓损伤共识 | 10 | 10 | 9 | DAPT/双联抗栓 + PPI 联合管理；omep/esom 强 CYP2C19 抑制 → rabep/pantop 偏好；Forrest IIc/III 恢复抗血小板+PPI 策略 |
| antiplatelet_gi_2012 | 抗血小板 GI 2012 | 14 | 14 | (合并到 Agent C 输出共 53) | omep/esom + clopidogrel avoid_combination/high; pantop + clopidogrel use_with_caution/low; 西咪替丁 + clopidogrel avoid; 华法林+aspirin+clopidogrel 三联 INR 2.0–2.5 |
| ppi_clinical_guideline_2020 | PPI 临床应用指导原则 2020 | 11 | 11 | (合并到 Agent C 共 53) | §1.1.4 CYP 类底物清单（13 条 requires_pharmacist_review，待药师按品种特性细化）；表7/表8 每种 PPI 注射剂的溶媒/输注时间/保存时间/速率 |
| ppi_optimization_consensus | PPI 优化应用共识 | 39 | 33 | 57 | 表9 含 gefitinib/dasatinib/erlotinib/warfarin/cilostazol/cisapride/citalopram/escitalopram/MMF/MTX/digoxin/ketoconazole/itraconazole/voriconazole/atazanavir/nelfinavir/phenytoin/tacrolimus/clarithromycin/rifampin/St John's wort/saquinavir/rilpivirine 等高质量 DDI 矩阵 |
| ppi_prescription_review_consensus | PPI 审方规则共识 | 31 | 30 | 96 | 每种 PPI 的审方规则表（适应证/用法用量/特殊人群/DDI）；为 phenytoin/methotrexate/citalopram/atazanavir/nelfinavir 等提供真正 per-drug 段落，替换原 abstract-only refs |
| laryngopharyngeal_reflux | 咽喉反流共识 | 45 | 23 | 2 (含 1 chunk 临时纳入药师复核) | 主要为 LPR 病种共识，PPI DDI 内容稀薄；rejected_chunks=43/45 |

总计：18 个文档全部扫描，**0 个文档为 blocker**（vonoprazan + esomeprazole_label_b 的极简文档已知是说明书占位）；**275 条候选**经合并后输出 36 条 ddi_catalog interacting_drugs + 6 条 administration_constraints 注射 PPI 条目。

> Coverage 详细数据：`tasks/ppi-ddi-distillation/scan_manifest.json`、`extracted_{A..E}.json`、`merged_assets_audit.json`、`ddi_catalog.final.json`、`administration_constraints.final.json` 已落盘，供药师二次核验。

## Phase 3 — Structured assets（已应用）

### `ddi_catalog.json`（runtime fallback + package source + compiled bundles 三处同步）

- `schema_version: clinical-ddi-catalog/v1`、`coverage_status: curated`、`source: distilled_from_18_bound_PPI_labels_and_guidelines_2026_05_27`
- `interacting_drugs[]` 从 12 条扩到 **36 条**（按 category 排序）：
  - **抗血小板/抗凝/抗心律失常**：warfarin (high)、clopidogrel (high)、cilostazol (medium)、quinidine (medium)
  - **抗真菌（pH 依赖吸收）**：ketoconazole (high)、itraconazole (high)、voriconazole (high)
  - **抗病毒（HIV 蛋白酶抑制剂 + RT 抑制剂）**：atazanavir (high)、nelfinavir (high)、**rilpivirine (critical)** ← 新增、saquinavir (medium)
  - **抗癫痫/CNS**：phenytoin (medium)、diazepam (medium)、midazolam (medium)、carbamazepine (medium)、citalopram (medium)、escitalopram (medium)、imipramine (medium)
  - **抗肿瘤/免疫抑制**：methotrexate (high, separate_administration)、capecitabine (medium)、tacrolimus (medium)、cyclosporine (medium)、mycophenolate_mofetil (medium)
  - **酪氨酸激酶抑制剂（pH 依赖）**：gefitinib (medium)、dasatinib (medium)、erlotinib (medium)
  - **强心苷/黄嘌呤/解热镇痛/大环内酯/草本/抗病毒/抗结核**：digoxin (high)、theophylline (medium)、caffeine (low)、acetaminophen (low)、clarithromycin (medium)、st_johns_wort (high)、ribavirin (medium)、rifampicin (high)
  - **退市/可按本院禁用**：cisapride (high, QT)、nifedipine (medium)
- 每条 entry 含 `drug`/`category`/`aliases`/`severity`/`mechanism`/`ppi_management`/`monitoring`/`source_refs[]`，aliases 已经过反向 sanity 过滤（不会混入其他药名或 PPI 名）。
- 每条 `source_refs[]` 至少 1 条，最多 8 条，每个 ref 含 `doc_id, doc_title, page_no, paragraph_id, section, source_chunk_id, quote_text, source_type`，`quote_hash` 由 `structured_asset_provenance.quote_hash` 在运行时计算。
- 共 **20 个旧/abstract-only source_refs 被替换**为来自 PPI 优化共识 表9 + 审方共识 表 + 各药说明书 DDI 段的具体陈述。

### `administration_constraints.json`

- `schema_version: clinical-administration-constraints/v1`、`coverage_status: kb_distilled_v1`、`source_skill_id: 59cbeef4-…b4ef4d16`
- `entries[]` 从 3 条扩到 **6 条**：
  - 注射用奥美拉唑钠 IV drip: NS 或 5% 葡萄糖、≥20 分钟、`forbid_other_diluents=true`、`forbid_co_administration=true`
  - 注射用兰索拉唑 IV drip: 仅 NS、≥30 分钟、`max_duration_days=7`、`requires_inline_filter_um=1.2`
  - 注射用泮托拉唑钠 IV drip: 仅 NS、15–60 分钟、`max_reconstituted_solution_hours=4`
  - 注射用雷贝拉唑钠 IV drip（新增）: 仅 NS、15–30 分钟、`max_reconstituted_solution_hours=2`、"最好单独使用、宜现配现用"
  - 注射用艾司奥美拉唑钠 IV drip（新增）: 仅 NS、10–30 分钟、`max_reconstituted_solution_hours=12`
  - 注射用艾普拉唑钠 IV drip（新增）: 仅 NS、≥30 分钟、`max_reconstituted_solution_hours=3`、`requires_filter=true`

> 备注：`forbid_other_diluents`、`forbid_co_administration`、`requires_inline_filter_um`、`requires_filter` 为新增声明性字段；运行时的 diluents allow-list 已经隐含 forbid-other-diluents，单独过滤器要求暂未机器化检查，药师审核仍需介入。

## Phase 4 — Rule engine integration（已应用，未新增 op）

- `ALLOWED_RULE_OPS` 不变（13 个 op），无新增 op。
- `ppi_high_risk_ddi_watchlist_v1.evaluation.conditions[0].args.interacting_drugs` 从 11 条扩到 **35 条**（保留 clopidogrel 由专用 `ppi_omeprazole_clopidogrel_ddi_v1` 处理，watchlist 不冗余）。
- `ppi_high_risk_ddi_watchlist_v1.watchlist` 同步扩到 35 条。
- 命中链路 `_condition_match → _matching_ddi_entries → _ddi_asset → matched_asset(source_refs=...) → evidence_candidates_from_matched_assets` 保持完整，新增药物自动获得 catalog severity/mechanism/management/monitoring。
- finding payload 字段 `matched_assets`/`expected_vs_actual`/`clinical_action`/`recommendation`/`_evidence_candidates`（含 `structured_asset_ref` + `quote_hash`）全部保留。

## Phase 5 — File sync + known_limits 更新

`scripts/poc/sync_ppi_clinical_dicts.py --apply` 维护 4 处同步：
1. `backend/app/skills_runtime/prescription_review_engine/data/clinical_dictionaries/{ddi_catalog,administration_constraints}.json`
2. `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/{ddi_catalog,administration_constraints}.json`
3. `backend/app/chart_platform/method_packages/ppi_table_batch_v1/compiled/{authoring_bundle,runtime_bundle}.json` 内的 `clinical_dictionaries` 切片
4. `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/rule_pack.json` + `compiled/compiled_dsl.json` 的 watchlist
5. `backend/app/chart_platform/method_packages/ppi_table_batch_v1/{checksums.json, skill.pkg.json[files], skill.pkg.json#package_hash}` — 复用 `portable_method_package_contract.compute_package_hash` / `build_checksums_manifest` 保证哈希算法与导入校验完全一致

`backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/known_limits.md` 已扩写：当前覆盖的 35 类 interacting drugs + 6 类 IV 注射 PPI 约束、声明性但暂未机器化的字段、未启用为规则的 candidate（如 PPI + 任意药物 IV bag 混合禁忌、儿童 IV 制剂操作）、PPI/PPI 子型在 NSAIDs/咖啡因/茶碱上的说明书冲突。

## Phase 6 — 测试结果

新增 `backend/tests/unit/test_ppi_ddi_compatibility_distillation.py`（17 条用例）：
1. `test_omeprazole_with_clopidogrel_triggers_high_dedicated_rule` — 命中专用 PPI-DDI-001 规则，clinical_action severity/mechanism/management/monitoring 齐全
2. `test_pantoprazole_with_warfarin_triggers_watchlist` — 含 INR 监测
3. `test_rabeprazole_with_digoxin_triggers_watchlist` — 暴露/毒性监测
4. `test_omeprazole_with_methotrexate_triggers_high_watchlist` — 高风险复核
5. `test_omeprazole_with_ketoconazole_or_itraconazole_triggers` — 酸依赖吸收
6. `test_unrelated_drug_does_not_trigger_ddi_watchlist` — 无关药物（二甲双胍）不误报
7. `test_esomeprazole_with_clarithromycin_triggers` — 新增药物覆盖
8. `test_omeprazole_with_voriconazole_triggers_high` — 新增药物覆盖
9. `test_omeprazole_with_rilpivirine_triggers_critical` — clinical_action severity = critical
10. `test_pantoprazole_with_tacrolimus_triggers_medium` — 新增免疫抑制剂
11. `test_lansoprazole_iv_drip_with_glucose_diluent_violates` — 注射 PPI 溶媒/疗程/滴注时间三重 violation
12. `test_pantoprazole_iv_drip_with_reconstitution_overrun_violates` — 复溶超时
13. `test_iv_admin_missing_fields_do_not_misfire` — 字段缺失不误判
14. `test_every_catalog_entry_has_source_refs` — 每条 catalog 至少 1 个 source_ref（含 doc/quote/source_type）
15. `test_clopidogrel_finding_emits_evidence_candidate_with_quote_hash_and_chunk_id` — finding 含 structured_asset_ref + quote_hash + source_chunk_id
16. `test_catalog_entry_with_missing_source_refs_is_rejected` — 缺 source_refs 的资产产生 0 个 evidence candidates（守护门）
17. `test_package_source_matches_runtime_fallback` — package source 与 runtime fallback 字典一致

### 已运行测试套件（含新+老）

| 测试套件 | 测试数 | 结果 |
| --- | --- | --- |
| test_prescription_review_engine_v0 | 35 | OK |
| test_ppi_table_batch_package_v2 | 6 | OK |
| test_external_prescription_review_adapter | 36 | OK |
| test_table_batch_workflow_topology | 25 | OK |
| test_portable_method_package_contract | 17 | OK |
| test_p0_p1_regressions | 13 | OK |
| test_ppi_rule_asset_bootstrap | 6 | OK |
| test_ppi_rule_dimensions | 13 | OK |
| test_ppi_ddi_compatibility_distillation (新增) | 17 | OK |
| **PPI 相关合计** | **149** | **全绿** |
| test_chart_qc_*（discover pattern） | 116 | OK（无回归） |
| test_review_*（discover pattern） | 80 | OK（1 skipped，无新增失败） |
| test_external_*（discover pattern） | 347 | 6 failures + 1 error，全部 pre-existing（已在干净 baseline 下复现验证），与本次变更无关 |

> 验证命令需在 worktree 内显式带 `PYTHONPATH=backend`，因为 `.venv` 的 editable install pth 指向原始主 worktree；这是 worktree-shared-venv 的本地约束，不是代码缺陷。

## 受益方

- **PPI 表格批量点评**：watchlist 从 11 → 35 个药物，每条命中通过 `clinical_action`/`expected_vs_actual` 直接展示 mechanism/management/monitoring + 真实证据段；6 个 PPI 子型 IV 配伍/复溶/滴注约束精确化。
- **PPI-Single 点评**：通过 `_overlay_ppi_single_package_asset` 自动继承新 catalog 和 administration_constraints；evidence 投影的 `doc_title / source_chunk_id / paragraph_id / quote_hash / structured_asset_ref` 全部跟随到 record_findings 输出。
- **PPI专项处方点评 0508**：未直接接触，复用同样的 `ddi_catalog` 字典文件，命中后自动获得新的 source_refs。
- **病历质控 / Chart QC / case_review_pdf**：完全独立，未触碰其代码与字典；测试套件验证无副作用。

## 不在范围（标 requires_pharmacist_review 或暂未启用）

- PPI + 任意药物 IV bag 共混禁忌（除溶媒 allow-list 之外）— Rx schema 暂无 co-mix 字段
- 儿童专用 IV 配制 / 终端过滤器执行性约束（要求药师审核）
- 非 clopidogrel watchlist 药物的 per-PPI 严重度区分（如奥美拉唑禁忌 vs 泮托拉唑慎用）— 当前由 catalog 通用 severity 承载
- 同一 PPI 不同规格/盐型说明书结论冲突（如奥美拉唑钠肠溶片 vs 奥美拉唑镁肠溶片对 caffeine/theophylline）— 资产采更谨慎结论，药师可按本院说明书停用
- aspirin + PPI / NSAID + PPI 作为 PPI 适应证（不是 DDI），不录入 catalog
- H2RA 替代决策（cimetidine/famotidine）— 不属于 PPI DDI 范围
- 阿莫西林 + PPI（Hp 根除组合方案，单独维护在 `hp_eradication_regimens.json`）

## P1 修复（2026-05-27 后续）

针对首轮 review 反馈的四个 P1 问题，按"目标药物级 → PPI-anchor + target-drug 关系级"重构：

### P1-1：per-PPI 证据不再 class-wide 广播

- `ddi_catalog.interacting_drugs[]` 每条新增 `anchor_ppis: ["奥美拉唑", ...]`（规范 PPI 名集合）与 `applies_class_wide: bool`。
- 抽取自药品说明书的证据（acetaminophen 兰索拉唑 only、caffeine 奥美拉唑 only、midazolam 艾普拉唑 only、rifampicin 奥美拉唑/兰索拉唑/艾司奥美拉唑 only、rilpivirine 奥美拉唑/兰索拉唑/雷贝拉唑 only 等）的 `applies_class_wide=false`。
- 抽取自 PPI 优化共识 / 临床应用 2020 §1.1.4 等 class-level 段（任一 candidate 的 `anchor_drug == null && anchor_class == "PPI"`）的 entry 设 `applies_class_wide=true`，沿用既有行为。
- `engine.py` 新增 `_entry_anchor_applies(entry, rx_ppi_canonicals)`：当 `applies_class_wide` 为 False 时，必须有 `entry.anchor_ppis ∩ rx_ppi_canonicals` 不为空才命中。`_matching_ddi_entries(...)` 接收 `rx_ppi_canonicals` 集合，`_condition_match` 与 `_condition_detail` 在调用前统一用 `_rx_canonical_ppi_names(prescriptions, ...)` 计算。
- 兜底：缺 anchor 元数据（旧 catalog 格式）时按 class-wide 处理，保持回退兼容。

### P1-2：DDI finding severity 取 matched asset 最大值

- `_clinical_action_from_assets(...)` 改为按 `_DDI_SEVERITY_RANK` 排序取 `max(severities)`，并附 `per_asset_severity: {asset_id: severity}` 便于审计。
- `_finding(...)` 检测 `rule.rule_group == "ddi_pair_hit"` 时，把 `risk_level/severity` 提升到 `max(rule severity, asset severity)`。watchlist 规则的 medium 不会再 clamp critical/high 资产。
- `record_findings_projection.py` 既有从 `finding.severity` 取值的路径自动获益，外部 record_findings 输出与 catalog asset severity 一致。

### P1-3：多 DDI 目标全部进入 actual / matched_assets / severity

- `_condition_match` 对 `ddi_pair_in_catalog` 改为：使用 `_matching_ddi_entries(... rx_ppi_canonicals=...)` 得到所有 anchor-applicable 目录条目，然后遍历所有处方匹配其 aliases，收集 `target_items`（去重，不再 `[:1]` 截断），并仍只保留首条 PPI 作 anchor。
- `_condition_detail` 对 DDI 把 `entries` 按 `_ddi_severity_rank` 排序后 `[:6]` 进 `matched_assets`，`expected.severity` 取最高，`actual.drug_pair` 形如 `奥美拉唑 + 华法林；奥美拉唑 + 利匹韦林`，`actual.ddi_targets[]` 暴露每条命中的 `drug/severity/anchor_ppis/applies_class_wide` 元数据。

### P1-4：DDI conclusion 优先使用 asset specifics

- `record_findings_projection._conclusion_text` 对两条 DDI rule 分支：先取 `clinical_action.management/mechanism/monitoring` 与 `clinical_action.severity`（来源于 catalog asset 文本），再回退 `_PPI_RULE_RECOMMENDATIONS_ZH[rule_id]`。
- conclusion 现在形如 `处方药物组合「奥美拉唑 + 利匹韦林」命中 PPI 相关相互作用（高危禁忌）；机制：…；建议处理：禁止与利匹韦林合用；监测：HIV 病毒载量。`，调用方能直接读出 severity label 与具体临床动作。
- `action_recommendation` 字段仍保留 rule-level 通用文案（保留既有 `test_ppi_projection_recommendations_match_builtin_yaml` 期望）。

### 测试增量

`backend/tests/unit/test_ppi_ddi_compatibility_distillation.py` 新增 8 条用例覆盖 P1-1 ~ P1-4：

- 负例：`test_pantoprazole_with_acetaminophen_does_not_misfire`、`test_rabeprazole_with_caffeine_does_not_misfire`、`test_pantoprazole_with_rifampicin_does_not_misfire`
- 正例：`test_omeprazole_with_rifampicin_triggers_high`（同时验证 finding.severity == "high"）、`test_class_wide_catalog_entry_triggers_regardless_of_ppi_subtype`（methotrexate）
- 多目标 + max severity：`test_omeprazole_with_warfarin_and_rilpivirine_promotes_to_critical`、`test_finding_severity_picks_up_critical_for_rilpivirine_alone`
- PPI-Single projection 具体性：`test_external_projection_rilpivirine_conclusion_includes_avoidance_wording`（断言含"禁止合用/禁用/避免合用"与"高危禁忌"标签）

`test_ppi_single_json_omeprazole_clopidogrel_ddi_conclusion_is_specific` 的 assertion 同步更新：保留 "PPI 相关相互作用 + 奥美拉唑 + 氯吡格雷 + CYP2C19 + 雷贝拉唑/泮托拉唑" 的具体性检查，把已过时的"请优先评估换用 CYP2C19"断言迁移到 action_recommendation（依旧保留 rule-level 文案）。

### 测试运行结果（P1 修复后）

| 套件 | 测试数 | 结果 |
| --- | --- | --- |
| test_ppi_ddi_compatibility_distillation（含 8 条 P1 新增） | 25 | OK |
| PPI 相关 9 个套件总计 | 157 | OK |
| test_chart_qc_*（discover） | 116 | OK（无回归） |
| test_review_*（discover） | 80 | OK（无回归） |

## 仍由药师审核（标 candidate / requires_review）

- 雷贝拉唑 + 含 Al/Mg 制酸剂：6–8% AUC 下降，临床意义有限，无明确管理建议（rabeprazole 说明书）
- 氯吡格雷说明书的 CYP2C19 活化机制段（未点名 PPI，需药师结合 PPI 优化共识/指导原则补判断）
- 部分 PPI 临床应用 2020 §1.1.4 列表型 DDI（13 条 requires_pharmacist_review，原文仅枚举 substrates 未给具体管理）
