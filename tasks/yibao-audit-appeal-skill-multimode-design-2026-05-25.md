# 医保智能审核与申诉 Skill 多模式设计

> 日期：2026-05-25
> 状态：设计待评审（brainstorming 产出，未进入实现）
> 范围：将现有 `backend/app/data/skill_templates/yibao_appeal`（医保申诉）演进为「医保智能审核与申诉」多模式 skill，串联**患者就诊数据包**与**医保规则参考库**。

---

## 1. 背景与三份数据源

| 数据源 | 文件 | 内容 | 在本设计中的角色 |
|--------|------|------|-----------------|
| 患者就诊数据包 | `ENC-{OP\|IP}-*.sqlite` | 单患者单次就诊全量医疗数据：诊断/医嘱/检验/检查/费用/结算/病历/手术，每条带 `evidence_id` + 全文检索 | **结构化临床事实源 + 证据来源（首选）** |
| 病历 PDF | `*.pdf` / 已解析文本（可选） | 病历原文，经 OCR/解析为文本 | **文本临床事实源（无 sqlite 包时回落或补充）** |
| 医保规则参考库 | `rule_export.db` | `medical_item`(20163) / `medical_item_rule`(9771) / `drug_catalog`(14355) / `drug_rule`(3325)，含 violation_type / rule_content(限价等) / basis | **规则与政策依据来源**（随 skill 携带，只读参考资源） |
| 违规通知 | 文本/PDF（可选） | 医保认定的违规点 | **申诉/对账模式的输入** |

### 1.1 关键桥梁（已用真实数据验证）

```
患者 fee_item / order_item . mi_code(医保编码)
        │  JOIN（优先 region 371500，回落 000000）
        ▼
规则库 medical_item_rule . medical_item_code
        → violation_type / rule_content(含限价) / basis / violation_message
```

实测样本 `ENC-IP-ZY0010000016511`（右膝关节疼痛，住院 6 天，总费 25057.86）：

- `fee_item.mi_code` 去重 177 个 → 命中规则库项目目录 108 个 → 命中带规则项目 106 个；
- 该患者实际踩中多类规则：限定单价收费、超标准收费、过度检查、一天内重复收费、虚记收费。

### 1.2 分层实判可行性（已验证）

以「彩色多普勒超声检查（心脏）」`012302030020000` 为例：

- 规则 `rule_content` = "聊城市限价：240元/次"，`medical_item.level3_price` = 240.0（一致）；
- 患者 `fee_item.unit_price` = 240.0 → **正好等于限价，合规**，引擎应判 `compliant`，避免"有限价规则即可疑"的误报。

说明：限价类阈值齐全、可确定性计算；性别/年龄/单日频次同理。

---

## 2. 设计目标与决策（已确认）

| 维度 | 决策 |
|------|------|
| 场景 | 自查/预审 + 申诉 + 对账，**三模式共享一个引擎** |
| 引擎深度 | **分层**：阈值可得的确定性规则用 SQL 实判；需临床判断的只预警 + 给证据 |
| 运行方式 | **沙箱挂载 sqlite**，脚本 `ATTACH` 跨库匹配（自包含、离线、确定性） |
| 打包 | **演进现有 `yibao_appeal` skill 为多模式**，保留通知解析 |
| 兼容 | 现有 skill 为试点/未上线，**可重构**。临床事实**双源并列**：结构化源（`ENC-*.sqlite`）与文本源（病历 PDF→OCR→解析文本），有哪个用哪个，无 sqlite 包的医院仍可用 |
| 不变量 | 严守证据铁律：非 `insufficient_info` 结论必须 ≥1 条原文证据，excerpt 不得改写 |

### 实施分期（评审后收窄）

- **Phase 1 = 结构化自查 MVP**：仅 `self_audit` 模式、仅结构化源；**不删除** legacy 文本申诉脚本（保持现有链路可跑），新增脚本独立命名共存。
- **Phase 2** = 文本源适配 + 通知解析对接 + 申诉/对账模式 + 完整 mode contract。
- **Phase 3** = 药品规则。
- **部署单独成篇**：资源打包（rule_export.db 入 bundle）、发布版本、`runtime_status=ready`、外部 API 是否收 sqlite、真实 `/skill` 沙箱 smoke 走单独的部署 plan，不在功能 plan 内。

