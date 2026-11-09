# 工作包 O1：离线语义合同对拍与 C 前置核查

**O1_BLOCKED。55/55 唯一输入已有身份、逐版本结果及差异账；关键差异未闭合 2 个根因，尚不满足 O 完成门。** 六类结构夹具与四种破坏反例均通过。当前隔离链 12/12、wire 定向检查 5/5；独立回读验证 9 个运行、6 份已有签封整理、12 页请求。C 的普通 member 创建/选择缺口仍在。

“未解释关键差异=2”的口径是未能证明等价、也找不到范围变化批准依据；两项均已定位原因，机械未分类差异为 0。不能把“已定位缺陷”改标为“已批准变化”来清零。

范围：产品代码、gate 文件、现有测试及目录验收记录只读；实际模型/探针调用 0，业务库写入 0，git add/commit 0。唯一 SQL 写入位于 `yxdp2_b2_runtime_test` 自有合成 schema。未运行全量 discover。

基线 HEAD：`a23c979d06167f747a32f19d16140b90d3222d35`。每项结论所读产品文件的完整 SHA-256 见 [SHA256-EVIDENCE.json](SHA256-EVIDENCE.json)；根因到文件/hash 的对应见 [difference-ledger.json](difference-ledger.json)。首遍运行期间检测到 sol A 更新合同 owner，首遍保留在 `semantic-attempt1.json`；本报告采用第二遍，进程期间源码漂移 0。

## 差异账与完成门

| 项 | 分类与证据 | 处置 |
|---|---|---|
| O-D01 来源/对象/目标 | **缺陷，未闭合**。19 个唯一输入、28 个材料版本中，34 次历史原始 MEDICATION 成员未进入新目标；32 次为口服途径过滤，2 次为精确名称过滤。逐行对照生产 decisions，没有在工具里再实现筛选。 | R/B 对齐任务范围或给出明确批准依据。例：MC00376 原有对象，新声明 0 目标。两份异常名称不自动加别名或模糊匹配。 |
| O-D02 整理输入 | **缺陷，未闭合**。43 个输入、66 个版本的实际准备输入含 MEDICATION/V_MEDICATION、LAB_ITEM、TREATMENT 等结构原行；FullDocumentSource 只有 document_types，没有按原始 data_type 取自由文本的字段。 | R 关闭总计划已经指出的 F2 映射缺口。这个结论指候选接线未完成，不把所有混合文书读取都定义成运行器错误。 |
| 目标外背景 | **已批准变化**。按类型全取，未附目标名称/途径过滤；每个已准入请求验证原行 hash 与背景不作答边界，背景不扩分母。 | 保留。容量不足保留显式 blocked，不能删背景来追平。 |
| 规则、资料、政策 | **已批准变化**。R1–R9 及 pending-source 规则 10/10 正文一致；全部历史指南正文均可映射。唯一表面差异 G9003 来自旧 producer 的 R2→规则2 序列化，不能按编号报丢规则。unique-label 与 11-08 分层政策贯穿真实 binder/采纳/回读。 | 未解释规则正文差异 0。资料正文匹配不等于真实 KB 精确版本已验收。 |
| 整理语义/旧计算 | **确实不可比**。旧整理缺少断言、更正等字段，旧临床派生计算与新候选零 calculations 无等价映射；不补造语义、不另写临床计算算法。 | 精确片段/hash 保留；新整理端到端、算术等价均未声称通过。 |
| 固定整理后的判断与采纳 | 历史 55 例的 v2 签封语义 **确实不可比**；当前真实合成链固定同一份已保存签封结果，12 页请求逐字重建相同，原回答/采纳不变。 | 见 saved-chain.json。不得把不同整理输入的差异归因于单个提示参数。 |
| 补问资格 | **已批准变化**。只从首答缺答/重复/纯格式菜单生成一次资格；硬证据错排除，首个已采纳回答保留。 | 夹具与真实保存/重建均验证；没有第二轮补问。 |
| wire 与预算 | **已批准变化**。实际 payload builder 的顶层 enable_thinking、JSON 及总输出预留已离线核对；缺 reasoning usage 保留 null，关闭却返回思考先结算再停。PG 验证祖先/阶段预占、未知费用与幂等结算。 | relay 输出物理上界仍 UNVERIFIED；不把 TEST_ONLY 路由副本当普通用户路由。 |
| 持久化与展示 | 历史文件与 v2 PG **确实不可比**；当前版本→admission→bind→报告→API 回读/重建，政策字段未丢，部分完成按分母记录。 | 没有浏览器验收；没有声称普通 member 已可运行。B 的实际编译入口按计划在汇合后补验。 |

