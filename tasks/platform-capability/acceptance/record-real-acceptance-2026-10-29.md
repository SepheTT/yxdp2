# 病历能力增量重新取证（2026-10-29）

**NOT READY；READY 6/8，NOT READY 2/8。** 当前SHA `c666ecbc803a7d032949518d4e6c66991e1ac632`。真实重放发现回归，不满足无实质影响的续签前提；正式登记保持原字节，stale不能归零。各项READY仅指该能力已核的平台输入、材料、来源、算术或原文合同，不批准临床判断。

## 每项结论

| binding | 结论 | 依据 |
|---|---|---|
| `input.encounter:authoring` | READY | 9/9份报告宿主绑定一致，5份success/completed。 |
| `input.list<encounter>:workflow_v2` | NOT READY | 两轮各一例partial；均出现已交付整节依据误拒绝，没有同轮两个有效子项均completed的成功。 |
| `material.compute.medication_math:material_plan` | READY | 预取8项computed回源/独立复算通过；动态选入3条、最终保留3条，payload匹配实际交付。 |
| `material.record.basics:material_plan` | READY | 首包4/4，pending=0，原版报告completed。 |
| `material.record.diagnoses:material_plan` | READY | 首包7/7，pending=0，原版报告completed。 |
| `material.record.medications:material_plan` | READY | 1份29项台账complete，缺失/多余/重复及行/维度not_checked均0。 |
| `template.check_one_record:v1:general_record_check` | NOT READY | 精确模板4例完整成功；但同模板两次误拒绝已交付整节依据，存在已证实正确性回归，不能续签。 |
| `tool.patient_record_read_original:deep_agent` | READY | 4例完整成功，均有成功原文读取和核实引用。 |

## 阻断回归与因果链

P1，直接阻断本次续签。#1223（76021775c）在deep_agent_tool_runtime_service.py:2505给search-only版本扩展read_skill_kb_section；:2659按该通道生成宿主receipt。旧RecordSkillInput/skill_loop_v1的HostReceiptRegistry.windowed_delivery=False，而patient_record_result_contract.py:287的_REFERENCE_CHANNELS未包含该通道，:309-312即使receipt存在、同run、同registry也会拒绝。
真实运行4bcc109c-ae37-40a5-a6e6-4c64e966d604与27b98fa4-ecdc-47d7-a724-5b2e3f1c4110均有basis_not_returned_this_run；被拒问题的依据已在material_supplement_delivery出现。第二轮被拒问题唯一依据的首次实际交付工具就是read_skill_kb_section。source_ref仅落hash，最终原始模型引用、拒绝路径和交付来源在内存交叉核对，见section-basis-diagnosis.json。
section-basis-contract-proof.py使用生产HostReceiptRegistry与_basis_ref做同输入合成对照，仅更换channel：search_skill_kb通过，read_skill_kb_section被拒。该对照无模型/配置文件/数据库写入，证明通道拒绝原因；不冒充真实验收。第一轮另有未声明占位符，第二轮的唯一依据误拒绝独立复现，不能全归因于模型。
已确认确定性通道不一致，停止第三轮批量重试。最小后续方向：在另行授权的修复中，使旧病历轨整节来源登记、实际交付与依据校验使用一致的通道合同，并保留未交付/跨run引用拒绝；修复后原输入重放。本轮禁止修改生产逻辑，因此只保存阻断证据。
现有单测通过没有覆盖这个旧病历轨组合；真实失败和生产校验器对照优先于单测通过结论。

## 差异与增量方法

