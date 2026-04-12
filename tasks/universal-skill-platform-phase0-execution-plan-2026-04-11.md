# 通用 Skill 平台 vNext Phase 0 执行计划（2026-04-11）

## 1. 目的

这份文档不是总架构方案，而是对以下正式设计稿的执行拆解：

- [universal-skill-platform-vnext-design-revised-v2-2026-04-11.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/universal-skill-platform-vnext-design-revised-v2-2026-04-11.md)

它要解决的问题很明确：

1. Phase 0 到底做哪些事
2. 这些事的依赖顺序是什么
3. 每项工作的交付物是什么
4. 什么叫“Phase 0 通过”
5. 哪些问题必须在 Phase 0 内收敛，不能拖到 Phase 1 以后

本计划的核心原则只有一句话：

**Phase 0 的目标不是写代码，而是证明 V2 方案的 schema 和对象模型真的能表达一个真实脑卒中用药点评 Skill 的运行逻辑。**

如果证明不了，就不允许进入 Phase 1 的 DDL 与平台主实现。

---

## 2. Phase 0 的定位

### 2.1 为什么必须有 Phase 0

V2 方案已经通过结构性评审，但它仍然是设计。  
真正的风险不是“方向错了”，而是：

- schema 看起来完整，实际表达不了真实临床逻辑
- event_graph 一写就发现字段不够
- facts_contract 的 gating 一跑就发现 fallback 不够细
- pack_format 一做 detect 就发现 7 种格式并没有最小共同基

这些问题如果在 Phase 1 之后暴露，代价会显著升高，因为那时：

- DDL 已经写了
- API 已经对外了
- Studio 表单已经做了
- Runtime 已经开始依赖这些对象

所以 Phase 0 的职责是：

**在不写正式实现代码的前提下，把 schema 压到真实业务样本上，验证其可表达性、可比对性、可审计性。**

### 2.2 Phase 0 的边界

Phase 0 允许做：

- 手工 bundle 样板
- 手工 event_graph 样板
- 手工虚拟运行记录
- golden case seed 整理
- pack_format schema 草稿
- facts_contract gating 规则明确化
- 退出准则与 gate review

Phase 0 不做：

- 正式数据库 DDL
- 正式 runtime 实现
- 正式前端页面开发
- 正式 API 开发
- 正式 workflow / clinical engine 编码

---

## 3. Phase 0 总交付物

Phase 0 结束时必须同时具备以下 **6+1** 项交付物：

### 交付物 A：手工 `clinical_method_bundle` 样板

目标病种：

- 脑卒中用药点评

最低要求：

- 5-8 个 atomic checks
- 3 个 deterministic signals
- 2 个 hybrid signals
- 完整 `sampling_config`
- 完整 `evidence_policy`
- 完整 `facts_contract`

### 交付物 B：手工 `event_graph` 样板

至少基于 2 份真实病历，分别输出：

- `event_graph_case_a.json`
- `event_graph_case_b.json`

要求覆盖：

- medication start / stop / change
- adverse event
- diagnosis
- discharge
- 至少一个 regimen episode

### 交付物 C：Golden Case Seed

至少 3-5 份真实病历，并整理成：

- 输入材料
- atomic check 粒度的专家期望判定
- 专家依据
- 一致项 / 分歧项标记

### 交付物 D：7 种 `pack_format` 的最小 schema 草稿

每种格式都必须有：

- 最小 manifest 结构
- 必填文件清单
- 可选文件清单
- 一份手工样本

### 交付物 E：`facts_contract` gating 规则

必须形成正式规则，明确：

- publish-time schema validation
- runtime coverage gating
- 三档 fallback：
  - `block_skill`
  - `mark_affected_checks_insufficient`
  - `degrade_to_manual_review`

### 交付物 F：虚拟运行记录

这是 Phase 0 最重要的产物。

至少对 2 份真实病历各手工跑一遍六层真值流：

1. 手写 `patient_facts`
2. 手写 `event_graph`
3. 手写 deterministic signal 计算结果
4. 手写 hybrid signal 的三次模拟判读
5. 手写 claim candidates
6. 手写 adjudicated verified outputs

并与 golden answer 对照。

### 交付物 G：Phase 1 DDL 草稿与可实施性验证

必须形成：

- Phase 1 DDL 草稿
- schema 到数据库或序列化层的可实施性说明
- 需要保留到 Phase 1 处理的落库难点清单

---

## 4. Phase 0 工作流

## 4.1 工作流总顺序

建议顺序如下：

1. 先冻结目标病例与病种范围
2. 再写手工 bundle 样板
3. 再写 event_graph 样板
4. 再明确 facts_contract gating
5. 再整理 golden case seed
6. 再补齐 pack_format schema
7. 最后做虚拟运行记录与 gate review
8. Gate 通过后收敛 Phase 1 DDL 草稿与可实施性验证

