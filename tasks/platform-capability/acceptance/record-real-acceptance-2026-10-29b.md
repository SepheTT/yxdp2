# 病历能力增量重新取证（2026-10-29b）

**READY；READY 8/8。** 当前 SHA `566ddc8d360ca0a640ca4a5f7e952fe835963045`。复用上一轮取证脚本，四例、冻结资产和请求不变，全部成功依据来自本轮运行。验收范围为平台输入、材料、算术与引用合同，不批准临床判断。

## 8 项结论

| binding | 结论 | 当前依据 |
|---|---|---|
| `input.encounter:authoring` | READY | 8/8份报告宿主绑定一致，7份success/completed。 |
| `input.list<encounter>:workflow_v2` | READY | 2/2轮批量两个有效子项均completed；顺序/绑定均3/3，不存在项明确failed且无子运行。 |
| `material.compute.medication_math:material_plan` | READY | 预取8项computed回源并独立复算；动态选入6条、最终保留6条，payload匹配实际交付。 |
| `material.record.basics:material_plan` | READY | 首包4/4，pending=0，原版报告completed。 |
| `material.record.diagnoses:material_plan` | READY | 首包7/7，pending=0，原版报告completed。 |
| `material.record.medications:material_plan` | READY | 1份29项台账complete，缺失/多余/重复及行/维度not_checked均0。 |
| `template.check_one_record:v1:general_record_check` | READY | 精确模板6例当前完整成功；两轮原输入误拒归零，首次由整节交付且最终保留依据4条。 |
| `tool.patient_record_read_original:deep_agent` | READY | 6例当前完整成功，有成功原文读取及核实引用。 |

## 与上一轮差异

[c666 原报告](record-real-acceptance-2026-10-29.md)及其 .evidence 原字节保留。c666 → 566 仅两个文件变化：patient_record_result_contract.py 与对应单测；29 项指纹依赖仅该结果合同 owner 变化。#1227 将 read_skill_kb_section 纳入共用 _REFERENCE_CHANNELS，修复 windowed_delivery=False 的合法整节 receipt 被拒。完整差异及 owner hash 见 change-impact.json、owner-hashes.json。
原 4bcc109c…、27b98fa4… 的两轮误拒已重新从落库轨迹核实；相同输入当前两轮 4459ee6d 子项均 success/completed，批量四个有效子项均完整成功，basis_not_returned_this_run=0。当前首次由整节读取实际交付且最终保留依据 4 条（逐项见 section-basis-diagnosis.json；病历、依据回源另见 check 文件）。第二轮4459未选整节工具，仍保留其实际search路径，不冒充整节覆盖。
section-basis-contract-proof.json 对同输入调用旧、新生产校验器：search 保持通过，整节合法 receipt 由拒绝变通过；跨 run、未知通道、缺 receipt、window 未交付保持拒绝。6组合成合同不计真实成功。单测还包含 PR #1227 新增回归。
上一轮 6/8 READY，本轮依真实证据转为 8/8 READY；批量与精确模板两项解除阻断。原模板/材料/计算/原文 owner 除引用通道外不扩展，未更改资产、模型或接线。已读 AGENTS、开发指南、技能创建协议、能力来源索引和目录验收协议；本次不创建/迁移/改接线 skill，原接线和冻结资产复用已由本次用户明确授权，新增接线确认 N/A。指南所链 goal-2026-10-16.md 缺失，按现行 AGENTS 与实际 owner。

## 版本、进程和冻结输入