> **⚠️ 执行口径（覆盖下文通用设计）**：本文档 §3 模式触发、§4 组件表中标注的"替代 legacy 脚本"、§4.2 双源适配、§6 申诉/对账相关，均为**多模式通用愿景**。**Phase 1 只实现 `self_audit` + 结构化源子集**：新增独立命名脚本、**不替代/不删除任何 legacy 脚本**、不做文本源/申诉/对账。worker **以 `tasks/yibao-audit-appeal-skill-multimode-plan-2026-05-25.md` 为准**；下文凡描述文本源/申诉/对账/"替代 xxx"处一律视为 **[Phase 2]**。

### 非目标（YAGNI / 明确排除）

- 不重建全部 violation_type 的 DRL 判定逻辑（规则库无 DRL，只实判约 5 类）。
- 药品侧规则匹配（`drug_rule`）列为**二期**，一期只做医疗项目（占命中大头）。
- 不做跨就诊/跨患者批量分析，单包单次就诊为粒度。
- 不替代政策解释、编码归属、地方口径与最终申诉策略的人工复核。

---

## 3. 模式与触发

模式由输入自动判定，可被用户指令覆盖：

| 输入组合 | 模式 | 主输出 |
|----------|------|--------|
| 仅 `ENC-*.sqlite` | **自查/预审** | 风险清单（确定违规/疑似/需临床复核，按 violation_type 分组）+ 每项证据 + 申诉预案 |
| `ENC-*.sqlite` + 违规通知 | **申诉**（默认） | 7 节申诉依据报告，证据来自结构化 SQL + 规则库政策依据 |
| 同上，用户指定核对口径 | **对账** | 通知逐条 vs 病历事实差异表 + 反驳点 |

---

## 4. 组件设计（引擎七步）

所有脚本位于 `/skill/scripts/`，沙箱目录 `/input`（患者包+通知）、`/work`（中间产物）、`/output`（报告）。`rule_export.db` 作为 skill 携带的只读参考资源（如 `/skill/references/rule_export.db`）。