原因：

- bundle 样板先定，才能知道需要哪些 signal
- signal 先定，才能知道 event_graph 需要承载哪些事件和关系
- facts gating 要建立在 bundle 需要哪些 facts 之上
- golden answer 要以 check 粒度回看 bundle 是否合理
- 虚拟运行记录是对前面所有工作的整体验证

## 4.2 七个工作包

### WP-1：目标病例与病种冻结

目标：

- 确定脑卒中用药点评作为唯一 Phase 0 样板方向
- 锁定宿主 Skill 的 `output_object_types = ["finding"]`
- 选择 2 份用于虚拟运行记录的病历
- 选择 3-5 份用于 golden seed 的病历

建议病例组合：

- 病例 A：典型脑卒中、治疗过程较规范、无明显并发症
- 病例 B：脑卒中合并消化道出血、多次停药或用药变更、出院计划不完整

交付物：

- `phase0-case-selection.md`

### WP-2：手工 `clinical_method_bundle` 样板

目标：

- 手工写出 bundle，而不是写代码

必须完成：

- atomic check 结构
- signal_defs
- sampling_config
- evidence_policy
- facts_contract
- report_template 最小骨架

交付物：

- `phase0-bundle-sample.json`

### WP-3：手工 `event_graph` 样板

目标：

- 基于 WP-2 的 signal 需求，手工构建 event_graph

必须完成：

- event schema
- episode schema
- event relationship
- event construction note

交付物：

- `phase0-event-graph-case-a.json`
- `phase0-event-graph-case-b.json`
- `phase0-event-graph-construction-note.md`

### WP-4：facts_contract gating 与 pack_format schema

目标：

- 补齐两个平台级结构空白

必须完成：

- facts_contract runtime gating 规则
- 7 种 pack_format 最小 schema
- 7 种格式的手工样本

交付物：

- `phase0-facts-contract-gating-spec.md`
- `phase0-pack-format-minimal-schema.md`
- `phase0-pack-format-samples/`

### WP-5：Golden Case Seed

目标：

- 建立最小但可评估的 golden seed

建议标注方式：

- 每份病历由 2 位专家独立标注
- 只把一致项作为 golden
- 分歧项标为“合理分歧”，不作为强制一致标准

交付物：

- `phase0-golden-cases/`

### WP-6：虚拟运行记录与 Gate Review

目标：

- 用 bundle + event_graph + gating + golden answer 证明方案可运行

建议执行方式：

- 至少由 2 个人独立手工跑一次同一份 bundle 和病历
- 第二执行人不得是 bundle 作者本人
- 两人结果进行对照

交付物：

- `phase0-virtual-run-case-a.md`
- `phase0-virtual-run-case-b.md`
- `phase0-gate-review.md`

### WP-7：Phase 1 DDL 草稿与可实施性验证

目标：

- 把已通过 Phase 0 的 schema 向真实数据库表达落一步
- 提前发现“纸面 schema 能写，DDL 落不下去”的问题

必须完成：

- `skills / skill_versions / skill_packages` 相关 canonical 字段草稿
- `clinical_method_bundle` 的落库策略草稿
- `event_graph / episodes` 的表结构或序列化策略草稿
- 需要 JSON 存储、子表拆分、或额外序列化策略的字段清单

交付物：

- `phase1-ddl-draft.md`
- `phase1-schema-feasibility-note.md`

---

## 5. Phase 0 中必须收敛的细节问题

这些问题不再视为“以后再说”，而必须在 Phase 0 过程中落答案：

### 5.1 `episode` 对象

必须明确：

- episode 是独立对象，不是 event 的别名
- 至少包含：
  - `episode_id`
  - `episode_type`
  - `start_event`
  - `end_event`
  - `members`
  - `interrupted_by`

### 5.2 medication event 的状态快照

medication event 不能只记录 `medication_id`，还必须允许包含：

- `generic_name`
- `dose`
- `frequency`
- `route`
- `state_at_event`

### 5.3 `timestamp_confidence`

必须至少锁定这 4 档：

- `exact`
- `day`
- `week`
- `relative`

### 5.4 `coverage` 度量语义

必须明确 coverage 的计算方式，例如：

- 非空比例
- 格式合法比例
- 数组元素层面的覆盖率

### 5.5 manifest 共同基结构

必须明确：

- common manifest base
- format-specific extensions

以便 Package Studio 与 detect/normalize 后续使用统一基结构。

---

## 6. 建议角色分工

即使项目由少数人推进，也建议在 Phase 0 里按角色分工思考，避免一个人既写 schema 又自己给自己验收。