I01 限制：历史 `derived-v2/sources` 只保存指定结构类型，其他自由文本只剩原文单元及 hash。工具对缺失 envelope 使用明确未知标记，没有猜文书类型；这些缺失不能作为“生产漏读”的证据。相关未知来源对象另列不可比，不混入 O-D01 的 34 次已知原始行过滤。

## 已执行验证

| 结构夹具 | 结果 |
|---|---|
| 目标与独立背景 | 通过；真实生产 request 分别删背景、漏政策、改来源 hash、漏目标，四种变异均由同一投影/比较器检出。 |
| unique-label 往返 | 通过；真实 bind_items、request、qualification 使用同一冻结政策。 |
| 否定、更正与证据分层 | 通过；明确否定/更正两侧保留，无法定位的否定提议丢弃并提醒；未知编号、错对象原行/计算硬拒。 |
| 宿主排除与模型项混合 | 通过；15 对分母守恒，宿主对与实送对不重叠，整对象分页。 |
| 长材料及缺失/未知 | 通过；长原文分段后连续重建相同；缺原文和容量阻断显式保留。 |
| 一次补问、首答及回读 | 通过；仅补格式问题，硬证据错不洗白，首答不可覆盖，JSON 报告回读合法。 |

隔离 PG：12/12 定向已有夹具方法通过，使用生产版本保存、试跑入口、来源授权、binder、签封、采纳和报告 owner；最终模型 HTTP 均为进程内响应替身。另一只读进程再次验证 9 个运行的政策字段、6 份完整整理签封，以及 12 页同一 preparation 的请求和采纳重放。

保留 schema：`b2_o1_291e19cae6854d56a87a69dca40db516`、`b2_o1_92946b1fe7a34aafa4700042e919f7d2`。第一遍 11/12 的旧运输夹具冲突保留在 persistence-attempt1.json：它关闭思考却固定返回 reasoning_tokens=10，当前停机属预期；后续使用当前适用夹具，没有改现有测试。最初独立回读因临时合成 bundle 已被夹具清理而受阻，第二遍仅让合成 bundle 留在指定产物目录，未迁移或重绑旧结果。

原始输入/历史实现/实际请求共 588 个所用文件与既有锁或交付 manifest 一致，变化 0、未列入 0；本轮引用的 acceptance result 文件 hash 全部与记录吻合。所有定向进程网络拒绝尝试 0，产品代码来源均属于本工作区。

## 55 例覆盖

55 个唯一病例，83 个历史材料版本（27×g35t、28×lo_r1、28×lo_r2），128 份实际主请求全部核对消息与 payload hash。第二遍均有结果、异常 0。旧实送模型目标 806 对；新候选按自身声明为 768 对 = 宿主 147 + 容量可准入 275 + 阻断 346，共 65 页。这里的准入/阻断是离线构包结果，不是模型完成数或临床正确率。两边分母不同，不能把差额解释为标签退化。

45 个输入/69 个版本存在原始对象集合或粒度差异，逐条分解为已批准逐行/投影变化、O-D01 原始行过滤、或未知 envelope。下表 H/S/U 为新候选每材料版本的宿主/准入/阻断对数；完整身份、原行 hash、决策与逐请求明细见 semantic.json、facets.json。D01/D02 为上述未闭合根因；I 为来源 envelope 或旧语义不可比。

