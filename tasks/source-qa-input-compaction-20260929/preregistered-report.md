# Source QA 输入精简收尾

结论：评估准备中，尚未执行生成，不作采用结论。

## 测前判定规则

五题各生成一次精简前、一次精简后，总计 10 次、不重试。零 embedding、零检索、零重排；lookup 仅记录“请求补查”，不执行。生产 Source QA 路由 qwen3.8-27b，enable_thinking=false，temperature=0.1、max_tokens=4096。独立进程直连，SQL 强制只读，不调用业务问答或审计写入。

先随机 X/Y 并封存映射；评完写定盲评结果后才揭盲。逐份核查：关键结论及依据、逐条无依据断言、逐条直接相关信息遗漏、条件边界、引用支持关系、识别与人工核验状态。忽略篇幅与排版偏好，按 X/Y 和 Y/X 两个阅读顺序复核。评阅者不是临床专家，结论仅代表忠于交付原文。

无任何一题“更差” → 精简格式可采用，并报告 token/耗时收益。任一题“更差” → 不可采用，定位字段或位置并提出最小恢复方案；本轮不改生产代码、不追加调用。单次成对观测不能证明变化的统计稳定性；字段归因只能由输入差异提出解释，未经消融不能冒称证明。

## 快照前提核验

action24 的 old 表示旧读取策略，但已经带 model_view_policy。不能把该快照原样叫作“精简前”。用户已确认：复用同一完整 sources/trace/frozen，去掉 model_view_policy 构造精简前，加回后构造精简后；已验证后者与原快照逐字节一致。生成前另在生产隔离进程使用实际部署 generation_messages 验证精简前逐字节一致，失败则不调用模型。

## 分支与冲突

基线 origin/main=f84a3a07bf391f8d5d0e3dc31d99863a2796c299。新分支 codex/source-qa-input-compaction-20260929。三项依次迁入为 feaf92d6e、7a16c22ce、8ee3511cc。四个读取分配提交未迁入。

第三项有三处冲突：contract 常量保留容量 v1/v2 集合、删除 READ_ALLOCATION_POLICY；service import 保留 SUPPLEMENT_INPUT_POLICIES、删除 READ_ALLOCATION_POLICY；历史 report 采用原提交全文，作为当时测量记录，本轮结论以本目录为准。原提交携带的历史诊断脚本/材料保留，未执行；它们不是生产读取代码。

逐名测试暴露旧冻结 fixture 遗漏删除 model_view_policy；该一行原先混在放弃的 b1ee395ad 中。仅补回这行 fixture 迁移适配，不带读取分配字段、不放宽生产校验。

Now：分支整理、离线验证、固定输入对比。Later：若变差，仅提出最小恢复方案。Not needed：检索、补查、产品问答、额外模型调用、服务、全局配置、推送、PR、合并、部署。

## 离线测试与生产代码核对

指定主仓库 venv，先 import backend.tests，不读 .env；runner 覆盖 unit/integration 全部 test_source_qa*.py 及 document_source_reading_service、document_source_anchored_reading、document_retrieval_boundary、document_grounded_dual_layer_rag、document_source_limited_explanation_service、document_evidence_recognition 六组相关回归。没有运行产品会话。

|版本|总数|通过|失败|错误|跳过|
|---|---:|---:|---:|---:|---:|
|f84a3a07 独立 git archive|331|328|1|1|1|
|本分支|343|340|1|1|1|

共同 331 项逐名状态变化 0，新增 12 项全部通过，缺失 0。原有失败：DocumentRetrievalBoundaryTests.test_direct_retrieval_tables_have_only_exact_nonquery_owners，SQL owner 白名单缺 discover_canonical_documents_literal、read_bound_parent_siblings。原有错误：LimitedExplanationFixedEvidenceTests.test_host_review_execution_projects_one_native_and_evaluation_request 缺顶层 default_agent_controlled_excerpt_e_probe 模块。原有跳过：私有历史 fixture 不在仓库。

首次在新 worktree 启动的基线测试与 cherry-pick 时间重叠，不作证据，保留为 discarded-overlapping-*。有效基线从独立 git archive 导出，无代码变动，路径记录在 baseline-export.json。首次最终测试发现旧冻结夹具遗漏，修正前结果保留为 before-fixture-fix-*；修正后全套重跑结果见 final-tests.*。逐名对比见 test-comparison.json。

code-proof.json 证明 retrieve、model_sources、admit_units、revalidate 与 f84a3a07 的 AST 相同；source_qa_contract 中不存在 read_allocation_policy。git diff --check 通过。

## 两组输入一致性

复用 action24-results.jsonl 的 old.sources/trace；冻结对象来自 two-pass-q1.jsonl、two-pass-remaining.jsonl 的 fresh_scope，删除读取分配策略。两组仅 model_view_policy 及其派生 hash 不同。正文不重新读取、不检索。精简后与 action24-snapshots 的 old.generation_messages 完全相同。

|题号|来源数|精简前输入字节|精简后输入字节|
|---|---:|---:|---:|
|Q1|16|46,887|23,084|
|Q2|12|56,643|23,517|
|Q3|16|79,658|41,837|
|Q10|16|25,407|19,520|
|Q17|16|48,671|21,681|

prepare_inputs.py 逐字段验证，input-proof.json 保存所有允许变化的路径和来源清单。正文、顺序、S 编号、unit_ref、标题、页码、locator、类型、角色完全一致，system 完全一致；删除仅限内部身份/审计版本、重复识别规则与 scope，保留识别状态，增加简短 notice 与空单元格数量。完整原始 sources/trace 构造前后不变。共同识别规则在精简输入中恰好出现一次。完整来源供盲评见 review-sources.md。

## 生成状态

route-preflight.jsonl 已只读核对五题生产路由均 qwen3.8-27b、disabled、registry=true；未读取 .env，未写业务或审计数据。真实生成尚未执行，实际调用 0/10。原快照与用户设定前提不符，等待重建方式确认。
