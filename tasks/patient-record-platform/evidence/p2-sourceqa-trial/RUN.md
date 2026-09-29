# Claude 执行说明：病历 Source QA 试验

> 2026-09-28 fix2：当前第二轮结束后，文书切片 v2 的重建与复跑请按 [fix2/RUN.md](fix2/RUN.md) 执行。其阅读/切片说明覆盖本文旧 v1 说明；不要覆盖前轮结果。

状态：实现与离线回归已交付；真实索引、PG/Qdrant 隔离、浏览器交互和 30×2 效果尚未执行。Codex 没有连接 `pharmacy_review_prp_dev`、调用真实模型、读取 `.env`/金标、提交或切换分支。初次标准 unittest 加载试图绑定测试 Redis 端口，被沙箱拒绝；后续专用入口完全禁止网络、数据库、子进程和敏感文件读取。

## 0. 固定环境和边界

工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，基线 `ce0964d0a`。保留现场其他 dirty 文件，不提交、不部署。真实运行只用既有病历隔离开发环境；浏览器脚本固定 `http://127.0.0.1:3100`，不要改成主系统地址。数据库和 `QDRANT_COLLECTION` 必须与该隔离 API 相同，不能沿用主系统 collection。

在 Claude 的既有隔离开发环境中准备 Python（此 worktree 无 `.venv`，可复用主 checkout 的依赖解释器，但 **PYTHONPATH 和 cwd 必须指向本 worktree**）：

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPATH="$PWD/backend"
```

给**病历隔离 API 进程和索引命令**注入以下配置，并按现有隔离环境管理方式使之生效。这里不提供主栈启停命令，不修改全局模型路由：

- `PATIENT_RECORD_QA_ENGINE=source_qa`（撤回试验：unset 或 `six_step`；已接受请求继续被冻结的引擎）。
- `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS`：逗号分隔的精确 base URL 白名单，包括当前 embedding base（为空时实际使用 LLM base）、Qdrant base，以及启用的 remote reranker base。尾部 `/` 可省略；空值拒绝传输。此配置只被病历分支读取，不能借用“作答模型允许外传”来授权其他端点。
- registry 中唯一启用的 chat 模型 `qwen3.8-27b`，provider 启用，现有病历 `patient_record_processing_policy.model` 允许它的精确 endpoint。试验运行时选择该模型、thinking off、禁止 fallback，不写 routing。若同名有多个启用 provider，先明确选择，不能默认任选。
- 不需要修改 `default_agent_turn_v1` 或 `document_rag_answerability` 路由；本试验不执行 enhanced 的 answerability/general-answer。`PATIENT_RECORD_QA_COMPARISON_MODEL` 不影响试验，结果始终为 qwen。
- embedding/reranker仍使用现有检索配置；索引阶段拒绝 placeholder 向量。查询时 embedding/重排降级会落 trace；有降级的批次要单列，不能当作完整语义检索实验。

## 1. 离线回归

```sh
"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py \
  backend.tests.unit.test_patient_record_sourceqa_isolation \
  backend.tests.unit.test_patient_record_sourceqa_trial
```

已有 `trial-tests.log`、`regression-tests.log`、`frontend-tests.log`、`typecheck.log`。离线入口用 `YXDP2_TEST_MODE=1` 跳过 `.env`，并绕过仓库会启 Redis/连接测试 DB 的通用 bootstrap。不要直接用普通 unittest 包入口来声称仍是离线执行。

## 2. 为五个固定版本建索引

用 `prp_member_a` 的真实 user_id 设置 `PRP_OWNER_ID`（从现有测试账号/API 取，不把密码写到日志）。索引需要原有第二层转录可读；不重新 OCR、不重做第三层分类。

| 样本 | encounter_id | version_id |
|---|---|---|
| s1 | 89114c3d-dfdc-44f8-85e1-cf91d5a6c576 | 4f2d10ca-71a4-4c76-90a3-e3aae6fd8823 |
| s4 | f7a34229-41e9-47e2-940f-983311cc393c | 9f89575d-cac2-46bf-9f61-7c88a581281e |
| s5 | 59463571-b047-492c-b0ea-b82e3768d6f9 | 9542cb05-3e08-4009-be48-9bff945c23f6 |
| s2 | 385a258f-54e9-4e60-9d75-4014b242968a | fa25d58b-b212-4fa5-bd70-055359418865 |
| s3 | aab07e27-14aa-4ac0-afd3-6cb459a216f1 | 668c8462-31ab-481b-8038-4d56790549b5 |

```sh
"$PRP_PY" scripts/patient_record_sourceqa_index.py --user-id "$PRP_OWNER_ID" \
  --version-id 4f2d10ca-71a4-4c76-90a3-e3aae6fd8823 \
  --version-id 9f89575d-cac2-46bf-9f61-7c88a581281e \
  --version-id 9542cb05-3e08-4009-be48-9bff945c23f6 \
  --version-id fa25d58b-b212-4fa5-bd70-055359418865 \
  --version-id 668c8462-31ab-481b-8038-4d56790549b5 \
  > tasks/patient-record-platform/evidence/p2-sourceqa-trial/index-results.jsonl