### 6.1 架构负责人

负责：

- bundle schema
- event_graph schema
- facts_contract gating
- gate review 组织

### 6.2 临床评审人

负责：

- atomic check 合理性
- golden answer 标注
- 合理分歧识别

### 6.3 第二执行人

负责：

- 独立手工跑虚拟运行记录
- 检查 bundle 的 decision_rule 是否足够明确

约束：

- 第二执行人不得是 bundle 作者本人
- 第二执行人不要求必须是开发者，也可以是产品、QA、研究助理或新成员
- 第二执行的目标不是测试模型，而是验证 schema、decision_rule 和 gating 描述是否足够明确，能让未参与设计的人得出一致结论

如果项目人少，可以多人兼任，但**虚拟运行记录的第二次独立手工执行不能省**。

---

## 7. 时间建议

Phase 0 建议时长：

- `2-4 周`

建议节奏：

### 第 1 周

- 冻结病种与病例
- 写第一版 bundle 样板
- 写第一版 event schema

### 第 2 周

- 完成 event_graph 样板
- 完成 facts_contract gating
- 完成 pack_format schema 草稿

### 第 3 周

- 完成 golden seed
- 完成虚拟运行记录第一轮
- 收敛次要缺口

### 第 4 周（保留给 Gate Review 与 Phase 1 DDL 草稿）

- 第二执行人独立手工跑一次
- Gate Review
- 形成 Phase 1 DDL 草稿与可实施性验证结论

---

## 8. Gate Review 退出准则与失败预算

### 8.1 退出准则

Phase 0 只有在以下 5 条全部满足时才算通过：

### Gate 1：Schema 完备性

- 5-8 个 atomic check 全部能用当前 bundle schema 表达
- 不允许出现“为了这一个 check 临时加字段但没有结构归属”的黑洞字段

### Gate 2：Golden 符合率

- 虚拟运行记录与 golden answer 的一致率 `>= 85%`
- 只统计双专家一致项

### Gate 3：事件图可计算

- 至少 3 个 deterministic signal 能从 `event_graph` 用纯规则算出
- 不允许再次回查原始文本做核心时序判断

### Gate 4：Hybrid 可验证

- 至少 2 个 hybrid signal 完成 `n=3` 的手工模拟投票
- 并能产出明确 confidence bucket

### Gate 5：Fallback 被真实触发

- 至少 1 份病历在 `facts_contract` 上触发某一档 fallback
- 且产出行为符合预期

只有 5 条全部通过，才允许进入 Phase 1。

### 8.2 失败与重试预算

Gate Review 失败时，不允许无限迭代。

统一规则：

- 最多允许 `2` 轮修订迭代
- 每轮建议控制在 `3-5 天`
- 第 3 次 Gate Review 仍不通过，说明问题已经升级为 V2 主设计层面的结构问题

第 3 次仍不通过时，必须：

- 升级到 V2 主设计复审
- 暂停进入 Phase 1
- 禁止以“先实现再修 schema”的方式绕过 Gate

---

## 9. Gate Review 输出内容

最终 Gate Review 文档必须回答这 9 个问题：

1. bundle schema 是否足以表达目标病种
2. event_graph schema 是否足以支撑 signal 计算
3. facts_contract gating 是否足以覆盖缺失路径
4. 7 种 pack_format 是否都能被 detect
5. 虚拟运行记录是否对上 golden
6. 两位执行人手工跑的结果是否一致
7. 哪些字段是在执行过程中新增的，为什么新增
8. 是否准许启动 Phase 1 DDL
9. 这些 schema 是否已经能翻译为可实施的 DDL 或明确的序列化策略

---

## 10. Phase 0 通过后的直接动作

Phase 0 一旦通过，下一步不是立刻大规模编码，而是基于 WP-7 的草稿继续正式化：

1. 收敛 `Phase 1 DDL 草稿`
2. 写 `Phase 1 Package Pipeline 实施方案`
3. 写 `Phase 5 Clinical Engine 实施方案`

原因：

- 到了这一步，schema 已经过真实业务样板验证
- 这时再写 DDL 和 runtime 计划，返工成本最低

---

## 11. 最终结论

Phase 0 的意义不是“做点前期准备”，而是：

**把 V2 方案从文档逻辑，压到真实病历和真实判定逻辑上，验证它能否工作。**

只要 Phase 0 产物齐全，并通过 gate review，就说明：

- schema 不是纸上谈兵
- Clinical Engine V2 不是空中楼阁
- Package Pipeline 的 detect/normalize 有了真实锚点
- Phase 1 的 DDL 可以开始写

如果 Phase 0 过不了，也是一种成功，因为它会在最便宜的时候暴露问题，而不是把问题埋到 runtime 和数据库实现里。