对照上次验收代码 `44a22bee11078261e54d1e3e3241d7ed5d7f8bd6` 至 `c666ecbc803a7d032949518d4e6c66991e1ac632`：完整29项指纹依赖中3项变化，分别为tool_runtime/registry.py、document_section_organize.py、user_table_review.py。#1207首父到61420beaa1bfc95d3bd2af370c539441371b921c已修改registry和user_table_review，首次触发8项共同指纹失效；后续文档蒸馏表格状态检查又改变指纹。change-impact.json保存逐依赖Git对象和hash对照。
#1207确实修改共享运行路径，但当前冻结资产经生产declaration验证均无decision声明，评分分支未激活，未调用submit_decision_inputs、未产出decision。user_table_review属于表格批量，document_section_organize属于文档蒸馏输入，本次病历路径不走。核心病历材料/计算/引用owner未变，owner-hashes.json分列变化与未变owner。
#1223是当前真实可达的变化，本轮实际调用read_skill_kb_section共9次；普通技能重复收尾分支要求无record_input且非病历绑定，不适用于这些运行。不能只按无影响刷新hash。
沿用[上轮报告](record-real-acceptance-2026-10-28b.md)及.evidence脚本，原四例、冻结资产和请求不变：三项正式批量、粘连时刻算术、原版预览、29项用药材料和8项预取计算。至少一个当前完整成功；精确模板/原文工具各至少三个success/completed且证据通过。当前成功不复用历史计数；所有尝试保留，partial不计完整成功。
Now：当前证据、回归定位、单测和原脚本复检。Later：另行授权修复后复验及续签；临床药师复核和未命中分支。Not needed：本轮生产修复、资产变更、部署或大规模基准。已读AGENTS、开发指南、技能创建协议、能力来源索引和目录验收协议；本次不创建/迁移/改接线skill，新增接线确认N/A。开发指南所链goal-2026-10-16.md不存在，以现行AGENTS及实际owner为准。

## 代码、服务与模型归属

分支chore/capability-reproof-c666，初始干净；工作区和主检出HEAD均为c666ecbc803a7d032949518d4e6c66991e1ac632。104个依赖/额外运行文件的工作区、主检出、目标Git对象字节一致；前后目录、依赖、冻结资产状态/snapshot_digest和监听PID/cwd一致。进程启动时间查询被环境拒绝，无法独立确认所有已载入模块版本；目录hash与当前实际行为另作外部关联，无逐调用目录hash。未重启或部署。
catalog_revision=`a839781441319c536ebe9ba1f7257283e46406ea62e473ffdcf03f37f1a8a6e8`；dependencies_hash=`e0bf3207f568ed28108532cd0e82d599a62449033e4d94713998090ac0eff377`。PG取证窗口：2026-10-29 23:24:54.268886+08:00 至 2026-10-29 23:37:36.013822+08:00。
显式run_id模型HTTP尝试共84次，全部平台路由qwen3.8-27b。禁用模型/端点、非Qwen、缺原始端点审计均0，未改路由。
取证进程env -i并清空继承环境；敏感文件、外网、工作区外写入门禁开启。仅访问127.0.0.1:8000及指定PG，所有取证SQL先SET TRANSACTION READ ONLY；API复用已有本机调试身份，不读取令牌。只正常运行及派生审计写库，不修改病历/资料/技能/版本。原文、真实病历ID、引用内容只在内存核验，落盘白名单摘要/hash。

## 数据集与冻结资产

dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`，原四例版本/file hash和摘要重算一致。完整身份从原仓库外数据集在内存读取，仅落版本前8位。

| 版本前缀 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

沿用原版ff216cd0…/d204445a…（archived，管理员preview）、预取2b37e769…/fe86e2d3…（未发布preview）、原文/算术2b37e769…/43a8eb7b…（正式）、批量子项e6464651…/ae9587b5…和壳26048a75…/68076410…（正式）。状态和snapshot_digest前后及上轮一致，不恢复归档、不发布或新增资产。inventory保存source_run_id、请求SHA256、尝试序号和当前SHA。

## 每次真实运行

| run_id | 用途/尝试 | 版本前缀 | 状态/完成度 | 引用通过 |
|---|---|---|---|---|
| `bfa2cc8a-83fa-45ce-8c01-7a0572959baa` | 正式批量-975afb2d-不存在-4459ee6d / 1 | — | success/父运行 | N/A |
| `c0998122-61dd-4ffe-814c-ce09e3e99049` | 批量子项 / 1 | 975afb2d | success/completed | 8/8 |
| `4bcc109c-ae37-40a5-a6e6-4c64e966d604` | 批量子项 / 1 | 4459ee6d | success/partial | 6/6 |
| `ff1b8e9e-aea9-4d70-aae2-5e0433c38cdb` | 正式批量-975afb2d-不存在-4459ee6d / 2 | — | success/父运行 | N/A |
| `ed78297a-593d-4f61-9047-41c22f31bde6` | 批量子项 / 2 | 975afb2d | success/completed | 6/6 |
| `27b98fa4-ecdc-47d7-a724-5b2e3f1c4110` | 批量子项 / 2 | 4459ee6d | success/partial | 6/6 |
| `02d8d39e-7bd7-4e80-9081-ec23fcbb69bd` | 粘连日期时刻-单元定位-7e68b798 / 1 | 7e68b798 | success/completed | 4/4 |
| `b8c65be4-59be-45af-99c8-1ce0a2684c48` | 原版单跑-4459ee6d / 1 | 4459ee6d | success/completed | 8/8 |
| `49d97c8f-1e86-46e6-bf08-f88511a81c96` | 用药材料补证-29项 / 1 | 7e68b798 | success/partial | N/A |
| `937cd530-d32d-4d6d-b2d9-bd9b02cf9151` | 材料计算-ddacf3e9 / 1 | ddacf3e9 | success/partial | 14/14 |
| `b0d2af16-7cd9-4252-b240-1bc71cb83883` | 用药材料补证-29项 / 2 | 7e68b798 | success/completed | 2/2 |

合计11运行/9报告，完成度{"completed": 5, "partial": 4}。父success不抵消子项partial/failed。批量原三项顺序/绑定均3/3，不存在项failed/workflow_batch_record_unavailable且无子运行。

## 计算、来源、材料和失败语义

病历引用54/54、保留依据12/12核验通过：同记录/同run、逐字、实际交付范围及citation_eligible。此处只统计最终保留依据，不能掩盖前述被误拒绝的引用。22/22材料块expected=delivered+pending，所有GET前后报告hash不变。
预取computed=8，回源核字面、单位、体重/频次并独立复算。动态computed=6，missing=0；模型选入3，最终保留3，未选入3，选入状态未知0。payload同时匹配tool_return与actual-send；来源范围来自宿主，datetime/Decimal独立复算。computed不等于模型选入或报告保留。
general_input及material/kb/context/contract字段11/11与上次相等，整快照一致11/11。预取双hash和去跨run fact_ids的确定性结果相同；真实首包区间/页码/原文hash9/9一致，全部当前实际交付区间回源有效。
冻结路径为RecordSkillInput/skill_loop_v1或run_record_agent预取轨，未走bound_document/DocumentDelivery，其actually_sent快照N/A；不能冒用material事件。未变DocumentDelivery owner的7组合成交付差分均一致，不计真实成功。上下文3组/QFO合同2组在同一真实只读快照比较一致，只剥离FOR SHARE，不证明锁、并发、真实全局策略或普通聊天回答。
record_finding调用35，拒绝4：{"finding_source_quote_required": 1, "finding_not_searched": 2, "finding_quote_not_literal": 1}。coverage_incomplete缺reasons共6条，按实保留为限制；29项台账complete不等于290个临床维度全部判断通过，not_applicable仍是模型范围判断。partial及not_checked原因见partial-diagnosis.json。

## 单测与登记复检

单测与真实运行分开。12模块原样输出见unit-tests.log，跳过项为历史病历录制包缺失，不计通过。首次测试驱动在套件加载前被敏感文件门禁拒绝，0项执行；随后只在测试进程设置合成JWT值，未读取真实密钥，未改生产配置。最终结果：

```text

----------------------------------------------------------------------
Ran 229 tests in 8.501s

OK (skipped=1)
```

用户指定stale_acceptance.py在工作区配置隔离后原样执行，exit=0；前后stale均为8项，与指定8项一致，绑定hash均匹配真实API。检查器正常执行，但未达到stale=0；不能将exit=0表述为验收通过。原输出见stale-after.json.raw_stdout。

runtime_capability_acceptance.json保持与c666ecbc8 Git对象字节一致。真实回归未解决，不将旧审批迁移到当前SHA；用户指定approved_by标签须在通过后沿用，本轮不填写新审批。

只新增本报告/.evidence；正式登记、生产逻辑、主检出和frontend/node_modules未改。不提交、不推送、不部署。少量成功不证明稳定成功率；未验前端、发布/激活、临床适用性、性能、锁并发及未命中分支。

verdict: NOT READY；READY 6/8，NOT READY 2/8