| 病例 | 来源版本前缀 | 旧/新对象 | 版本：H/S/U | 关键差异 |
|---|---|---:|---|---|
| MC00040 | eeb87d84 | 1/1 | g35t：0/4/0 | D02 |
| MC00075 | 70d00e85 | 2/2 | lo_r1：3/5/0；lo_r2：3/5/0 | D02 |
| MC00111 | 601135f7 | 1/1 | g35t：3/1/0 | D02 |
| MC00269 | fd8281e3 | 1/0 | g35t：0/0/0 | D01 |
| MC00376 | 46f0bee1 | 1/0 | g35t：0/0/0 | D01 |
| MC00413 | c3c88569 | 3/3 | g35t：3/9/0 | D02 |
| MC00463 | 0d1de60f | 2/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02,I |
| MC00473 | 306729a1 | 1/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02 |
| MC00547 | 62e50dd0 | 3/2 | g35t：3/5/0 | D01,D02 |
| MC00590 | 419ad715 | 1/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02 |
| MC00761 | 9fedb195 | 10/10 | g35t：6/2/32 | D02 |
| MC00889 | caab4bbf | 3/2 | lo_r1：0/8/0；lo_r2：0/8/0 | D01,D02 |
| MC01095 | 521a83bc | 4/4 | g35t：3/13/0 | D02 |
| MC01244 | f6c5b990 | 2/0 | lo_r1：0/0/0；lo_r2：0/0/0 | D01 |
| MC01247 | 65b819c0 | 2/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02,I |
| MC01328 | 32651121 | 2/2 | lo_r1：3/5/0；lo_r2：3/5/0 | D02 |
| MC01337 | 712f08a6 | 3/2 | g35t：3/5/0 | D02,I |
| MC01360 | 2ec54d12 | 2/0 | g35t：0/0/0 | D01,I |
| MC01400 | b0b21b24 | 2/0 | g35t：0/0/0 | D01,I |
| MC01423 | 576252c9 | 1/0 | lo_r1：0/0/0；lo_r2：0/0/0 | D01 |
| MC01441 | c4d30e11 | 1/0 | lo_r1：0/0/0；lo_r2：0/0/0 | D01 |
| MC01567 | 9dbc3754 | 2/2 | lo_r1：3/5/0；lo_r2：3/5/0 | D02 |
| MC01635 | 4208d3a7 | 3/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D01,D02,I |
| MC01646 | 9ef87b8d | 3/1 | g35t：3/1/0 | D01,D02,I |
| MC01674 | 68cb7a20 | 4/4 | lo_r1：0/16/0；lo_r2：0/16/0 | D02 |
| MC01706 | d030cf4e | 1/0 | g35t：0/0/0 | I |
| MC01786 | ad199b0c | 3/0 | g35t：0/0/0 | D01,I |
| MC01805 | d7b33ba7 | 1/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02 |
| MC01916 | 8a10e474 | 4/4 | g35t：0/16/0 | D02 |
| MC02122 | 1dabb4c6 | 1/0 | lo_r1：0/0/0；lo_r2：0/0/0 | D01 |
| MC02254 | b0b88f93 | 3/3 | lo_r1：3/9/0；lo_r2：3/9/0 | D02 |
| MC02308 | 7f2e39f1 | 2/1 | g35t：0/4/0 | D02,I |
| MC02321 | 041034f1 | 11/10 | g35t：0/0/40 | D01,D02 |
| MC02333 | 194818a4 | 5/5 | g35t：0/20/0 | D02 |
| MC02346 | a37c4933 | 1/0 | lo_r1：0/0/0；lo_r2：0/0/0 | D01 |
| MC02373 | 4388d1c1 | 1/0 | g35t：0/0/0 | I |
| MC02378 | e56d1bd3 | 1/1 | g35t：3/1/0 | D02 |
| MC02706 | 12962453 | 1/1 | g35t：3/1/0 | D02 |
| MC02808 | 77ff6a7c | 3/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D01,D02,I |
| MC02817 | ac73806f | 24/24 | lo_r1：0/0/96；lo_r2：0/0/96 | D02 |
| MC03126 | 49a7c3ef | 4/2 | g35t：3/5/0 | D01,D02 |
| MC03149 | 38526e20 | 2/1 | g35t：3/1/0 | D02,I |
| MC03411 | c220bd55 | 1/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02 |
| MC03422 | fac5e12e | 3/2 | lo_r1：0/8/0；lo_r2：0/8/0 | D02,I |
| MC03463 | 49305841 | 1/1 | g35t：3/1/0 | D02 |
| MC03522 | a5ee7872 | 3/2 | g35t：3/5/0 | D02,I |
| MC03523 | 7acd5153 | 3/2 | lo_r1：3/0/5；lo_r2：3/1/4 | D02,I |
| MC03546 | cf74162b | 2/2 | lo_r1：3/5/0；lo_r2：3/5/0 | D02 |
| MC03844 | 605e53a4 | 5/5 | g35t：3/17/0 | D02 |
| MC03867 | de0ac49a | 5/3 | lo_r1：0/0/12；lo_r2：0/0/12 | D01,D02,I |
| MC03902 | 6d065471 | 3/2 | lo_r1：3/0/5；lo_r2：3/1/4 | D02,I |
| MC03917 | e5b3d255 | 3/3 | lo_r1：0/0/12；lo_r2：0/12/0 | D02 |
| MC03997 | 5390e99b | 9/7 | g35t：0/0/28 | D01,D02,I |
| MC04070 | b21126e1 | 2/2 | lo_r1：3/5/0；lo_r2：3/5/0 | D02 |
| MC04189 | 7e879777 | 2/1 | lo_r1：3/1/0；lo_r2：3/1/0 | D02,I |

