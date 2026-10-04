# PPI 逐处方引用链修复报告

本次定位到可复现的宿主缺陷：检索成功并生成 `source_ref`，但 receipt 没有 `origin_run_id`；交付校验要求它等于当前 run，因此所有指南交付被拒绝。修复填写宿主 run 身份，统一编号段落与实际交付原文，保留原证据门禁。真实条目的离线回放已从每张 0 段交付变为每张 12 段；这证明传递链修复，不证明模型的临床结论或下一轮真实成功率。

## 目标、权限与边界

- Worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppicite`；分支：`fix/ppi-citation-linkage`。
- 开始时 HEAD 和本地 `origin/main` 均为 `7b7f0c6b9b0024fa1b180f12f1aa279d142911ce`。
- 测试期间其他任务将 `origin/main` 推进到 `11b296697368364fe5f63b8d009f5207eeae154f`（PR #633/#634）。已重读增量：病历事实抽取与点评材料生成器变更，没有覆盖本次生产文件；新增材料生成器仍从 ledger envelope 的 `result` 读取，新增诊断字段不改变其输入。当前分支 HEAD 未变，测试中的任务源码 hash 未变。**以下主线比较固定为任务开始时的 7b7f0c6b9 快照，不声称已验证后来推进的主线版本或与它完成集成。**
- 完成条件：定位真实 run 的断点；离线复现检索与最终 judge 提示；有效且本项交付的依据可绑定，伪造/错引/跨项引用仍拒绝；完整响应可在既有逐项账本诊断；完整后端套件与同一基线对比。
- 用户已明确授权 production fix；沿用 `general_workflow_v2` 固定 PPI 组合、`search_skill_kb`、`WorkflowReceiptRegistry`、`table_review_result` 和 `workflow_v2_iteration_items`。已读取 Skill 创建协议及能力来源索引，并核对这些实际 owner、冻结版本与绑定文档；不创建、安装、重新接线或发布 Skill/package，不增加 runtime、数据库字段、模型调用、修复重试或临床确定性规则。
- 未修改 `.env`，未调用真实生成/嵌入/重排模型，未 commit/push、部署或重启服务。既有两个未跟踪的 prompt/log 文件不属于本次修改。
- 生产库连接全部指定 `options='-c default_transaction_read_only=on'`。原始处方、查询、运行/版本副本与最终提示仅位于 `/private/tmp/ppi-citation-diagnosis/`，目录权限 0700、数据文件 0600。本报告只含计数、代码事实与合成示例，不含患者字段、原始药单、真实 item_key 或模型患者正文；新测试仅使用合成文本。

## 现场证据与因果链

Run：`3dc05bb0-0777-49f6-801f-ed943224d312`。读取 `general_runs`、冻结版本、逐项 ledger 和 workflow trace。

| 现场项目 | 实际结果 |
|---|---|
| 父运行 | cancelled |
| 60 条账本 | success 5、failed 26、pending 29；不把 failed 条目算作完成的临床点评 |
| 前五张的检索 trace | 每张 scope_count=8、hit_count=5、source_ref_count=5 |
| 前五张的保存结果 | 全部“需人工”，每张 deliveries=[]、所有 checks 的 basis=[] |
| gap_reasons 合计 | 依据未核实 46、basis_not_delivered_this_item 23、same_prescription_drug_facts_not_bound 7 |
| 前五张 prompt tokens | 13,368 / 18,189 / 13,374 / 18,080 / 8,322 |
| 前五张 completion tokens | 4,242 / 5,147 / 4,604 / 7,326 / 3,379 |
| 前五张模型时间 ms | 75,463 / 77,731 / 64,109 / 97,425 / 46,992 |

准确链路：

1. `exec_knowledge_retrieval` 将本节点冻结的 8 份文档范围交给 `_build_skill_runtime_tools`，后者与实时 enabled reference binding、可读文档及 ACL 求交。
2. `search_skill_kb` 调用统一 document retrieval gateway，默认返回前 5 个候选。当前非 dual-layer 分支把每段 `content` 截到 **500 字符**，返回 `doc_title/page_no/content/source_chunk_id/ref_id/version_id/source_type/retrieval_scores/source_ref` 等字段；完整宿主身份从原始 hit 的 `exact_evidence_scope` 进入 minter。
3. `general_task_service._mint_kb_receipt` 调用 `receipt_registry.mint(...)` 时未传 `origin_run_id`；原 `WorkflowReceiptRegistry.mint` 也未补齐。基础 registry 的 `run_id` 不会自动复制到 receipt 的 origin。因此“registry 属于该 run”和“receipt 声明源自该 run”是两个不同事实。
4. 原 `{{guidelines}}` 拼接段落正文，不带紧邻的引用标识；LLM 末尾另附来源目录，含 source_ref、文档、页码和 receipt 前 **600 字符**。所以标识实际上可见，但正文与目录是两份材料，且可能长度不同。
5. 原 judge 用目录原文建立 `GuidelineDelivery`。`bind_guideline_delivery` 要求 registry/run、registry_id、origin_run_id、workflow owner、允许文档、canonical tier、parse/projection、页码和原文范围全部有效。origin 为 NULL 导致 `guideline_receipt_identity_invalid`；异常被逐段忽略，最终 deliveries=()。
6. 结果契约只能在当前 run、当前 item、当前 registry 的有效交付中查找 basis 的 source_ref 与 quote。交付集为空时，任何非空 claim 都产生 `basis_not_delivered_this_item`，checked 没有有效 basis 再产生“依据未核实”，随后降为 missing / 需人工。

**主因是 receipt 身份字段缺失，不是模型完全没看到文献，也不是降低 quote 检查可以解决的问题。** 原完整模型响应未保存，无法逐条还原其全部错误引用；但交付集合为零已足以解释本次所有 basis 无法绑定。开始排查时曾怀疑长正文与 600 字目录不一致；核实实际分支的 500 字限制后，撤回“它是本次主因”的推断，仍修复两份材料可能不一致的问题。

## 检索与最终提示离线回放

真实查询和处方仅在私有临时目录使用。回放经过实际 tool builder、payload executor、gateway、receipt minter、模板渲染和交付绑定；只在 gateway 调用边界强制 `semantic_enabled=False`、`query_embedding_status='offline_lexical_only'`。禁止非 PostgreSQL 的网络目标，不进行模型推断。这里是**当前库上的词法回放**，不是历史混合检索排名的精确复原；`retrieval_status=degraded` 明确说明语义通道未执行。

| 条目序号（从 0 起） | 原查询命中 / 有效交付 | 修复后命中 / 有效交付 | 原 origin=NULL | 修复后 origin=NULL | 修复后最终提示字符 |
|---|---:|---:|---:|---:|---:|
| 0 | 5 / 0 | 12 / 12 | 5 | 0 | 22,745 |
| 1 | 5 / 0 | 12 / 12 | 5 | 0 | 31,171 |
| 2 | 5 / 0 | 12 / 12 | 5 | 0 | 23,206 |
| 3 | 5 / 0 | 12 / 12 | 5 | 0 | 30,262 |
| 4 | 5 / 0 | 12 / 12 | 5 | 0 | 15,819 |

五张原回放的 25 个 receipt 全部因同一身份规则失败。修复后的 60 个交付通过身份与原文范围校验，并实际出现在最终 judge 提示中。未用模拟 clinical verdict 冒充这五张真实处方的重评结果。

另做条目 0 的身份单变量对照：不改变原查询、原五段返回内容或 scope/parse/projection，只使用修复后的宿主 minter 补齐 origin；原五段 **5/5** 均通过交付校验。该对照把“身份断点关闭”与“查询调整增加相关段落”分开证明。

8 份绑定文档的可检索状态均为 true，且具有 active parse：2020 临床应用指导原则、优化应用共识、审方规则共识、口服抗栓药物共识、2012 抗血小板消化道损伤共识、咽喉反流共识、2019 儿童 PPI 共识、处方管理办法。绑定不是缺失；也不能要求每张处方必须召回全部 8 份文档。

原查询将诊断、全部原始药名和所有检查维度混为一串，只有 5 个交付候选。现场词法回放中，条目 1 的前五段无 2020 指导原则或审方规则共识，条目 4 的前五段不含其 PPI 标准名称，其他条目也夹杂摘要、邻近主题或特殊人群段落；原五张都没有处方管理办法条款。因此，“有检索结果”不等于“13 个检查都有相关依据”。

最小查询调整：

- 主查询：诊断 + PPI 标准名称（没有识别结果时保留原名）+ 适应证 / 用法用量 / 疗程。
- 补充查询 1：全部药品的标准名称/原名 + 相互作用 / 重复用药 / 溶媒 / 配伍 / 特殊人群。所有药品仍完整交给 judge，没有删去非 PPI 药。
- 补充查询 2：一般处方与急诊处方用量限制的检索词。
- 三次调用复用同一个现有检索 executor、run 和冻结文档范围；每次仍使用既有默认 5 段返回。最终分别保留 5 / 4 / 3 个候选，去重后最多 12 段，按完整段落限制到 12,000 字符，不切断一个段落后把未显示尾部认作交付。预留各组名额是必要的：试过直接拼接前 12 段，会挤掉用量查询的相关条款。

修复后五张均实际交付《处方管理办法》第十九条；2020 指导原则交付段数分别为 5 / 1 / 4 / 7 / 3，审方规则共识分别为 2 / 4 / 4 / 2 / 1。以上是来源与内容范围事实，**不是逐检查的医学充分性评分**。广泛或含糊的诊断仍可能召回邻近主题，依据不足应继续需人工；不扩大为全库召回优化或大型 benchmark。

## 引用格式与证据门禁

当前 `{{guidelines}}` 只含一份宿主生成的段落 JSON，每段同时给出 `citation_id`、真实 `source_ref`、文档名、页码和实际返回 `excerpt`，例如：

```json
{"citation_id":"[G1]","source_ref":"src1-synthetic","document_name":"合成指南","page_no":7,"excerpt":"合成指南已交付依据。"}
```

模型 basis 可写 `{"source_ref":"[G1]","quote":"合成指南已交付依据。"}`，或复制同段 opaque source_ref。宿主从本项已校验的 `GuidelineDelivery.citation_id` 映射回真正 receipt，最终 basis 保存真实 source_ref 和文档/页码/chunk/parse/projection/origin 身份，不把模型编号当数据库身份。

judge 在最终提示中检查完整段落对象确实存在，再登记本项交付；不再另附更长的 receipt 原文目录，也不要求另一套 `used_source_refs` 外层包装。兼容旧的非编号 source_ref，但不兼容伪造来源。每项开始时清空交付、候选和编号段落；run registry 可以复用并对同一 chunk 去重，**过去条目的 receipt 本身不等于当前条目的交付**。

结果契约仍逐次重验所有原身份条件，并仅允许 quote 在该 source_ref 的本项交付原文中匹配。未知编号、错误 quote、已检索但未交付、被截掉的尾文、前一项未重新交付的 ref、其他 run 或不在冻结文档范围的 receipt 都不能支持“不合理”。checked 的“合理”同样必须有依据；事实不足、冲突或未检查的维度仍需人工。模型看到一个相关段落也不能证明它医学上足以支撑判断。

## same_prescription_drug_facts_not_bound

这是事实覆盖校验，与指南引用校验独立。`duplicate/ddi_clopidogrel/ddi_other/diluent_admin` 都要求 fact_refs 覆盖同处方**每个药品的 raw_name 单元格 ref_id**；把全部药物 ID 写入 medication_ids 不能代替这一步，not_applicable 也受此要求约束。

原五张的 7 个 gap 中：前四张各是 diluent_admin，分别遗漏 2 / 3 / 2 / 3 个药名引用；第五张的 diluent_admin、ddi_clopidogrel、ddi_other 各遗漏 1 个药名引用。现场保存结果足以确认遗漏，但完整原响应缺失，不能对其未保存的生成过程下结论。

提示明确要求逐药复制 `{"ref_id":该药cell_refs.raw_name.ref_id,"quote":该药fields.raw_name}`，包括非 PPI 和溶媒。**未自动补齐模型 fact_refs，未放宽覆盖要求**；模型仍遗漏时继续需人工。

## 完整响应保存

- 沿用 `workflow_v2_iteration_items`，无 migration。
- 模型 HTTP 返回后、sanitize 和 JSON 解析前保存原始 `message.content`。固定非 thinking 路由未改变；mock 路径也走同一账本保存。
- `attempts_json[-1].model_response` 保存 `{content, original_chars, truncated}`，上限 **65,536 字符**。非法 JSON、result 协议失败或取消后的同 attempt 迟到响应仍可诊断；新 attempt 的 CAS 阻止旧响应覆盖。
- 成功时同一行 `result_json.model_response` 与既有 `result/deliveries` 一起保存。失败时 `result_json` 仍为 NULL，避免诊断响应被误认成可恢复的 canonical success。
- terminal update 读取带锁的当前 history，防止 scheduler 持有的调用前行覆盖刚保存的响应；retry 保留旧 attempt 响应，不让新 attempt 继承它。响应保存失败会停止派发，抛出的固定错误不含正文。
- `table_projection` 去掉结果与 attempt 中的 model_response，防止它流入 general_runs 输出、checkpoint、resume snapshot 或 trace。PPI judge 的 `output_preview` 和 outputs_summary preview 也移除，仅记录长度、来源计数和固定拒绝诊断。没有把完整响应写入日志。
- 通过该 run 的私有 ledger 查询即可诊断，不新增 UI/API、不把原始响应扩散到通用运行面板。既有失败 run 的未保存响应无法补回；本次没有修改生产库历史数据。

## 验证与完整套件对比

合成回归 `test_ppi_citation_linkage.py` 使用生产 `_build_skill_runtime_tools` 与真实 minter，而不是手工填写正确 origin 的 receipt。模型和 gateway/ACL 边界用合成替身，真实执行 payload 格式、receipt mint、模板渲染、编号映射和 result 校验。已将“真实 minter 能绑定 run 身份”的同一测试独立运行于 origin/main，确实失败：`None != synthetic-run`；修复侧通过。

新增测试覆盖五段历史返回形态、编号引用成功、错引/未知编号/跨 item、未显示 receipt 尾部、完整段落截断、药名事实覆盖、三类查询及 12 段预算保留补充组。PG 测试覆盖响应限长、解析失败先落库、成功与失败存储语义、调用前旧行不覆盖响应、retry/迟到 CAS、存储失败停止派发、投影不泄漏。既有完整 V2 假模型组合测试也核对响应确实保存于 ledger、输出不含 model_response。

最终定向命令执行 `test_ppi_citation_linkage`、S1/S2、S3/S4、table ledger PG、result diagnostics、V2 RAG wiring、grounding 和 runtime 共 **203 项，全部通过，3.712 秒**（`/private/tmp/ppi-citation-targeted-final.log`）。9 个任务 Python 文件的语法编译及 `git diff --check` 通过。

完整套件从双方 `backend/` **顺序执行**，使用同一虚拟环境、同一显式 `TEST_PG_DSN`。最终基线为本地 shared Git clone，detached 到任务开始时 `origin/main` 的精确 SHA；修复为当前 worktree。初次尝试与定向测试发生共享测试库 DDL 锁冲突，已丢弃那轮基线；随后 Git archive 基线虽完成全套，但两个既有测试要求 `.git`，因此又改为同 SHA、带 Git 元数据的隔离 clone 执行完整基线。不把这两个环境差异算成本次修复的改善。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
TEST_ISOLATION_REPORT_DIR=<各自私有临时目录> \
PYTHONPATH="$PWD" PYTHONPYCACHEPREFIX=/private/tmp/ppi-citation-pycache \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

最终实测：

| 代码 | tests | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| 冻结 origin/main 7b7f0c6b9（Git clone） | 11,684 | 90 | 272 | 66 | 347.959 |
| 本次修复分支 | 11,698 | 90 | 272 | 66 | 336.651 |

失败事件均为 **362**：新增失败 **0**、消失失败 **0**；归一化 checkout 路径与随机 UUID 后，失败终端原因变化 **0**。新增测试 **14**、移除测试 **0**，新增测试全部通过。**完整套件仍失败，不能称为全套通过**；测试耗时的差异不是模型/产品性能证据。本次修改未引入可见新增回归，也不修复这些无关的既有失败。

最终原始日志只保留在 `/private/tmp/ppi-citation-main-git-suite.log` 和 `/private/tmp/ppi-citation-fixed-suite.log`；完整失败清单、测试增量与比较在 `/private/tmp/ppi-citation-fullsuite-comparison.json`。不提交大日志。archive 那轮为 11,684 项、91 failures / 273 errors / 66 skipped；其额外两个失败分别来自 local-only Git 检查和 scope subset import 的 Git 检查，带 Git 元数据的相同 SHA 基线中均通过，不能称为代码修复效果。

两侧最终 PostgreSQL 连接审计只出现 `pharmacy_review_ppi_test`；测试隔离 bootstrap 禁止真实模型及非 loopback 网络，并隔离存储/Redis。生产库诊断连接在独立只读进程使用。完整比较结束后核对 9 个任务 Python 文件 hash 无漂移，`git diff --check` 通过，index 未暂存；没有提交或修改分支 HEAD。

## Now / Later / Not needed

- Now：宿主 run 身份、单份编号交付、查询分组、有界私有响应保存、离线回放及完整套件比较均已完成。
- Later：另行授权后再用真实模型验证临床判定、逐检查依据充分性与端到端延迟。目前只验证五张检索/交付链与合成结果，不承诺 60 张都能得出“合理”或“不合理”。
- Not needed：降低引用/药名事实门禁、替换模型、改写临床规则、新增模型 repair 调用、架构重写、重新发布 Skill、数据库 migration、大型评测、部署或提交。

最终状态：**READY（本次代码修复与离线验收范围）**。真实查询的引用传递链、同项证据门禁及私有响应保存已验证；原完整套件保留 362 个基线失败。**未进行真实模型临床验收，未与测试期间后来推进的 main 集成，未提交或部署；历史五张结果未重算。**