```

这是显式有副作用的索引步骤：写 PG 的 `source_scope=patient_record`、开发 Qdrant collection 和 ready 登记；会调用 embedding，**不调用生成模型**。不写 kb_documents/kb_chunks。同一内容可重复运行，失败后无新的 ready 指针；残留向量不能通过当前身份和原文核验。版本作废即被授权拒绝，不等待删除；新上传单独索引且旧会话不换版；合并不扩大到其他版本。

## 3. 固定 30 题 × 2（不额外调题）

复用原 run-dev6，已增加 `all` 与 `EXPECT_ENGINE` 校验。输出仍是 `Q01-r1.json` 等、`result.result` 持久化返回格式；新增 `engine, answer_body, citations, model_route, calls, retrieval_traces`。脚本遇到错误引擎/模型会先保存该次结果再中止，禁止混入六步答案。

```sh
export EXPECT_ENGINE=source_qa
export ALLOW_HOLDOUT=1
export OUT_DIR="$PWD/tasks/patient-record-platform/evidence/p2-sourceqa-trial/results/"
RUN_TAG=r1 node tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs all
RUN_TAG=r2 node tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs all
```

每题新建会话并绑定表中固定版本。不要以补跑好结果覆盖坏结果；技术失败、超时、降级也保留。确认 60 个结果文件、每题 r1/r2、全部模型 qwen、无跨版 citation；`model_route.task=patient_record_source_qa_v1`，thinking off。

## 4. 真实隔离探针（必须补跑）

从结果中取 s1 和另一个就诊（如 s4）的 `result.result.qa_run_id`，并取另一个真实测试账号 user_id：

```sh
"$PRP_PY" scripts/patient_record_sourceqa_verify.py \
  --run-id "$PRP_S1_QA_RUN_ID" --other-run-id "$PRP_S4_QA_RUN_ID" \
  --other-user-id "$PRP_OTHER_USER_ID" \
  > tasks/patient-record-platform/evidence/p2-sourceqa-trial/live-isolation.json
```

探针读取已存向量，不调用 embedding 或生成模型。检查正向绑定能召回、FTS 其他 scope 空、Qdrant KB scope 空、普通 KB 显式/全局范围均不返回病历、跨会话/就诊版本与其他用户拒绝、作废拒绝。

**探针会在一个事务里暂时置 s1 版本为 voided，验证后 rollback，并用新事务确认恢复 active。** 应在没有并发病历操作时运行；不永久作废固定版本。任何失败中止后都先核对版本 active，不能继续跑评分掩盖隔离失败。此真实探针未由 Codex 执行。

另外在浏览器查看一条电子病历和一条扫描病历：正文、S 引用、页码、逐字原文、扫描提示、看原页；刷新历史与断线轮询能恢复同一结果；取消不发布后续正文。用普通知识库资料问答跑既有小型回归问题，确认路由和结果展示保持原行为。离线回归不能替代这一步。

## 5. 评分（仅 Claude 可以读取金标）

```sh
"$PRP_PY" tasks/patient-record-platform/evaluation/phase2/prescore.py \
  tasks/patient-record-platform/evidence/p2-sourceqa-trial/results \
  tasks/patient-record-platform/evidence/p2-sourceqa-trial/prescore.json \
  --answer-text-only \
  > tasks/patient-record-platform/evidence/p2-sourceqa-trial/prescore.txt
```

评分支持正文+引用：按正文中每个引用簇拆回答项，只绑定该簇 S 原文，缺失/未知引用不计；**引用原文里存在但正文没回答的事实不计命中**。旧 facts 格式不变。为公平比较，用同一个 `--answer-text-only` 参数对原 27B 两次结果重新预评分，不重新调用模型。历史 68%/19% 的口径包含字段与摘录，不能把新正文口径直接和它相减。

报告按电子/扫描、dev/holdout、叙述/诊断/医嘱清单/检验/生命体征/时序比较拆开，逐题取两次较差命中数；同时报 60 次终态/耗时、限定语拒绝次数、引用错误、扫描提示、语义或重排降级。保留所有原始失败与 gaps。预评分是字符串匹配，不是语义或临床结论；限定语、数值所属对象、列表遗漏仍由 Claude 对照原页核查。

## 已知试验限制

- 复用 Source QA 原预算：180 秒、最多 3 次生成、一次补查、24KB/3 次阅读。不会读全长病历。
- 父级读取是同第二层文书中命中前后各两个单元，外加同页相邻单元；不把整个文书一次塞进模型。没有第二层结构时仅同页邻接。
- 表格按已有物理 `table_text` 原文读取，不支持 canonical 精确列筛选 `kind=table`，不猜表格列。超大单元不截断，跳过并记读取缺口。
- 限定语 gate 要求原文中的限定短句连同对象在引用语句中保留，故合法的同义改写/窄范围概括也可能被拒绝；拒绝率须单报。这是安全底线的保守代价，不是模型本身召回率。
- 不执行独立模型语义核验；不能把来源 hash/引用成功当作所有答案语义均正确。