| 步 | 脚本 | 输入 → 输出 | 职责 | 状态 |
|----|------|-------------|------|------|
| ① | `resolve_context.py` | /input → `/work/audit_context.json` | 识别**临床证据源**（sqlite 结构化 / PDF 文本 / 两者）、ENC 包路径、`encounter_id`/`encounter_type`、患者 `age`/`gender`、地区（mi_code 推断或默认 371500）、模式判定（有无通知）、**能力标志**（见 §4.2） | **[Phase 2 替代 `scan_inputs.py`]**；Phase 1 为新增独立脚本，与 legacy 并存 |
| ② | `match_rules.py` ★ | context + 两库 → `/work/rule_matches.json` | **仅结构化源**：双只读连接跨库查询（非 ATTACH）；患者按 mi_code 去重后查 `medical_item_rule`，**规则适用性 = 市级(region) + 全国(000000) 并取**；项目价格目录 `medical_item` 因 `item_code` 非唯一须**确定性选取**（市级优先、再按稳定排序，不可 LIMIT 1 随机）；剔除 `surcharge_type=2` 加收项不参与频次/重复计数；产出候选(项目×规则×violation_type×basis)。文本源退化为按项目名模糊查（仅取 basis，不产确定性候选） | 全新核心 |
| ③ | `evaluate_deterministic.py` ★ | rule_matches + 患者 db → `/work/evaluations.json` | **仅结构化源**：对可算类型实判，标 `confirmed`/`compliant`/`needs_review`；临床类标 `needs_clinical_review` 不自动判（见 §5）。文本源下全部降级为 `needs_clinical_review` | 全新核心 |
| ④ | `collect_evidence.py` ★ | evaluations(+通知点) → `/work/evidence_candidates.json` | **双源适配**：结构化源走 `evidence_view`/结构化查询/`evidence_chunk`，excerpt 用 db 原文（含 `evidence_id` 与位置）；文本源走原 chunk 切块 + 关键词检索，excerpt 用 PDF 文本（含页/行位置） | **[Phase 2 替代 `index_case_text.py`+`search_evidence.py`]**；Phase 1 为新增独立脚本，与 legacy 并存 |
| ⑤ | `parse_notice.py` | 通知 → `/work/appeal_notice_points.json` | （申诉/对账）解析通知为争议点，并按 mi_code/项目名把通知点对到已命中规则与患者项目（对账基础） | 保留+增强 |
| ⑥ | 模型 | /work/* → `/output/audit_result.json` | 读引擎产物，定 `support_status`、推理、建议表述、人工复核标记；自查/申诉/对账三种 schema 复用同一骨架 | 保留（原 `appeal_basis.json` 概念扩展） |
| ⑦ | `validate_result.py` | audit_result + 源集 → `/work/validation.json` | 沿用 excerpt 逐字在原文可查（源集扩到患者 db 证据块 + rule_content + 通知）；**新增**确定性违规的数字主张须与 db 实际值一致 | 保留+增强（原 `validate_appeal_basis.py`） |
| ⑦+ | `assemble_report.py` | audit_result + validation → `/output/*.md` | 按模式装配报告；校验未过拒绝出报告 | 保留+模式化 |

`appeal_utils.py` 复用并新增：跨库 ATTACH 封装、地区回落、`rule_content` 限价/阈值解析、患者 demographics 读取、`mi_code` 规整。

### 4.2 双源适配与能力矩阵

引擎抽象出**临床证据源接口**，两个实现，`resolve_context` 探测后置能力标志：

| 实现 | 触发 | 取证方式 | 是否有 `mi_code` | 规则匹配 | 确定性实判 |
|------|------|----------|------------------|----------|------------|
| `StructuredSource` | 存在 `ENC-*.sqlite` | `evidence_view`/结构化查询/`evidence_chunk` | 有 | ✅ mi_code 精确匹配 | ✅ 全功能（§5） |
| `TextSource` | 仅有病历 PDF/文本 | chunk 切块 + 关键词检索 | 无 | ⚠️ 项目名模糊匹配，仅取 basis | ❌ 全部降级 needs_clinical_review |

**能力随源退化（如实告知用户）：**

- 两源都在 → 结构化为主，文本作补充证据源（补 db 未采集的内容）。
- 仅结构化 → 全功能（自查/申诉/对账 + 分层实判）。
- 仅文本 → **退化为通知驱动的申诉**：关键词取证 + 尽力而为的规则 basis 查找，无可靠确定性实判；自查/对账能力受限。报告须显式标注"基于文本源，未做编码级规则核验"。

### 4.3 数据流

```
ENC-*.sqlite ┐
违规通知(opt) ┼─► ①resolve_context ─► ②match_rules(ATTACH rule_export.db)
rule_export  ┘                              │
                                            ▼
                          ③evaluate_deterministic ──► ④collect_evidence
                                            │                  │
                          ⑤parse_notice(opt)┘                  ▼
                                            └──────► ⑥模型判读 ─► ⑦validate ─► assemble_report
```

---

## 5. 分层判定矩阵

| violation_type | 层 | 判定方法 | 阈值来源 |
|----------------|----|----------|----------|
| 医疗服务项目限定单价收费 | 实判 | 患者 `unit_price` > 限价 → confirmed；**同 code 多限价歧义→needs_review**（见 §10） | `rule_content`"限价N元" / `medical_item.levelX_price`（按院级） |
| 超标准收费 | **仅预警**（Phase 1） | rule_content 多为"每日最高收费不超过N元"等日累计/科室/加收语义，非单行单价 → `needs_clinical_review`（见 §10.3） | 待拆子类型 |
| 医疗服务项目限性别使用 | 实判 | `patient.gender` 不符 GENDER-F/M | ref 模板类型 |
| 医疗服务项目限儿童使用/专用/限年龄 | **仅预警**（Phase 1） | 真实阈值多为"仅适用于7周岁以下儿童""6岁以下"等（非统一18岁），可靠解析需 NLP/规则；Phase 1 → `needs_review`，不实判（见 §10.4） | rule_content "N周岁以下"（待解析） |
| 医疗服务项目限定频次-单日 | 实判 | 按天计数(剔除加收) > 阈值 | rule_content / ref 模板 |
| 一天内重复收费 | 实判 | 同 mi_code 当天计费 >1（剔除加收/退费） | 规则定义 |
| 过度检查 | **仅预警** | needs_clinical_review + 给证据（诊断/适应症/病程） | 需临床判断 |
| 虚记收费 | **仅预警** | needs_clinical_review（如有加收无基础项可辅助提示） | 需人工核 |
| 分解收费 / 限适应症 / 串换 | **仅预警** | needs_clinical_review + 给证据 | 需临床判断 |

注：实判类型最终也会经模型复核（结合患者特殊情况/禁忌等），实判结果作为强证据而非终判。**实判全部依赖结构化源（需 `mi_code` + 结构化字段）；文本源下本矩阵整体降级为"需临床复核"**（见 §4.2）。**`validate_result` 对所有 `confirmed` 类型（限价/重复/性别）独立复算；不可复算的类型（含已降级的年龄类）禁止 `confirmed`**（见 §10.2、§10.4）。

---

## 6. 证据铁律的保持

- 每个非 `insufficient_info` 结论 ≥1 条证据（沿用 `validate_*` 的 `evidence_required`）。
- excerpt 来源白名单：患者 db `evidence_chunk`/`clinical_note`/各业务表原文、**病历 PDF/已解析文本（文本源）**、规则库 `rule_content`/`basis`、违规通知原文。校验脚本逐字（去空格）比对，源集随实际启用的证据源动态构成。
- **证据绑定校验（非全局 blob 子串）**：每条证据的 `excerpt` 必须能在**其声明的 `evidence_id` 对应的 chunk_text**（或声明来源记录）中逐字命中，而非"存在于全库任意文本"。`evidence_id` 必须真实存在于患者 db。
- **确定性违规双重可溯 + 数字复算**：引规则（规则ID + violation_type + basis）+ 引数字事实；校验脚本须按 `evidence_id`/`rule_id` 从 db **重新计算** observed/threshold（单价/限价/计数），与结论中的数字一致才放行。
- `risk_for_appeal`（对申诉不利证据）仍要求有对应原文证据。

---

## 7. 风险与边界（如实记录）

1. **规则库无 DRL 判定逻辑**：`drl_file_path` 全空，实判逻辑在 `evaluate_deterministic.py` 内对约 5 类重建；其余类型透明标注为"疑似/需临床复核"。
2. **药品侧二期**：`drug_rule.drug_code` 带版本后缀且非医保码，与患者药品匹配难度高，一期不做。
3. **FTS 限制**：`evidence_chunk_fts` 为 unicode61 单字匹配，取证以结构化查询 + LIKE 为主，FTS 仅辅助。
4. **地区**：规则库仅含 371500（聊城）+ 000000（通用），地区为可配项，默认 371500。
5. **ref 模板规则**：多数规则 `ref_rule_id` 指向 region-0 基模板，但每行 `rule_content`/`violation_message`/`basis` 已填充，足够提供 basis 文本，无需 DRL 文件。
6. **加收项陷阱（fail-closed）**：`surcharge_type=2` 加收项不得作为主项参与频次/重复/住院天数计数。但实测同一 `item_code` 常**混合**加收/基础变体（1500+ 个码），而患者 `fee_item` 行无 `surcharge_type` 无法区分具体行。因此采取保守口径：**只要该 `item_code` 有任一 `surcharge_type=2` 变体，重复/频次类即降级 `needs_review`**（不输出 confirmed/compliant），且 `evaluate` 与 `validate_result` **双层一致执行**（validate 复算时 `2 in surcharge_types(mi)` 直接拒绝 confirmed，error `surcharge_present_needs_review`）。见 §10.7。
7. **文本源能力退化**：纯 PDF/文本源无 `mi_code`，规则匹配只能按项目名模糊匹配（低可靠），确定性实判不可用，整体退化为通知驱动的关键词取证申诉。报告须标注证据源类型与"未做编码级核验"。证据源选择优先级：结构化优先，文本回落/补充（见 §4.2）。
8. **`medical_item.item_code` 非唯一**（实测 2099 个重复码）：跨库 JOIN 会**翻倍放大计数**（如 daily-count 误算），价格目录选取不可 `LIMIT 1`。计数一律在患者 db 内单表完成（不 JOIN 规则库），价格目录按确定性规则选取并处理多价格变体。
9. **频次语义须明确**：`一天内重复收费`/`单日频次` 的"次数"定义为**当日去退费的收费行数**（`fee_item` `COUNT(*)`，`refund_flag=0`，剔除 `surcharge_type=2`），不是 `quantity` 之和、不是执行次数。实测样本 `120300001` 在 `2026-03-31` 行数=24（此前误报 48 系 JOIN 翻倍）。
10. **PHI 与打包**：真实 `docs/yibao/*.sqlite` 含患者数据**不得提交进仓**；测试用脱敏小 fixture（见 §8）。`rule_export.db`（25MB）入 bundle 与发布走单独部署 plan。

---

## 8. 验收标准（遵循项目"两层验收 + 不用手控样本"原则）

- **解析/产品层（工程可验收）**：
  - 给定真实 ENC 包，`match_rules` 命中率、`evaluate_deterministic` 对限价类的判定与人工核对一致；
  - 量化指标：限价类实判准确率、证据 excerpt 100% 可在源中逐字命中、校验脚本对人造错误结论能拦截；
  - **主测试数据 = 脱敏小 fixture**（可提交）：用脚本按**最小兼容 schema**（仅建 Phase 1 脚本实际查询的表，列名与真实包一致；不复刻 order_item/evidence_view 等未用表）构造一份小型 ENC sqlite + 裁剪版规则子集，刻意覆盖 合规/超限/性别不符/同日重复/需临床复核/同项目兄弟阈值 各案例，断言完全可控且无 PHI。
  - **真实数据 sanity（可选、本地、缺则跳过）**：另有一个指向本地 `docs/yibao/`（不提交）的集成测试，文件缺失时 `skipTest`，用于对真实就诊包做量化校验（如彩超 240=240 合规、`120300001` 当日行数 24）。
- **临床合理性层（待临床/业务专家）**：
  - "需临床复核"类的证据组织是否到位、申诉论证是否站得住——留空不阻塞 land，由临床方标注金标集后补。

---

## 9. 待确认 / 开放项

1. 自查模式报告与申诉报告的结构差异程度（共用骨架 vs 各自模板）——倾向共用骨架。
2. `audit_result.json` 是否统一一种 schema 承载三模式，还是按模式分文件——倾向统一 schema + mode 字段。
3. 地区默认值与多地区扩展时机。
4. 规则库随 skill 携带的体积（25MB）在沙箱分发的可接受性 → **移交单独部署 plan 评估**（含资源打包、bundle snapshot、发布版本、runtime_status、外部 API 是否收 sqlite、真实 `/skill` 沙箱 smoke）。

---

## 10. 规则适用性 contract（评审后新增，Phase 1 确定性判定的硬约束）

实测：规则库里 **431** 组 `(medical_item_code, violation_type)` 有多条 active 规则，其中限价类 **226** 个 code 有多条（阈值可能不同，如 `250302001i` 4元 vs 8.4元）。因此确定性判定必须遵守：

1. **同一 `(mi_code, violation_type)` 多条规则时**：
   - 若该类型阈值（如限价）**唯一**（所有规则同值）→ 正常实判，`rule_id` 取其一（同值，不影响数值结论）。
   - 若阈值**不唯一/歧义**（多价格变体、院内对码不同）→ **降级 `needs_review`，禁止输出 `confirmed`/`compliant`**，detail 标注"多价格变体歧义，需人工核对具体收费项"。Phase 1.1 可引入院内 `item_code` 变体精确匹配后再恢复实判。
2. **`validate_result` 二次防线**：模型输出的 `confirmed_violation` 必须带精确 `rule_id`，validate 用该 rule 复算；仅 `医疗服务项目限定单价收费`/`一天内重复收费`/`限性别`/`限年龄` 这些**可独立复算**的类型允许 `confirmed`，其余 `confirmed` 一律拒绝（`confirmed_not_recomputable`）。
3. **`超标准收费` 不是单价语义**：实测 rule_content 多为"每日最高收费不超过 N 元"（日累计上限）、科室限制、加收规则等。Phase 1 **不**将其纳入确定性实判，统一 `needs_clinical_review`；拆出 daily-cap / 科室 / 加收 子类型后于后续阶段逐类加回。
4. **`限儿童/限年龄` 阈值不统一**：真实 rule_content 多为"仅适用于7周岁以下儿童""6岁以下"等，无统一 18 岁阈值。Phase 1 **不硬编码 18、不实判**，统一 `needs_review`；后续阶段解析 "N周岁以下" 阈值并补测试矩阵后再恢复实判。仅 `限性别`（男/女二值，可靠）保留确定性。
5. **限价仅取显式"限价N元"**：确定性限价**只采纳 `rule_content` 显式"限价N元"**的规则；无显式限价（依赖 level3_price 回落、或复杂扩展价格规则）→ `needs_review`，不实判。
6. **validate 与 evaluate 同等 fail-closed**：对同一 `(mi_code, violation_type)` 多阈值/无显式限价的情形，`validate_result` 也必须拒绝 `confirmed`（不能因模型挑选某条兄弟规则而绕过 evaluate 的降级）。
7. **加收变体保守降级（重复/频次）**：`rule_db.surcharge_types(mi_code)` 返回该码全部有效变体的 `surcharge_type` 集合。`evaluate._eval_repeat` 与 `validate_result._recompute`（重复/频次分支）一致：`2 ∈ 集合` → evaluate 降级 `needs_review`、validate 拒绝 `confirmed`（`surcharge_present_needs_review`）。这比"仅排除纯加收项"更保守（混合变体无法从费用行区分基础/加收），后续阶段引入院内 `item_code` 行级判定后可细化为"纯加收=compliant、混合=needs_review"。