## L 预选名单（已冻结，未执行）

选择 hash：`ffb0c251193f4263d9070b4c840152eff8405c923c410e95baed2012be0547dd`。首批六份，MC01674 同配置追加两遍，最多八份次；本工作包没有发送授权，也没有冻结实际运行配置或申请预算。完整来源锁见 L-selection.json。

| 病例 | 选择理由 |
|---|---|
| MC01674 | 多对象/多页哨兵；后续同配置追加两遍，不挑最好结果。 |
| MC00761 | 原文明示否定与三份后续补充诊断，观察时间、否定和更新原文保留；补充诊断不冒称明确更正。 |
| MC03844 | 既有模型项与宿主排除混合；历史有跨对象计算引用硬拒，观察对象与计算身份。 |
| MC03997 | 4175 个原文单元，材料很长且背景远超目标；保留容量阻断，不用裁材料换通过。 |
| MC00889 | 原始目标成员有剂量/途径/临时执行等字段缺口，观察未知量与缺项，不把缺执行改成不适用。 |
| MC03463 | 已知执行字段语义歧义，唯一标签正确性门排除；只观察关键行、规则和分母送达。 |

更正覆盖限制：所查冻结原文没有确证的“更正/撤回”用语。MC00761 是原文明示否定与后续补充诊断，不能冒称明确更正；真正 corrects/retracts 合同目前由结构夹具覆盖。MC03463 只观察材料和歧义，不作唯一标签正确性门。

## C 前置缺口（只读）

当前代码目录投影，不是线上账号验收。采用标准 member/admin、隔离安全设置且 facts 开启；未查询业务库、真实成员 ACL 或业务路由。所有精确 entry/version/variant/binding 与实现 hash 在 catalog.json。

| 精确能力绑定 | 当前记录/投影 | 普通 member |
|---|---|---|
| input.encounter / catalog_metadata_v1 / 无变体；input.encounter:authoring | 文件 passed，当前 stale；authoring 资格保留。workflow_v2 另有 pending，不能混用。 | 可见/可选；不证明 v2 已验。 |
| material.record.original_pages / 1 / 无变体；material.record.original_pages:material_plan | pending、trial | 不可见/不可选，是当前候选的明确创建缺口。 |
| template.check_one_record / 1 / general_record_check；template.check_one_record:v1:general_record_check | 旧 passed → stale；entry 仍 accepted | 可见/可选；旧报告及 binding 没有证明 packet v2。 |
| template.check_one_record / 1 / medication_review；template.check_one_record:v1:medication_review | pending、trial | 不可见/不可选；不要求为本候选扩大验收该旧变体。 |
| tool.read_skill_kb_section / catalog_metadata_v1 / 无变体；tool.read_skill_kb_section:deep_agent | pending、trial | 可见/可选，仍缺精确真实资料验收。 |
| tool.search_skill_kb / catalog_metadata_v1 / 无变体；tool.search_skill_kb:deep_agent | pending、trial | 可见/可选；本候选内嵌规则，不因声明可见就声称实际搜索过。只有后续绑定资料使用时才列 Now。 |