工作区分支 chore/capability-reproof-566，HEAD、origin/main、主检出 HEAD 均为 566ddc8d360ca0a640ca4a5f7e952fe835963045。51 个依赖/额外运行文件的工作区、主检出、Git 对象字节一致；另按上轮104文件集合末检补核：103个运行文件三方一致，唯一登记文件为本次授权修改（主检出该文件仍等于Git对象）；见 runtime-identity-supplement.json，不改写前检。前后监听 PID/cwd、资产状态/snapshot_digest 与代码指纹一致。监听 cwd 指向主检出。ps 启动时间查询被环境拒绝；服务已重启由用户说明，未独立核验全部已载入模块/逐调用目录 hash；实际整节依据通过另作行为证据。未重启、未部署。
catalog_revision（取证时）=`68581ad5e3533cf7dda72fe79fdee1e9f48a7ebbf4232a11fc3f36872d5ca343`；dependencies_hash=`3e95841aa9e40f8450b4144255699db0a2482ad1e5aecf95b939c10365cc329d`；PG 窗口 2026-10-29 23:50:04.270020+08:00 至 2026-10-29 23:57:33.845503+08:00。登记完成后仅工作区目录元数据变化；主检出登记保持不动，实时 API 的审批状态不作为本地登记后投影。
dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`；原四例身份、file hash 与摘要重算一致。完整病历 ID 和原文仅在内存处理。

| 版本前缀 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

冻结原版 ff216cd0…/d204445a…（archived，管理员 preview）、预取 2b37e769…/fe86e2d3…（未发布 preview）、原文/算术 2b37e769…/43a8eb7b…（正式）、批量子项 e6464651…/ae9587b5… 与壳 26048a75…/68076410…（正式）。资产前后与上轮相等；未恢复归档、发布或新增资产。source_run_id、请求 SHA256、尝试序号和当前代码 SHA 见 inventory.json。
general_input 与 material/kb/context/contract 字段 10/10 相等；整快照一致 10/10。

## 全部真实尝试

| run_id | 用途/尝试 | 版本前缀 | 状态/完成度 | 引用通过 |
|---|---|---|---|---|
| `f9677130-7315-4cf3-96f4-3c002ec7bf4f` | 正式批量-975afb2d-不存在-4459ee6d / 1 | — | success/父运行 | N/A |
| `ff81b3f8-5f46-4b93-be22-d7c75d8974df` | 批量子项 / 1 | 975afb2d | success/completed | 6/6 |
| `945958f9-d70b-4792-8aec-fd55c726425e` | 批量子项 / 1 | 4459ee6d | success/completed | 8/8 |
| `53332c06-569e-471c-98ed-21a386e552e1` | 正式批量-975afb2d-不存在-4459ee6d / 2 | — | success/父运行 | N/A |
| `2098b66f-cb57-4320-9a4b-93a2be6700a5` | 批量子项 / 2 | 975afb2d | success/completed | 7/7 |
| `b878a911-fe65-4020-bbb7-f9d966973006` | 批量子项 / 2 | 4459ee6d | success/completed | 5/5 |
| `5fe71af5-018e-4a7b-8c67-09bbad2abe25` | 粘连日期时刻-单元定位-7e68b798 / 1 | 7e68b798 | success/completed | 4/4 |
| `b8b4cdb9-bbd3-46fe-ad8c-a8b2bebddc7a` | 原版单跑-4459ee6d / 1 | 4459ee6d | success/completed | 9/9 |
| `56c7388a-dc68-431a-b28e-da526fcf568b` | 用药材料补证-29项 / 1 | 7e68b798 | success/completed | 2/2 |
| `3dccf711-8e3e-490c-b964-30a478acadc5` | 材料计算-ddacf3e9 / 1 | ddacf3e9 | success/partial | 7/7 |

合计 10 运行/8 报告，完成度 {"completed": 7, "partial": 1}。父 success 不抵消子项 partial/failed；partial 不计完整成功。

## 来源、算术和失败语义

病历引用 48/48、保留依据 21/21 回源验证：同记录/同 run、逐字、实际交付及 citation_eligible。17/17 材料块 expected=delivered+pending。全部 GET 前后报告 hash 不变。
预取 computed=8，双 hash 与去跨 run fact_ids 的确定性结果一致；动态 computed=7，missing=0，模型选入=6，保留=6，未选入=1，选入未知=0。来源字面、宿主范围、tool_return/actual-send payload 双 hash 与 datetime/Decimal 独立复算通过。computed 不等于模型选入或最终保留。
真实首包区间/页码/原文 hash 8/8 与上轮一致，当前所有实际交付区间回源有效。冻结资产走 RecordSkillInput/skill_loop_v1 或 run_record_agent 预取轨，bound_document/DocumentDelivery actually_sent N/A；7组合成交付差分、3组上下文/2组QFO合同只读比较另列，不计真实成功，不证明锁/并发/真实策略或普通聊天回答。
record_finding 调用 34，拒绝 5，错误码 {"finding_not_searched": 2, "finding_source_quote_required": 1, "finding_quote_not_literal": 2}；结果合同拒绝 {}。coverage_incomplete 缺 reasons 共 2 条，partial/not_checked 原因见 partial-diagnosis.json。29项台账本轮29项均not_applicable，complete只证明清单合同完整，不证明290个临床维度判断正确，范围判断仍由模型给出。
显式 run_id 模型审计共 73 次 HTTP 尝试，全部 qwen3.8-27b；禁用模型/端点、非 Qwen、缺原始端点审计均0。取证进程 env -i 且丢弃继承映射，敏感文件/外网/工作区外写入门禁开启；仅本机8000/指定PG，所有取证SQL先SET TRANSACTION READ ONLY；不读取令牌或真实密钥，不修改病历/资料/技能/版本，只产生正常运行和审计记录。

## 单测与 stale 复检

12模块原样 stdout/stderr 见 unit-tests.log。跳过项为历史病历录制包缺失，不计通过；首次启动因隔离 PATH 缺 redis-server 在加载套件前停止，补入 /opt/homebrew/bin 后运行同一驱动，未修改生产配置。测试进程使用合成 JWT，禁止敏感文件读取。

```text

----------------------------------------------------------------------
Ran 230 tests in 8.804s

OK (skipped=1)
```

登记后另跑两个目录/验收模块，原样见 registration-unit-tests.log：

```text

----------------------------------------------------------------------
Ran 22 tests in 4.051s

OK
```

用户指定 ~/.yxdp2/ops/stale_acceptance.py 在工作区原脚本执行，使用上轮相同内存配置隔离以避免 .env/secret 读取。登记前 stale=8；登记后 stale=0。原 stdout 只有换行，8项 implementation_hash 全部另与真实API相等；exit=0。脚本 hash、方法和原 stdout 见 stale-before.json/stale-after.json。

全部8项READY后，仅更新原8条登记，approved_by沿用 Ryan（Claude 代审，10-24 用户授权），写明SHA 566ddc8d3、当前依赖、报告hash与各项当前run_id。不新增审批主体，不借历史成功计当前成功。

## 变更范围与限制

Now：8项当前证据、两轮回归闭环、通过后登记、stale复检、相关单测。Later：临床药师复核与未命中分支。Not needed：生产修复、资产改造、部署和大规模基准。
本轮改动范围：backend/app/services/runtime_capability_acceptance.json（仅8条登记，须全READY）；本报告与同名 .evidence/。上一轮报告/.evidence 哈希全量复核不变；主检出、生产代码逻辑和 frontend/node_modules 符号链接未改。不提交、不推送、不部署。少量成功不推断稳定成功率；未验前端、发布/激活、临床适用性、性能、锁并发或未命中分支。

verdict: READY；READY 8/8，NOT READY 0/8
