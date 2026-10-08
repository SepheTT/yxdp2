# 中间机 5 项平台缺陷修复

验收状态：**READY**。两个指定脚本均 exit 0；全量脚本的既有跳过项另列，不计为通过。

## 目标与边界

工作区 `yxdp2-wt-middlefix`，分支 `fix/middle-test-defects`，起始 HEAD 与本地 `origin/main` 均为 `a466fbbb44acaadb12270abb70e9df387a4c400b`。起始未跟踪 `.codex-out/` 属于既有工作，未改动。

完成条件：5 项因果链分别关闭；新增回归进入 `scripts/acceptance/offline_manifest.json`；平台离线验收与全量 `scripts/test-all.sh` 通过；本次独立测试数据库删除。仅实施和离线验证，不提交、推送、SSH、重启服务或调用真实模型。业务库只做了一次 `BEGIN READ ONLY` 路由元数据查询，未写 `pharmacy_review`。

原始报告和同目录 JSON 均只读：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-middletest/tasks/evidence/main-release-20261008/`。下文代码路径为当前工作区相对路径。

## 1. 运行期 DDL 导致检索表锁等待

**真实根因**：`retrieve_evidence.retrieve_evidence` 的业务连接已持有 `retrieval_chunks` 读锁，随后同步等待 `index_case_chunks`。后者在自己的连接上调用 `ensure_pg_schema`，即使列已存在，`ALTER TABLE ... ADD COLUMN IF NOT EXISTS` 仍需排他锁。进程第一次调用时 `_schema_verified=False`；其他进程的缓存也不能证明当前进程已初始化。业务读事务等待 Python 调用，DDL 等待读事务；PG 看不到 Python 等待边，因此无法作为完整数据库死锁自动解除。后续读写排在排他锁后方。已亲读代码和 `lock-diagnostics.json`：DDL PID 3471943 等待读连接 3471269，其余请求等待 3471943。

**改动（文件:函数）**：

- `backend/app/core/database.py:init_db`：明确执行检索 schema 初始化，失败即拒绝初始化。
- `backend/app/retrieval/pg_qdrant_stack.py:ensure_stack_ready,index_kb_chunks,index_case_chunks`：移除运行期 schema DDL。
- `backend/app/retrieval/pg_fts.py:upsert_retrieval_chunks,search_retrieval_chunks_fts,count_retrieval_chunks,delete_retrieval_chunks_by_doc,delete_retrieval_chunks_by_run,list_retrieval_chunk_identities_by_run,summarize_retrieval_chunk_scope_by_run,set_retrieval_chunks_searchable_by_run,replace_retrieval_chunks_by_run`：移除隐式 schema 确保调用，运行期只执行数据操作。
- `backend/scripts/check_kb_index_health.py:inspect_kb_index_health`：其“只读诊断”也会执行 DDL，一并移除。

**全仓搜索分类**：剩余检索 schema 调用只在 `init_db`、启动 seed 的显式初始化函数及测试中；`main` 的 seed 原已传 `ensure_retrieval_schema=False`。`database_pg`/Alembic 是显式初始化/迁移；seed 目录表只在启动建立；`data_table_service._import_single_table` 的 DROP/CREATE 是显式导入业务数据表的动作，不是对共享检索表的隐式迁移。本轮不删除这些业务功能。

**测试**：新 `RetrievalDDLTests` 枚举检索模块所有函数和健康脚本，禁止 schema 调用；在真实独立 PG 测试库保持读事务/读锁不提交，另一连接设置 500ms lock_timeout 后调用 `index_case_chunks`，写入完成，再读取并删除测试切片。现有索引可靠性/病例快照键测试改成 schema 调用即报错的 guard。

**遗留**：本次未解除中间机既有锁，也未部署；修复防止新运行产生这条等待链。显式迁移仍必须由初始化路径承担。

## 2. PPI 运行丢失配置版本

**真实根因**：`workflow.ReviewWorkflow.run` 注册 resolver context 后写入 `llm_config_version`，但 StateGraph 的 TypedDict 不声明这个 channel，入口会丢弃。事实节点得到 None，clinical resolver 按既有安全规则拒绝。已核对报告内存复现、当前写入点与读取点；不是资料缺失。

**改动**：`backend/app/graph/state.py:GraphState` 增加 `llm_config_version: int`。

**测试**：新 `GraphConfigTests` 用真实 `StateGraph(GraphState)` 编译和 invoke，通过两个节点检查版本 42，最终输出仍为 42。另以 AST 核对 `workflow.py` 的所有 `state[...]` 写入及 `review_service._build_workflow_state` 的入口关键字，差集为空；修复前唯一差集为 `llm_config_version`。

**遗留**：未调用真实 PPI 模型；证明 channel 保留与现有版本读取路径相容，不冒称真实临床结论已验收。

## 3. 新部署缺少创建助手精确路由

**真实根因**：authoring 强制 exact resolver。首次 registry bootstrap 的旧 task map 不包含此任务；已有 registry 的 bootstrap 又直接返回。病历、文档模型有各自启动播种，创建助手没有。报告 `route-assets-diagnostics.json` 证实远端缺失。

**本机来源核对**：只读查询得到 `general_capability_authoring_v1` 的 `is_bootstrap=false`、description 空，创建时间 2026-08-06、更新时间 2026-09-30，模型为 `qwen3.8-27b`。它是显式配置而非代码启动 seed；当前路由行不含操作人/具体命令，不能仅凭这行断言是哪次手工操作。当前管理写路由函数确有此 exact route 的资格检查。

**改动**：`backend/app/services/llm_registry_service.py:ensure_general_authoring_task_route` 与 `backend/app/main.py:startup`：默认模型确保后补缺失路由；选现有启用 provider/model 上的 active default chat，复用 capability/禁止模型与禁止 endpoint 校验，`ON CONFLICT DO NOTHING`，只有实际插入才更新 config version、snapshot/cache。已存在配置只读校验，保留 model/capability/描述等配置。无新 provider、无默认模型切换。

**测试**：新 `RouteSeedTests` 验证缺失播种、保留已有配置、缺默认拒绝与禁止目标拒绝；`RouteSeedPGTests` 在真实测试库事务中建立离线 registry fixture，播种后第二次调用不改变行，健康/资格记录数量不变，最后 rollback。

**遗留**：自动配置路由不等于自动授予模型资格。现有 authoring qualification gate 保留；没有合格模型/资格的新部署仍需按原治理流程配置/验收。本轮禁止真实调用，不伪造资格记录。

## 4. 普通问题错误地必须引用资料

**真实根因**：默认 source-qa/v2 使用三态 completeness，但没有“无需外部资料”的回答依据类别。把所有 `answered` 都要求来源，不适用于纯算术/追问；此外零授权文档时在生成前直接返回资料不足。

**改动**：

- `backend/app/services/source_qa_contract.py:freeze,validate_frozen,generation_system,parse_answer`：新增随请求冻结的 `source-qa-self-contained/v1`，允许模型按完整语义选 `basis=self_contained`。范围限定非临床、自包含计算/逻辑/语言/普通交谈；医学、药学、患者判断及外部资料事实明确禁止该类别。没有关键词路由。该类别不允许引用；资料回答仍按原合同要求本轮真实来源，未声明无需资料的 `answered` 仍必须有来源。
- `backend/app/services/source_qa_service.py:generation_messages,parse_with_name_fallback,execute_source_qa,finish`：贯通冻结策略、类别与持久化。新策略下零文档也允许生成；零文档不发检索/补查。不带新策略的历史冻结请求保留旧行为。

**测试**：新 `AnswerContractTests` 通过实际 generation loop 的 mock stream 验证 `2+3等于几 → 5 → 再乘2 → 10`，第二轮保留历史，零来源/零引用；真实 loop 中无来源医学 `answered` 经一次纠正仍拒绝发布；旧策略拒绝新类别、自包含禁止带引用、资料回答的引用要求保持。

**遗留/证明边界**：无需资料的语义分类由生成模型承担，宿主验证类别、冻结策略及引用身份；本路径原本就标 `semantic_review=not_performed`，没有新增或冒称独立语义审核。离线 mock 证明合同与执行路径，不能证明真实模型永不误分类；医学/药学不得选此类别是生成合同的硬要求。未把提示测试写成真实模型医学安全评测。

## 5. 来源加页码引用被格式门误拒绝

**真实根因**：报告两次原始输出都是 `[S1, P16]` / `[S9, P4]`；来源引用号是否存在与引文格式不同是两件事。旧 parser 只接受 `[S数字]`，纠正反馈仅报格式错误，未必促使模型去掉页码。已读 `clinical-citation-format-check.json` 与 parser/retry 代码。

**改动**：`backend/app/services/source_qa_contract.py:parse_answer` 在已有 citation normalization 路径严格解析 `[S数字, P数字]`，必须存在本轮 S 且页码等于该交付单元 `page_no`/`page`；未知、缺页码、错页码、模糊形式仍失败。核对后转为既有 `[S数字]`，保留 `citation_normalizations` 审计；输出仍使用宿主真实页码。`generation_system` 同时在新冻结策略下明确只输出单一 S 格式；旧 `SYSTEM` 基础文本保留不变。没有扩大来源到整份文献其他页。

**测试**：新合同测试验证两个正确形式均规范化、错误/未知/缺页码拒绝、旧未开启 normalization 的路径仍拒绝；实际生成循环对合法带页码引用一次调用即可发布，无需赌重试。

**遗留**：原报告未附完整交付 bundle，不能仅凭坏 token 声称远端 P16/P4 已核实相符；上线后真实 bundle 若不符将继续拒绝。引用身份/页码真实不等于独立证明整个医学结论语义成立。

## 本轮不修的报告第 5、6 条

**病历用药事实遗漏**：`record-search.json` 与 `record-facts-summary.json` 显示第 2 页可读医嘱存在，`medication_order=0`，`2:blocks:3` 为 COVERAGE_MISSING、邻近单元 COVERAGE_INVALID。当前 `patient_record_facts` 对 outcome 缺失、`extracted` 无对应候选、候选/覆盖串入和维度错误分别拒绝；保留其他合格事实所以可以 `published` 但有 failed 单元。根因已定位为 observation 组输出与宿主覆盖合同不一致，不是 UI 隐藏或 OCR 无医嘱。仅这些持久化错误不能区分“outcome 缺失”与“声明 extracted 却无有效候选”等同错误码分支；原始模型候选/receipt 需另行核对，本轮不编造更细根因。问答索引 `running/chunk_count=0` 与第 1 条锁链一致，非重新问答可解决。

**旧任务自动恢复 CheckViolation**：`final-diagnostics.json` 中同会话一条旧 turn 有 runtime_run_id 且 projection_failed，另一条无 run_id、provisioning、state_version=150696。`agent_runtime_reconciler._reconcile_projection_failed_chat_turns` 先按有 run_id 的失败 turn 选会话；`agent_runtime_chat_adapter.reconcile_session` 再展开该会话所有非 terminal turn，从而带入无 run_id 的旧兄弟行，重新 dispatch。失败分支尝试无 run_id 的 `projection_failed`，违反 `ck_chat_agent_turn_runtime_identity`。重复派发/恢复造成旧行状态版本增长；快照只能证明行变化，不能重建每一次字段变化。报告把会话选择和 turn 身份混在一起的部分已校正。本轮不修改恢复 owner、约束或旧数据。

## Now / Later / Not needed

- Now：以上 5 项最小修复、离线回归及两个指定测试入口。
- Later：中间机部署后原场景复测；合格模型的真实创建/PPI/普通问答与医学分类验证；事实遗漏和旧任务恢复另立目标修复。
- Not needed：新基础设施、全局模型策略切换、引用语义审核架构重做、大规模模型 benchmark。

## 验收结果

| 验证 | 实际结果 | 日志 |
|---|---|---|
| 新缺陷回归 + 旧请求/共用循环定向检查 | 48 项，0 失败/错误 | `/tmp/middlefix-compat-final.log` |
| `scripts/acceptance/run_platform_acceptance.sh`，最终串行运行 | 828 项，0 失败、0 错误、0 跳过；exit 0；162.781s | `/tmp/middlefix-acceptance-serial.log` |
| `scripts/test-all.sh` 后端 | 13,558 项，0 失败/错误，114 跳过；13,444 项通过；780.594s | `/tmp/middlefix-full-final.log` |
| 同一全量脚本 HMAC proxy | 3 passed，0.08s；全量脚本 exit 0 | 同上 |
| `git diff --check` | exit 0 | 最终工作区检查 |

全量 114 个跳过沿用仓库条件：显式 PG opt-in、缺失历史/私有真实资料或原始模型 capture pack、已退役路径、Docker/Node 编译条件，以及沙箱无法取得 OS ps 进程元数据等。未把跳过项当成已验证，也未为了减少跳过数量启用真实模型或接入业务库。对应逐项 skip 原因保存在全量日志。

验证过程中发现并关闭 3 个旧兼容性测试问题：模拟旧冻结请求的夹具需移除新增策略字段；共享 KB/病历 prompt 断言需传新增策略。保留旧 SYSTEM 基础文本与 HEAD 字节相同；48 项定向检查通过后重跑完整脚本。另一次并行验收中，既有 0.10s 子运行超时用例将两个子项都判超时；生产代码和该测试均未修改，改为串行重跑后此用例和整个 828 项清单通过。负载影响是结合时限和运行条件的解释，不能由一次复跑证明其唯一原因。

执行命令（工作区根目录）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_middlefix_full_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/middlefix-full-final-isolation \
bash scripts/test-all.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_middlefix_20261008_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/middlefix-acceptance-serial-isolation \
bash scripts/acceptance/run_platform_acceptance.sh
```

两个进程的 `database-connections.log` 各自只有对应 TEST_PG_DSN 的库名；`nonlocal-attempts.log` 均为 0 行。Proxy 测试只访问其私有 aiohttp 测试应用的 health，不调用模型或业务 API。

**测试库清理**：两个脚本进程均退出后，通过维护库 `postgres` 执行普通 `DROP DATABASE`（未使用 FORCE）删除 `yxdp2_middlefix_20261008_test` 与 `yxdp2_middlefix_full_20261008_test`；随后查询 `pg_database` 对这两个名字返回 **0 rows**。未删除任何业务库。

**最终 Git 状态**：仍为 `fix/middle-test-defects`，HEAD 仍为 `a466fbbb44acaadb12270abb70e9df387a4c400b`，index 无 staged diff；仅本轮源码、测试、offline_manifest 和本文未提交。既有 `.codex-out/` 未动。没有 commit/push、SSH、业务服务重启、真实模型调用或业务库写入。

**READY**：本轮 5 项修复及离线交付完成。中间机实际部署/锁解除、真实模型场景复测与两项明确不修的问题不属于本次已执行结果。