C-01：同一候选调用生产 validate_catalog_selection，admin 错误为空；member 返回 material_template_required:check_one_record 与 material_block_unavailable:record.original_pages。skill_service 的真实版本保存会调用该目录门，不能用 admin 试跑通过代替普通作者可创建。

C-02：目录定义没有显式 packet v2 / record_source_rows / unique-label / fact_preparation 绑定；旧 acceptance 精确身份及依赖指纹不足以证明本次新轨。这里只登记缺口，未新增 entry、改 acceptance、或将旧 passed 移用。

C-03：可运行性尚未验证：目录选择门只约束新声明，不直接决定旧版本运行权。普通 member 的实际版本、病历/资料权限、真实模型容量及“从新建到结果”须在汇合后按原流程取证。当前 gate route 是 TEST_ONLY，relay 物理上界仍未验证。

B1 前置回执只读复核：merge-backend-result.json 仍为 completed=false；没有据历史 PID 判断进程存在，也没有重新启动全量测试。

## 停止与交接

Now：R/B 收口 O-D01 的任务范围；R 关闭 O-D02 的 F2 自由文本映射；修后按原反例与同一账复核。O1 的关键未闭合根因数为 2，L 的发送门保持关闭；B/F 纯编译与界面工作可继续。

Later：汇合后的真实 B1 编译入口、普通 member 精确绑定验收、路由/预算确认与已冻结六份＋哨兵。不是本轮已经通过的项目。

Not needed：第二轮补问、工具自造枚举/分页/采纳或临床计算、全平台能力重验、扩大准确率基准、新服务、改业务库或生产发布。

复现入口（相同工作区、无模型）：structure_fixtures.py → replay_semantic.py → facet_audit.py → catalog_precheck.py；persistence_chain.py 仅写新建独立合成 schema，saved_chain.py 仅回读该 schema；wire_policy.py 完全离线。解释更新可用 facet_audit.py --refresh-classification，不重新运行模型或生产算法。

## 关键产品文件 SHA-256

下表是本报告根因与 C 结论的直接代码依据；其余加载依赖及每次观察的独立 hash 均在 SHA256-EVIDENCE.json。

| 产品文件 | SHA-256 |
|---|---|
| backend/app/services/patient_record_snapshots.py | `aebcfa838db97a1fb3b07511289b6dcabcf22ce0d85baaa309a090d97eac217d` |
| backend/app/services/packet_fact_preparation.py | `beddb5e9ddccb8b75ce6def70c04c0729e97a372d99f9860af3f460a3490bbb8` |
| backend/app/services/per_check_packet_record_context.py | `9a0530bbd0be5ef9318c86f3491016ad2aa2afd18588b6b1740fbb48c16e5d40` |
| backend/app/services/packet_v2_contract.py | `87763017f721fecf214e4c9068703ca78a0fdf18b6d7a057201889af2c710e07` |
| backend/app/services/packet_v2_input.py | `375fe6f7ce4d58b2a8b99ebccd48f4b5b6aa8fe5bea952dbff6878c6e37ec183` |
| backend/app/services/packet_layered_evidence.py | `ac0c574eebf73d5bf560a38664550ee4ed86d1cb564fec32fe22f5d13d5bcc62` |
| backend/app/services/structured_table_result_service.py | `db15329a2cc9ff88e83a1606bf01130bf4c9af50d50e6aecc777542a136ac033` |
| backend/app/services/per_check_packet_service.py | `8992e091e972ac9f24f04faab78d6479cace0b90d3e88027ed026fbf20ba4aa3` |
| backend/app/services/runtime_capability_catalog_service.py | `ef120d9a80c38fae725c5aeb20c75d554a334744cf980368a52f777e2262f5b8` |
| backend/app/services/runtime_capability_catalog_sources.py | `b2354f388d65364e7f4225751b5d9849c3dea2779d0fd1958d9e03e820577e3e` |
| backend/app/services/runtime_capability_acceptance.json | `8731e8747feaf880119d2e85a89948e0c3bb4562d8a7cea2b19c090156187c8a` |
| backend/app/services/runtime_capability_catalog_policy.json | `71b0e22830ea9004cdcae055883102e8f792cc447393924da668ba734223396a` |

verdict：O1_BLOCKED
