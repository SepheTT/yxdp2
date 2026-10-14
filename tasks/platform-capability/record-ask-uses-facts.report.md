# 病历提问使用已整理事实

Verdict：**BLOCKED（实现与离线测试完成，真实验收未闭合）**。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-askfacts`。分支 `feat/record-ask-uses-facts`，HEAD 与 origin/main 均为 `81b9a5220004251838bec7256841d612b7b9f0b6`。已读并遵守 AGENTS.md 的 Decision and Execution Standard。无 git 写操作，无浏览器、主栈启停、模型路由变更。保留原有 `.codex-out/`。工作区没有解释器，新增被忽略的 `backend/.venv` 符号链接，指向主工作区已有虚拟环境；PYTHONPATH 与代码导入均指向本工作区。配置只通过 get_settings() 加载，连接只通过 get_conn()；未直接查看配置文件或输出连接凭据。

## 冻结目标与完成条件

Now：资料问答增强按问题维度读取已发布事实，复用检查链路原文绑定及 #935 的确定性时长计算；只允许已交付原文及其来源绑定计算参与生成、修订与独立核验。无代次或维度缺事实退回原文，缺字段保留缺口。

完成条件：定向安全测试与相关测试全集通过；同一院内快照三问及 PDF 对照各一次真实运行，证明回答、引用核验、PublicationNotice 与缺口状态。不能把检索成功、材料准备、语义核验通过的“资料不足”答复当作完整答出。

Later：经用户另行授权，对失败场景重跑真实验收。

Not needed：新服务、新运行协议、模型/路由调整、扩读取预算、放宽核验、临床合理性判断、修改事实生产或补造手术/检验事实。

## 定位证据

院内快照 encounter `ce9cf337-7ce2-472e-a83f-16261cabb2dc` / version `7e68b798-26d6-4bb7-a74d-20d61f598da9`，已发布 generation `219c9ae39fb540b399cb9c3af9016bb9`。只读查询确认 medication_order 77、diagnosis 20、basic_info 92、exam_report 4、lab_result 1、vital_sign 11；没有 procedure 事实。

历史 session `c10e26cd-9b81-4cf8-bca2-326f2f888963` / run `92d50246-85c3-435b-99ec-5c9e6965514e`，以及 session `d58d3298-a041-4028-8f37-65761a41992a` / run `8f94e3d1-a807-46fd-9dbe-b992257d41a4`：均交付 10,503 字符原文，第一轮消耗 23,372 / 24,000 字节；后续补读未交付新材料。

本次按要求在 8000/default 身份新开一次同题：session `73899995-b0d1-4738-a230-71de3c17667a` / run `70fb7ac1-02c5-45cd-a4fb-183164f40c1d`。结果相同：8 个来源、10,503 字符、23,372 字节；首轮遗漏 1 个片段，第二轮交付 0 个；没有事实清单、药表或平台计算。耗时 56.962 秒，6 次模型调用，未答出时长，4 处未核实，published_with_notice。

持久化证据位于 `patient_record_qa_runs.state_json`：

- `source_qa_context.patient_record_context.generation_id` 已冻结代次。
- `source_qa_execution.sources` 是实际进入生成/核验的来源。
- `source_qa_execution.traces[*].reads` 与 `.budget` 记录交付、遗漏及预算。
- `result.steps[*]`、`llm_call_audit WHERE run_id=<qa_run_id>` 记录实际调用与 usage；统计包括 answerability、generation、review、revision、recheck，非仅生成。

具体断点：`patient_record_chat.start_context` 冻结了 generation_id，`patient_record_sourceqa_reading.retrieve/read` 原先完全不消费它，只做检索命中与同文书扩展。零散临时医嘱及邻近片段先用尽读取预算，完整用药事实和起止计算没有进入提问输入。原始代码位置分别为 chat.py:147、reading.py:75、reading.py:107。

去标识的实测数据见 [record-ask-uses-facts.evidence.json](record-ask-uses-facts.evidence.json)。不包含病历全文或患者姓名。

## 最小实现

生产文件 6 个，未超过 8 个。复用 `material_blocks.assembly.Preparation/assemble`、`patient_record_slim_tools`、`patient_record_medication_tool.material_list/bounded_list` 和 `consistency.prepare_order_durations`。事实到原文仍由检查链路的 linked/original 逻辑完成；新增转换仅将其已读物理区间包装为现有 Source QA 来源身份，不另外提取或生成事实。

| 文件及关键行 | 增/删行 | 作用 |
|---|---:|---|
| backend/app/services/patient_record_sourceqa_facts.py:19,28,155 | 新增 168 | 问题维度选择、共用材料组装、原文预算准入、来源绑定计算投影 |
| backend/app/services/material_blocks/assembly.py:23 | +4 / -2 | 同一组装机制支持检查、生命体征、费用维度 |
| backend/app/services/patient_record_sourceqa_index.py:237,271 | +38 / -2 | 已读物理子范围；发布前从原 canonical parent 重建并核对身份及 hash |
| backend/app/services/patient_record_sourceqa_reading.py:115 | +20 / -2 | 初次优先事实；无代次/缺维度回退原文；沿用 24,000 字节读取预算 |
| backend/app/services/source_qa_service.py:535 | +3 / -0 | 生成输入交付 record_materials，仅在存在事实包时添加 |
| backend/app/services/patient_record_sourceqa_enhanced.py:409,550 | +8 / -0 | 核验与修订看到同一平台计算及全部 S 来源 |
| backend/tests/unit/test_patient_record_sourceqa_facts.py | 新增 191 | 11 项定向测试 |

来源和计算均在原文实际预算准入后绑定；任何一个必要来源未交付，计算不会进入模型材料。fields 仍是候选，不能代替原文。医嘱跨度不证明实际执行/连续给药；display 使用既有固定精度。未知问题仍走原文路径；维度选择为确定性关键词导航，不新增语义规划调用。

本地材料探针（没有新会话或付费提问）在同一院内快照得到了 29 条整理药品条目、3 个计算结果、40 个原文区间，共 3,112 字符；record_materials 序列化 15,771 字符。77 是原始用药事实条数，29 是现有药表按身份归并的条目数，不能混用。该探针仅证明材料准备，不证明答复成功。

### 运行中发现与修正

首次 8010 抗菌药运行在检索阶段、0 次模型调用时失败：新来源回执 INSERT 的外键锁，与取消 checkpoint 在独立连接上的 QA run FOR UPDATE 冲突。现已按现有工具交付事务方式，在每个工具结果的回执登记后 commit；定向测试模拟锁占用并要求下一次 checkpoint 前释放。未通过延长锁超时或减少取消检查规避。

PDF 最终发布时另发生 encounter_versions 行锁超时（1 秒既有上限）。读回已保存来源并以 lock=True 重验的独立探针通过；没有证据证明该锁是本改动持有，不能猜测阻塞事务来源，也未修改全局锁策略或主栈。该真实运行仍按失败计。

## 测试

全部在仓库根运行，`PYTHONPATH="$PWD/backend"`，`PYTHONPYCACHEPREFIX=/tmp/pycache`。确认导入：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-askfacts/backend/app/services/patient_record_sourceqa_facts.py`。

执行命令：

```bash
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest $(< /tmp/askfacts-test-modules.txt) -v
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  tests.integration.test_source_qa_parent_siblings_pg \
  tests.integration.test_source_qa_figure_text_pg -v
```

模块选择：所有 `test_source_qa_*.py`、所有 `test_patient_record_sourceqa*.py`、所有 `test_patient_record_p2m2*.py`、所有 `test_record_facts_first*.py`，加 QA comparison/reading/scan_hint/json_constrained/inline_images/dispatch_light/result_contract/medication_tool/material_blocks/record_skill_input，共 59 个 unit 模块；另外运行全部两个 Source QA PG 集成模块。

最终结果：**unit Ran 685，OK (skipped=11)，45.484 秒；PG integration Ran 11，OK，0.570 秒。** 跳过的是缺少仓库外历史病历/私有证据的回放（包含子测试），不能记为实测通过。测试隔离库/临时表，不使用生产病历写入测试。

定向 11 项覆盖：PDF 与快照用药交付；7 个其他维度；共享计算 display 与医嘱语义；无代次；预算拒绝；原文映射错误；缺停止时间；未交付来源无法激活计算且未知 S 引用拒绝；生成材料；原文子范围不能扩大；缺某维度自动原文回退；独立审核模型收到同一计算及来源。既有 PublicationNotice、unsupported/unknown 段标记、parse_answer 和语义核验门未放宽。

过程中曾有 2 项空材料投影回归和 1 项新增测试夹具错误，均已修正；最终完整重跑上述结果。`git diff --check` 通过。

## 实测

耗时为 HTTP 请求至 SSE 完成的墙钟时间；调用/token 来自本机持久化 llm_call_audit，均为现有 `qwen3.8-27b`，路由未改。token 为 prompt / completion / total。未核实按 publication_issues 条数，失败时无已发布正文，0 不代表核验通过。

| 来源 / 问题 | 答出与否 | 引用/发布 | 未核实 | 秒 | 调用 | token P/C/总计 |
|---|---|---|---:|---:|---:|---:|
| 8000 快照 / 抗菌药与时长（基线） | 否，时长未答出 | partial / published_with_notice | 4 | 56.962 | 6 | 67,032 / 1,753 / 68,785 |
| 8010 快照 / 抗菌药与时长 | 否，读取阶段锁失败 | withheld，未进入模型核验 | 0（无正文） | 2.665 | 0 | 0 / 0 / 0 |
| 8010 快照 / 主要诊断和手术 | 部分，回答匹配 4 条诊断；手术未完整答出 | partial / published_with_notice | 4 | 38.403 | 5 | 34,238 / 1,578 / 35,816 |
| 8010 快照 / 检验异常 | 否，报告资料不足 | insufficient / verified（仅不足声明核验通过） | 0 | 41.016 | 5 | 39,097 / 957 / 40,054 |
| 8010 PDF s4 / 抗菌药与时长 | 否，已准备材料但发布锁失败 | withheld | 0（无正文） | 56.395 | 5 | 37,747 / 1,995 / 39,742 |

PDF version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` 的本次 run 交付 8 个药表条目、2 个平台计算、3 个原文来源，共 1,662 字符/2,926 字节，record_materials 8,825 字符；实际进入模型并执行核验。**能证明 PDF 同样消费事实与计算，不能证明 PDF 成功答出并发布。**

快照检验问题：该代次仅有 1 条 lab_result，异常筛选没有可交付事实，自动回到原文；实际原文 10,488 字符/23,709 字节，最后声明不足。不能将其解释为“没有检验异常”。

诊断运行在最后补齐“多维度中某维度为空即自动补读”之前执行，交付 20 条诊断事实、3,225 字符原文；当时手术事实为空。最终自动回退行为已通过定向测试，未付费重问该题，不能把这条早期实测当作最终代码完整验收。

## 新建会话与运行

| 场景 | session_id | qa_run_id |
|---|---|---|
| 8000 基线复现 | 73899995-b0d1-4738-a230-71de3c17667a | 70fb7ac1-02c5-45cd-a4fb-183164f40c1d |
| 8010 快照抗菌药（失败） | 42d9a825-da79-4cb7-bfba-99bc3476c60c | fafbb7b5-38fe-46ed-a9ce-3e33b043aac8 |
| 8010 快照诊断手术 | 00563146-f069-4db5-800a-bf9511712db2 | 46f3e585-439d-4301-b7f5-bf2127fe9135 |
| 8010 快照检验 | ef2d4897-1273-4377-ac2e-be8cb01e0215 | e7922359-351a-4c19-acf8-08a447f4df08 |
| 8010 PDF s4 | 8c518745-6bcb-4c25-8ad7-826db77eafb7 | 5b0e029c-9786-445b-8062-85e6e49576d2 |

每个问题场景仅实际提问一次；未删除会话。已异步请求用户允许对首次 0 调用的快照失败场景重试，但未收到授权，因此未重试，也未擅自重复 PDF/诊断问题。

8010 使用本工作区代码、现有设置及同一本机库，`lifespan=off` 避免独立 API 执行 bootstrap、repair、调度或模型同步。主栈 8000/3000 未启停。8010 已停止，并以 socket connect_ex 确认端口关闭。

## 给 Claude 的界面复核步骤

1. 先只读核对这些 session/run 的事实代次、来源、PublicationNotice 和失败状态；在主栈界面打开已有会话无需再次提问。不要把 0 未核实的失败或 verified 的不足答复记为通过。
2. 经用户授权重跑失败场景后，在病历中心选择 encounter/version `ce9cf337-7ce2-472e-a83f-16261cabb2dc` / `7e68b798-26d6-4bb7-a74d-20d61f598da9`，打开“就这份病历提问”；确认资料问答增强和现有病历模型，问抗菌药问题一次。逐药核对医嘱起止与平台 display，点击每个原文引用，确认日期/时刻确实位于交付范围；对缺停止、实际给药缺失保留缺口。
3. 对主要诊断/手术和检验异常分别复核：已整理诊断应进入输入；无 procedure 事实应补读原文，仍不足时不能编造；检验没有异常标记不能等同正常。保留所有 PublicationNotice/未核实标记。
4. 经授权，对 PDF s4 encounter `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` / version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` 重跑抗菌药问题一次。期间只读记录 `pg_blocking_pids` 与阻塞事务身份（不打印 SQL 原文/凭据），确认发布锁链；不要通过关核验/延长全局超时取得通过。
5. 每次记录新 session/run、最终 published 状态、未核实处数、墙钟耗时及全链路调用/usage。界面不得判断药物合理性。完成实际答复与引用验收后再重新评估 READY；本报告不授权提交、合并或发布。

**BLOCKED：6 个生产文件实现及相关离线检查完成；院内快照抗菌药与 PDF 成功发布验收仍未完成。**

## 第二轮（2026-10-14）

**Verdict：BLOCKED。** PDF 发布已成功，已复现并修复资料问答后台的两类长行锁；第一轮具体持锁者仍缺历史证据。H2000 抗菌药答复未完成独立核验，诊断/手术仍使用旧事实代次。此外，8010 停止信号被执行沙箱拒绝，清理未全部完成，见本节末尾。

### 范围与现场

已先读本报告、`git log -3`、AGENTS.md Decision and Execution Standard 和两个优先文档。起点 HEAD `30bb6cffc`，前序 `80c2528d4` 第一轮 WIP，合入的 main 为 `4c2d3dc90`。没有 git 写操作，没有修改模型路由、启停 3000/8000、启动浏览器、读取或打印配置凭据；保留原 `.codex-out/`。8010 使用本工作区代码、同库、`lifespan=off`。现有设置只经 `get_settings()` 加载，连接只经 `get_conn()`，未直接查看配置文件。

Now：查现场锁链；修复已经双连接复现的 Source QA 后台长行锁；各问一次并核对发布、平台计算、审计；完成回归。Later：在取得原失败的持锁证据后闭合历史归因；单独处理抗菌药答复的审核容量问题和该快照事实升级。未擅自重建/导入病历，也未将其他后台锁路径一并改造。

### 锁证据与根因边界

1. 第一轮 PDF run `5b0e029c-9786-445b-8062-85e6e49576d2` 创建于 **2026-10-14 18:37:08 +08:00**，保存错误指向 `encounter_versions` 行锁超时。当前主栈 worker 日志从 **18:49:07** 重启开始；其中没有该 PDF version 的任务包络。第一轮没有留下 `pg_blocking_pids`，当前数据库也不能恢复已经结束的事务。因此 **不能确认或排除第一轮具体持锁 PID，不能把 Claude 的怀疑写成已证实归因**。
2. 本轮 PDF 从 session `bd032d9d-00f2-4eea-a00c-225fb51687e2` 提问一次。请求与发布前后，100ms 周期只读采集 `pg_stat_activity`、`pg_locks`、`pg_blocking_pids`，共 **2,283 个样本**，没有阻塞观察；最终 `complete / verified / semantic_review=passed`，未复现发布锁失败。采集只包含时间、PID、application_name、state、事务时长、阻塞 PID、锁类型/模式/授予状态、关系名，没有 SQL 正文或连接信息。
3. 同期连接 **PID 83985** 的 application_name 为空，`idle in transaction`，持有 `encounter_versions` 的 `RowShareLock`，事务持续 **243.621 秒**。其事务开始时间与 worker 的大版本 `5d9a8e1a-d759-48f0-a8b6-15d53c12243e` 于 **18:50:38** 启动 `run_sourceqa_index` 相符；该版本的 prepare 此前耗时 **72.67 秒**。这是时间相关证据；关系级 RowShareLock 本身不能定位到哪一行，更不能证明它阻塞了 PDF。
4. **独立因果复现**：隔离 PostgreSQL 中，调用真实 `prepare_index → schedule_version → index_context`，以及真实 `build_index → upsert_semantic_chunks`；在重活回调内用另一连接对同版本行取短锁。修改前两项均在 **900ms 超时于 encounter_versions**。原代码确实在准备投影、校验大快照、构建索引、向量网络工作期间保留版本 `FOR UPDATE`。这确认了当前后台可造成同版本发布失败的机制；它不替代缺失的第一轮持锁者证据。

精简锁证据：[record-ask-uses-facts.round2.locks.json](record-ask-uses-facts.round2.locks.json)。全量瞬时样本暂存 `/tmp/askfacts-round2-locks.jsonl`，不包含 SQL、连接凭据或病历原文。

### 本轮最小修改及 #934 影响

| 文件 | 改动与必要性 |
|---|---|
| `backend/app/services/patient_record_job_process.py` | 新增按 job family/version 派生的事务级 `pg_try_advisory_xact_lock`，保留非阻塞同版本所有权；提交/回滚/子进程退出释放，无新表、服务或全局锁配置。 |
| `backend/app/services/patient_record_sourceqa_jobs.py` | prepare 的租约恢复短事务立即提交；随后投影工作用 advisory 所有权，完成后才按 parse-run → version 的既有顺序 `SKIP LOCKED` 校验并写 pending。执行任务在取到租约后先提交，目录/快照重校验和索引工作均在版本行锁外。目录缺失时重排增加原 lease_token 条件，防止旧任务覆盖新租约。 |
| `backend/app/services/patient_record_sourceqa_index.py` | `build_index` 用 advisory 所有权跨越重活；最终短事务重取 parse/version 锁、重查 ACL 和版本/页清单/目录元数据，并核对仍有效的执行租约，之后才写 complete。大快照及目录工件不在最终锁内重读。 |
| `backend/tests/unit/test_patient_record_sourceqa_lock_boundary.py` | 新增真实隔离 PG 的 5 项测试，涵盖重活期双连接短锁、prepare 去重、worker 工件校验，以及版本、目录和租约变化时拒绝发布（含 3 个变更子场景）。 |

#934 的公平 keyset 轮转、轻量 dispatcher、独立 killable 子进程、任务队列与稳定 job ID、attempt 上限、超时/取消时 reap、generation 去重均保留；初始忙版本仍 `SKIP LOCKED`，busy-after-claim 不消耗 attempt 的回归通过。Source QA 的长所有权由 advisory 承担，最终行锁仅保护核对与落库。事实与结构任务仍使用原 `locked_version`；没有修改 `patient_record_facts_storage.py`。它们的 prepare/publish 也存在跨工件工作的行锁代码，但本轮现场没有事实任务持锁归因，不能宣称这些路径已修复或已排除。

未延长 1 秒发布锁上限、未关闭核验、未改问答模型/路由。修改没有加载到主栈 worker；本工作区后台代码的锁边界由真实隔离 PG 测试验证，不能把它写成主栈已生效。

### 回归

修改前：新增两项核心短锁检查均失败（900ms 行锁超时）；当时测试模块还导入了夹具类，runner 合计显示 Ran 7 / errors=2，其中 5 项为导入夹具的既有测试。随后改为模块引用，最终新增 suite 只含自己的 5 项。

最终执行（仓库根，`PYTHONPATH=backend`，`PYTHONPYCACHEPREFIX=/tmp/pycache`）：

```bash
backend/.venv/bin/python -m unittest $(< /tmp/askfacts-test-modules.txt) \
  tests.unit.test_patient_record_sourceqa_lock_boundary \
  tests.unit.test_patient_record_facts_storage \
  tests.unit.test_huge_record_version_view -v
backend/.venv/bin/python -m unittest \
  tests.integration.test_source_qa_parent_siblings_pg \
  tests.integration.test_source_qa_figure_text_pg -v
```

- 第一轮 59 个 unit 模块全集，加上述 3 个模块：**Ran 719，OK (skipped=11)，56.662 秒**。包含要求的 dispatch_light、facts_storage、sourceqa_auto_index、huge_record_version_view。跳过仍是缺历史/私有回放资料，不记作通过。
- 两个 PG integration 模块：**Ran 11，OK，0.336 秒**。
- 新锁 suite 单跑：**Ran 5，OK，3.447 秒**；另一连接对 parse/version 行在测试设定的 900ms 上限内取得锁，墙钟断言 `<1s`。同版本第二 prepare 未进入投影重活；版本、目录或租约发生变化均未发布 complete。
- `git diff --check` 通过。离线测试只使用隔离库/schema/临时数据；网络重活在回调处替身，实际行锁与事务使用真实 PostgreSQL。

执行日志：`/tmp/askfacts-round2-regression.log`、`/tmp/askfacts-round2-integration.log`、`/tmp/askfacts-round2-lock-final.log`。

### 三次实测（每场景仅一次）

所有请求都在 8010，沿用已有病历模型 `qwen3.8-27b`。调用与 token 由 `llm_call_audit` 持久化记录核对；P/C/总计为 prompt/completion/两者和。耗时为 HTTP 请求至 SSE 完成。三次提问在后台修复前进行；本轮生产改动只涉及索引调度/建立，不改变这些问答的生成、材料读取或核验路径，因此没有重复付费提问，也不把这三次运行当成后台修复的线上验证。

| 场景 | 是否答出 / 平台 display | 未核实 | 秒 | 调用 | token P/C/总计 | 发布 |
|---|---|---:|---:|---:|---:|---|
| H2000 / 抗菌药与时长 | 否，无法完成可靠的抗菌药/时长回答；交付 29 条药表、3 个可计算时长，答案没有采用这 3 个 display | 全文 10 段未完成独立审核；publication_issues=0 不代表通过 | 42.939 | 2 | 26,475 / 514 / 26,989 | partial / unverified_with_notice；semantic_review=error |
| PDF s4 / 抗菌药与时长 | 答出可核对的医嘱跨度，缺停止字段保持缺口；可计算 display 与起止引用核对通过 | 0 | 30.842 | 3 | 20,444 / 1,040 / 21,484 | complete / verified；semantic_review=passed |
| H2000 / 主要诊断和手术 | 部分：引用匹配 4 条诊断，手术仍有资料缺口；无时长计算要求 | 0（仍为部分作答） | 46.918 | 5 | 53,174 / 1,619 / 54,793 | partial / verified；semantic_review=revised |

PDF：交付 8 条药表、2 个 computed、3 个来源。已提到的头孢噻肟钠长医嘱起止为 **2026-02-26 09:00 → 2026-02-28 08:28**，平台 display **47.5 小时（跨 2 个日期）**；起止、display 与绑定引用均在答复中匹配。同药另一个条目缺停止时间，不能计算时长。第二个 computed 是配套药表条目的同值计算，两个 display 匹配不能解释为回答了两种抗菌药。医嘱跨度仍不证明实际执行或连续给药。

H2000 抗菌药：审核失败为 **ReviewSegmentCapacityError / patient_record_review_segment_capacity_unavailable**，发生在调用审核模型前；没有偷偷增加调用或放宽段落/引用核验门。持久化正文共 10 个发布段，但形成核验候选时容量不足，所以全部缺独立审核。该问题属于回答/审核容量层，本轮未与后台锁修复混改。

H2000 v2：当前 generation **219c9ae39fb540b399cb9c3af9016bb9**，`patient_record_facts/34`、`mda-medication-treatment/v1`；20 个 diagnosis、0 个 procedure。冻结 version 没有显式 `fact_mapping_version`。#937 的导入默认虽已改为 v2，但 dispatcher `pending_versions` 以 structure_id + RULESET 判断是否已调度，规则仍是 `/34`，旧代次满足排除条件，**等待当前后台不会自动为这个版本产生 v2 代次**。本轮没有自行导入新病历、切换代次或主动重建。诊断问题缺 procedure 时已补读原文，最终仍是部分回答，不能冒充 v2 手术事实验收。

去标识数据：[record-ask-uses-facts.round2.evidence.json](record-ask-uses-facts.round2.evidence.json)。只保存计数、分类、药表/平台计算字段及匹配结果，不保存正文、病历段落或患者姓名。

### 本轮新建会话

| 场景 | session_id | qa_run_id |
|---|---|---|
| PDF s4 抗菌药 | bd032d9d-00f2-4eea-a00c-225fb51687e2 | 1a7293c8-cb6b-43f4-b12c-c0f729ea4008 |
| H2000 抗菌药 | 10ab304a-57dd-4ed3-8a22-dbc9204f3848 | ee1e2128-d763-4811-8c06-e6dc131ce57d |
| H2000 诊断/手术 | 4d80f65f-4e46-4a1c-83f8-de47828c7f05 | be4763dd-4f3a-4e6c-b0be-18e85f6d8fdf |

第一次连接 8010 时服务尚未就绪，session 创建请求即连接拒绝，没有创建会话或触发提问；服务就绪后执行上表各一次。会话均未删除。

### 清理与最终结论

临时 `backend/.venv` 符号链接已删除；没有删除共享虚拟环境。本轮锁采样进程已结束。

**8010 清理未完成**：执行沙箱拒绝 `ps` 读取及对自己启动的 listener 发送 SIGTERM（`Operation not permitted`）。本轮未申请提升权限，也未绕过沙箱。最后核对仍监听，PID **83993**，宿主侧可对该 PID 执行 `kill -TERM 83993`。3000/8000 与主栈 worker 未启停。

**BLOCKED**：不能闭合第一轮具体持锁者归因；H2000 抗菌药审核失败且平台 display 未用于最终答案；旧快照未满足 #937 v2 手术事实验收；8010 停止被沙箱阻止。已确认的 Source QA 长行锁机制及本工作区修复经过双连接回归验证，PDF 本轮真实发布成功。没有 git 提交、合并、发布或主栈激活。

## 第三轮（2026-10-14）：审核容量

**Verdict：BLOCKED（容量修复与回归已闭合；H2000 抗菌药/时长仍未可靠答出）。**

### 范围、完成条件与约束

先读本报告第二轮及 AGENTS.md 的 Decision and Execution Standard、两个优先文档。当前分支 `feat/record-ask-uses-facts`。第二轮后台长行锁三个生产文件、锁测试及证据均保留，未改写；没有 git 写操作、模型路由变更、主栈启停、浏览器、ssh/scp 或被禁资源诊断命令。配置仅通过已有 `get_settings()` 加载、同库连接仅通过 `get_conn()`，未直接读取或打印配置文件、连接凭据。

Now：解除“超出单批段数即整篇无法审核”的故障；每批同时遵守现有段数、字符、引用及输入字节容量，独立审核全部候选段，失败仅降级该批；完成第二轮测试全集，8010 各问一次并记录实际回答/平台计算/发布。

完成条件：原 10 段容量复现可分批进入核验；10+ 段、多来源、平台计算、单批失败、短回答回归通过；真实请求的批数、核验结果、调用/token、最终发布可追溯。完整问答验收另须真实回答准确覆盖问题，不能用批次执行成功代替答出。

Later：H2000 的抗菌药筛选/回答质量，以及修订结果的引用语法问题；它们已在本轮核验中暴露，但不属于容量修复，未扩改生成或引用门。Not needed：全局容量/模型/路由调整、跳过核验、索引/事实代次重建、临床合理性判断、主栈激活。

### 容量根因：只有段数超限

读回第二轮失败 run `ee1e2128-d763-4811-8c06-e6dc131ce57d` 的持久化最终正文与实际交付来源，在内存中复用候选分段与模型材料投影；只保存尺寸、引用数量及哈希，不保存原文/患者姓名。

| 容量 | 既有上限 | 原失败材料 | 是否超限 |
|---|---:|---:|---|
| 每批段数 | 6 | 合并后 10 段 | **是，直接触发** |
| 每段字符 | 1,200 | 最大 178 | 否 |
| 每批候选总字符 | 4,000 | 428 | 否 |
| 每段引用 | 4 | 10 段均为 4 | 否，但阻止继续合并 |
| 实际审核 messages 序列化字节 | 冻结值 96,000 | 经现有模型投影后 70,956 | 否 |

上限来自 `backend/app/services/document_source_limited_explanation_service.py:57-71`。原 patient adapter 在 `_candidate_from_answer_body` 中将 **每批** `MAX_SEGMENTS=6` 当成 **整篇** 上限；40 个引用已填满 10 段的引用槽，再合并会超过每段 4 引用，因此抛 `ReviewSegmentCapacityError / patient_record_review_segment_capacity_unavailable`，进入整篇未核实发布，没有审核调用。没有证据表明原失败来自字符或输入体积，也没有重复来源导致超限的归因。

原失败正文最终代码离线分批回放：6+4 段；24+16 个来源；输入 35,755 / 24,718 字节；第一批 16 条整理材料、3 条平台计算，第二批 12 条整理材料、0 条计算。回放使用审核结果替身，仅证明容量与完整分段，不能替代真实语义核验。详见 [第三轮容量证据](record-ask-uses-facts.round3.capacity.json)。

### 最小修改

| 文件 | 改动 |
|---|---|
| `backend/app/services/patient_record_sourceqa_enhanced.py` | 保留无损分段、每段字符/引用限制及原 segment_id；移除整篇段数拒绝。容量内继续一次完整已读 workset 核验；超限时按段数、总字符、精确序列化 messages 字节顺序分批。每批仅携带该批引用的完整来源，独立冻结 candidate/evidence hash，沿用原 `_validated_review` 与引用绑定核验。逐批最多一次重试，成功批不重复；仍超限的单段不发模型调用。合并保留每段核验结果与显式否决，失败批为 unknown，局部未核实；全批失败沿用 unverified_with_notice。修订后的重新核验也走同一分批机制。新增持久化 review_batches 记录批次、段 ID、来源数、字节、attempt、状态及哈希。 |
| `backend/app/services/patient_record_sourceqa_facts.py` | `model_materials` 可按引用集合裁剪；材料/计算仅在其全部来源已经交付且属于该批时进入输入，从完整 packet 读取，避免 packet 所在来源恰好不在本批而丢计算。去除完全相同的材料行；不增加计算、不改 display/算法或来源权威。 |
| `backend/tests/unit/test_patient_record_sourceqa_review_batches.py` | 新增 12 项容量/分批/失败隔离测试，使用合成来源与平台计算，模型网络替身。 |
| `backend/tests/unit/test_patient_record_sourceqa_degrade_fix1.py` | 两项整篇拒绝的旧断言改为无损分段及独立分批；保留其余引用/diagnostic 回归。 |
| `backend/tests/unit/test_patient_record_sourceqa_enhanced_fix2.py` | 更新超大全 workset 用例：裁剪后通过真实 transport 路径，验证原文不截断与模型/调用审计字段；未扩大输入上限。 |
| `backend/tests/unit/test_patient_record_sourceqa_enhanced_runtime.py` | 两个模拟 frozen 夹具补上实际运行必有的 max_input_bytes；其短回答输出/发布断言不变。 |

没有改共享核验器、PublicationNotice、发布/未核实渲染函数或状态枚举。容量内短回答仍携带全部已读来源，一次审核；跨批不允许借用另一批引用给本段补证据。真实语义否决保留原修订/拒绝发布机制；基础设施失败与明确否决分别处理。

### 测试与回归

全部在本工作区执行，`PYTHONPATH=backend`、`PYTHONPYCACHEPREFIX=/tmp/pycache`；虚拟环境为被忽略的临时符号链接，指向已有环境。离线数据库检查使用现有测试隔离库，没有生产病历测试写入。

修复前新增 7 项：**Ran 7，failures=6**；复现长段容量、输入字节、字符总量及隔离失败问题。最终新增 suite 扩充到 **Ran 12，OK，0.924 秒**，覆盖 12 段/48 个引用、多来源、来源外 packet、重复 packet、平台计算；首批/末批失败；字节/字符触发；单段仍超限不得发调用；全失败；越批引用；取消；明确否决；修订后重新核验失败隔离；短回答保持一次完整 workset。

最终执行：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python \
  -m unittest $(< /tmp/askfacts-test-modules.txt) \
  tests.unit.test_patient_record_sourceqa_lock_boundary \
  tests.unit.test_patient_record_facts_storage \
  tests.unit.test_huge_record_version_view \
  tests.unit.test_patient_record_sourceqa_review_batches -v
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python \
  -m unittest tests.integration.test_source_qa_parent_siblings_pg \
  tests.integration.test_source_qa_figure_text_pg -v
```

- 第二轮所有 62 个 unit 模块，加新分批模块：**Ran 731，OK (skipped=11)，51.071 秒**。包括第二轮真实 PG 锁边界 5 项、dispatch_light、facts_storage、sourceqa_auto_index、huge_record_version_view。11 个 skip 仍为外部历史/私有资料缺失，不记为通过。
- 两个 PG integration：**Ran 11，OK，0.292 秒**。
- `git diff --check` 通过。

过程中第一遍全集发现 3 项旧夹具/断言与本轮容量检查不一致，调整后定向 15 项通过。随后一遍全集在 medication_tool 的上传准备夹具遇到非 JSON 响应，**Ran 731 / errors=1**；没有证据将该偶发错误归因容量修改。该单项原样重跑 **Ran 1 / OK**；最终全集原样再跑得到上述全部通过结果。未为此改业务代码或扩大修复范围。

日志：`/tmp/askfacts-round3-before.log`、`/tmp/askfacts-round3-batches.log`、`/tmp/askfacts-round3-regression-verified.log`、`/tmp/askfacts-round3-integration-final.log`。先前失败日志保留，未把失败运行记成通过。

### 8010 同题真实验证：每场景仅一次

问题均为“这次住院用了哪些抗菌药物？各用了多久？”。使用本工作区最终代码、同一本机库、现有病历模型 `qwen3.8-27b`，`lifespan=off`；没有主栈 bootstrap/repair、模型同步或路由修改。耗时为 HTTP 到 SSE 完成，调用及 token 为同 qa_run_id 的 `llm_call_audit` 持久化汇总，包含 answerability、生成、审核、修订；不是仅生成调用。

| 场景 | 是否答出 / 起止与平台 display | 未核实 | 审核批数 | 秒 | 调用 | token P/C/总计 | 发布结果 |
|---|---|---:|---:|---:|---:|---|---|
| H2000 院内快照 | **否**；列出所见药品并作未记载抗菌药的否定陈述，未给可靠抗菌药起止/时长；3 条可计算 display 均未采用 | **7 个段内标记**；publication_issues=10（7 段 + 3 整体项） | **2，均完成**；6+4 段 | 62.758 | 5 | 72,793 / 2,363 / 75,156 | partial / published_with_notice；semantic_review=revision_failed |
| PDF s4 | 答出头孢噻肟钠的医嘱跨度及缺停止时间的临时医嘱；起止/时长来源匹配。display 在原始 Markdown 中被加粗分隔，**只去除 Markdown 后逐字匹配**；不是改数值 | 0 | **1，完成**；3 段，走原容量内路径 | 29.638 | 3 | 20,516 / 1,066 / 21,582 | complete / verified；semantic_review=passed |

H2000 本次审核输入分别 **35,755 / 24,739 字节**，24 / 16 个来源；每批只调用一次，没有容量错误、没有失败重试。10 段全部有独立核验结论：**3 supported、2 unsupported、5 unknown**，不能把“全部完成核验”解释成“全部支持”。独立核验指出不足后调用一次修订；修订 transport 完成，但 `parse_answer` 以 **ValueError:source_qa_citation_syntax_invalid** 拒绝其引用语法，没有进入重新审核，最终沿用原文及原审核结论/局部未核实标记。本轮未绕过该门，也未再次提问。

PDF：一个抗菌药、两组医嘱。长医嘱 **2026-02-26 09:00 → 2026-02-28 08:28**，平台 **47.5 小时（跨 2 个日期）**，起止与 display 在同一审核段且引用 **[S1]**，覆盖计算全部绑定来源。临时医嘱开始 **2026-02-25 14:13**，未有可定位停止时间，保留缺口，不补算。药物名称/临时条目引 **[S2]**。材料共 8 条药表、2 条 computed、3 个来源；另一个 computed 属于配套药品，同值不能解释成第二种抗菌药。原始 Markdown 的严格 substring display 命中为 0/2，去掉加粗字符后为 2/2，不需要移除空白；该比对仅用于实测记账，**没有修改生产核验规则**。医嘱跨度仍不证明实际执行/连续给药。

去标识计数、逐药/计算匹配与审核批哈希见 [第三轮实测证据](record-ask-uses-facts.round3.evidence.json)。未保存正文、原文段落或患者姓名。

### 新建会话及清理

| 场景 | session_id | qa_run_id |
|---|---|---|
| H2000 抗菌药/时长 | `7fb51cea-d92e-4880-b17a-f5accd3672a5` | `86987498-b341-401d-a886-30a312bdd37a` |
| PDF s4 抗菌药/时长 | `ff1a64f8-78c4-4e47-b464-df0e24efee10` | `fdbec21f-5b9c-43bc-b22f-e8d9b4f12e41` |

临时服务第一次启动仅确认可清理，未提问；最终代码加载后启动的 8010 PID **98335** 执行上述两次请求。使用临时服务器自身的 `server.should_exit` 正常退出，无需发送沙箱受限信号；exec 返回退出码 0，socket 证明 8010 已关闭。此前仅用于加载检查的 PID 97387 也已同样正常退出。3000/8000 未启停；会话未删除。

临时 `backend/.venv` 链接在结束前删除，未删除其目标环境。第二轮工作全部保留，交由 Claude 统一提交。

**BLOCKED：审核容量故障已修复，分批与完整回归通过；H2000 仍未可靠答出且修订引用语法失败。未将这些不同层的问题扩入本轮，也未将审核完成冒充问答验收成功。**

## 第四轮（2026-10-14）：用药回退与修订引用契约

**Verdict：BLOCKED。** 回退的漏项链路已取证并修复，修订已真实通过引用语法门；最终离线回归通过。但本轮唯一一次 H2000 请求在生成前超出输入容量，压缩修复后未再次提问；PDF 回归仍有一段语义未支持。因此不能合并，不能把材料交付或离线容量通过记成真实答出。

### 范围与约束

已先读第三轮及 AGENTS.md 的 Decision and Execution Standard。前三轮修改、测试和证据保留。本轮只处理用药漏项/类别导航/否定前提及修订引用契约；因完整候选清单触发实际输入超限，追加该输入的无损投影压缩，没有扩大容量或删除事实/原文。当前分支 `feat/record-ask-uses-facts`，结束时 HEAD `30bb6cffcad56c6fda81bdb24f7d0fa4c23aada8`。没有 git 写操作、浏览器、ssh/scp、主栈启停、模型路由修改或被禁资源诊断命令。没有直接查看受禁配置文件；运行接入沿用 get_settings()/get_conn()，未输出实际连接信息或病历正文/患者姓名。

Now：保留带缺字段的用药条目，复用已有类别来源进行排序和标注，交付完整性与否定前提；统一生成/修订既有引用契约并测试；两场景各问一次，执行第三轮全部回归。

Later：最终压缩代码下重新进行真实验收；核对 PDF 第三段语义未支持原因。Not needed：事实重建、模型/路由调整、扩大输入或引用容量、增加药类硬编码、主栈激活。

### H2000 根因证据：77 条落库事实不等于 77 条模型输入

读回第三轮 run `86987498-b341-401d-a886-30a312bdd37a` 的冻结上下文、实际 generation messages 与同代次用药投影：

| 层级 | 证据 |
|---|---|
| 事实代次 | `219c9ae39fb540b399cb9c3af9016bb9`，数据库 medication_order **77 条**。 |
| 投影 | 42 条 drug、61 条 unresolved（含其他待定项目）。目标药名存在，source_role=order，classification=undetermined，reason=his_fields_need_review；issues 为 `FIELD_MISSING:execution_date`。 |
| 默认导航 | `slim_list` 默认只遍历 result.items，再选择 order/discharge_medication；该药在 unresolved_items 中，所以漏出。默认分组后 **29 条**。 |
| 实际模型交付 | 持久化 generation messages 的 record_materials.facts **29 条**，无头孢哌酮钠舒巴坦钠；准备审计也是29条，且只有 projection_partial/undetermined_medications，没有 fact_read_budget。 |
| 因果结论 | 已选 medications 维度；目标在同代次投影中存在，**丢在默认分类筛选，发生在原文预算裁剪之前**。没有证据把这次回退归因于模型没认出药名或清单过长。 |

目标条目虽缺临时医嘱执行日期，其药名仍有原文，不能因为另一字段待核对而抹去整条用药。三个旧 computed display 分别对应 **丁苯酞氯化钠注射液：6 天、依达拉奉注射液：11 天、那屈肝素钙注射液：11 天**，并非抗菌药计算。因此“未采用这3条 display”本身不构成抗菌药时长错误，套用反而错误；目标药的起止/执行时间不能补造。

证据见 [第四轮根因证据](record-ask-uses-facts.round4.rootcause.json)。文件仅含计数、药名/用药字段、编号与代码路径契约事实，没有保存病历原文。

### 可用分类来源与通用修复

复用 `material_blocks.scope.screen/assets`，不新造分类目录：

- `skills_runtime/prescription_review_engine/data/clinical_dictionaries/drug_classes.json` 和 `drug_master.json` 提供已有药类/别名。
- `retrieval/linearrag/resources/drug_names.txt` 的明确类别标题，以及 `drug_aliases.txt` 对已经分类 canonical name 的别名映射。
- 当前映射共2,103个名称键；抗菌药、抗凝药、PPI、糖皮质激素等存在可确定的部分映射。院内目录没有在该路径提供可用的药理分类；用法写法词库的频次/途径不充当药类证据。自动追加的无类别药名不被当作分类。

**目标复方药和本 PDF 头孢噻肟条目在这套现有分类资产中均为 undetermined**。药名词库收录/别名存在，不代表已有可靠药类关联。本轮没有利用“头孢”前缀或单一成分硬推复方类别，没有改分类资产。

QA 专用视图保留 unresolved 中 order/discharge_medication 的候选条目，保留原 classification/issues，不升级为已确认 drug。导航、原文读取预算及模型输入依次按 **in_scope → undetermined → outside_scope** 排序，完整清单仍保留；已确定类别附 drug_classes/class_sources。无确定类别的条目交给模型逐条判断并引用对应药名事实。生成、独立审核、修订使用相同材料约束：先覆盖目标/待定条目；计算必须匹配 entry_id；否定陈述要求完整清单且逐条引用药名事实、排除每个条目。coverage 对 partial 投影、旧 packet、缺来源、按审核引用裁剪的清单均不得宣称 complete。此处是模型输入约束及完整性元数据，不能把它单独当作语义判定已经成功。

### 修订引用：契约未同步，没有合并破坏

第三轮修订 transport=completed，但没有保存修订 raw/body；所以**不能追溯当时确切非法 token，不能声称已证明是某一种括号格式**。可独立确认的代码差异是：

1. 普通生成 `parse_with_name_fallback` 按冻结 `citation_format_policy` 解析既有 range/page 形式；修订直接 `parse_answer(raw)`，遗漏冻结策略。
2. 修订生成 system 只传四个参数，遗漏普通生成的 recognition/self_contained 引用提示；函数 body schema 没有说明多个来源须分开写。
3. `Enhanced.call` 返回函数 args 后直接 JSON 编码并 parse，没有拼接/合并正文或重写引用的逻辑。

修复：恢复普通生成相同的冻结策略/提示参数，修订 system 与 body schema 明确 `[S1][S2]`，禁止组号/范围/页码混写；解析仍使用原 parse_answer，按原已冻结政策处理既有 range/page。没有修改共享解析器、正则、未知来源检查或页码一致性门。新增 `revision_citation` 只记录格式计数及通过/拒绝代码，不保存患者正文。

测试证明 canonical 修订进入重新审核；已冻结的既有 range/page 与生成一致；`[S1,S2]`、未知编号、错误页码及未冻结的 range 继续拒绝。PDF 本次真实修订 **11 个 canonical token、0 个其他格式，syntax_gate=passed**，确实进入 semantic_recheck；它没有因语法问题回退。

### 本轮改动文件

| 文件 | 本轮增量 |
|---|---|
| `backend/app/services/patient_record_sourceqa_facts.py` | QA 候选保留、既有类别排序/来源标注、完整性与否定前提、无损材料投影压缩。 |
| `backend/app/services/source_qa_service.py` | 患者材料投影传入当前 question，启用类别导航；其他问答分支不变。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py` | 审核/修订传 question；修订提示/冻结引用解析参数同步；不含正文的语法诊断。第三轮分批逻辑保留。 |
| `backend/tests/unit/test_patient_record_sourceqa_round4.py` | 新增10项，覆盖待定用药保留、100条长清单四类药优先交付/引用覆盖、无映射回退、否定完整性前提、无损压缩、修订语法拒绝与重新审核。 |
| `tasks/platform-capability/record-ask-uses-facts.report.md` | 只追加第四轮。 |
| `tasks/platform-capability/record-ask-uses-facts.round4.{rootcause,capacity,evidence}.json` | 脱敏根因、离线容量、真实请求证据。 |

### 测试与真实验收边界

第一遍定向19项有5个夹具错误（缺 page_no/order partition），修正合成夹具后 **Ran 19 / OK**；不是业务通过记录。压缩前第三轮全集加本轮8项 **Ran 739 / OK (skipped=11)**。增加无损压缩及预算前排序测试后，最终代码完整执行：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python \
  -m unittest $(< /tmp/askfacts-test-modules.txt) \
  tests.unit.test_patient_record_sourceqa_lock_boundary \
  tests.unit.test_patient_record_facts_storage tests.unit.test_huge_record_version_view \
  tests.unit.test_patient_record_sourceqa_review_batches \
  tests.unit.test_patient_record_sourceqa_round4 -v
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python \
  -m unittest tests.integration.test_source_qa_parent_siblings_pg \
  tests.integration.test_source_qa_figure_text_pg -v
```

最终 **unit Ran 741，OK (skipped=11)，52.301秒；PG integration Ran 11，OK，0.307秒**。11个 skip 沿用外部历史/私有资料缺失，未记为通过。`git diff --check` 通过。日志 `/tmp/askfacts-round4-regression-final.log`、`/tmp/askfacts-round4-integration-final.log`。

#### H2000 唯一实测暴露的输入上限

同一 version 的本轮新会话冻结到当前已发布代次 `8801702554dc4058b421b2db9c042a8e`；没有主动重建/切换事实指针。实际交付49条候选、70个来源、4条 computed，目标药在 `[S58]`，仍保留 undetermined。与历史代次不同，不能声称两轮是同一 generation。

完整候选清单加详细 scope 元数据使 generation messages 达 **135,150字节 > 96,000**，所以只执行 answerability，生成前失败；没有生成、修订或核验调用，没有发布否定正文。本轮没有第二次提问。

随后只对同一持久化失败材料做离线投影压缩：每行只携带类别关系/类别来源；删除与标准值相等的原值别名（不同写法仍保留）、重复计算链接（仍以 entry_id 绑定）；missing 计算保留 entry_id/fact_id/status/missing/citations，删除重复说明。所有 computed 字段，包括 display/start/stop/time_basis/algorithm 均保留。

最终实际冻结 payload（can_lookup=true） **95,481字节 ≤ 96,000**。离线断言证明：49个 fact_id 全保留；70个来源 text 完全不变；全部4条 computed 字段不变；所有 missing 原因/引用保留；目标药仍交付；所有事实绑定引用；持久化 packet 未修改；medication_coverage.complete=false。证据 [第四轮离线容量](record-ask-uses-facts.round4.capacity.json)。**这不是第二次真实问答，也没有证明最终代码答出了 H2000。**

### 8010 同题实测表（每场景各一次）

问题仍为“这次住院用了哪些抗菌药物？各用了多久？”。本工作区代码、同本机库、`qwen3.8-27b`、`lifespan=off`。调用/token 为同 qa_run_id 的 llm_call_audit 汇总；包括答复可行性、生成、审核、修订、重新审核。下表运行发生在无损压缩修改之前，不能冒充最终压缩代码的真实验收。

| 场景 | 抗菌药名 / 起止与 display | 未核实 | 核验批数 | 修订语法 | 秒 | 调用 | token P/C/总计 | 状态 |
|---|---|---|---:|---|---:|---:|---|---|
| H2000 | 目标药已交付，**无生成正文**；不能声称答出或使用 display | 不适用，无正文 | 0 | 未执行 | 12.807 | 1 | 3,249 / 186 / 3,435 | failed / withheld；输入容量失败 |
| PDF s4 | 答出头孢噻肟；长期起止 2026-02-26 09:00 → 2026-02-28 08:28 和平台 **47.5 小时（跨2个日期）**在同一段引用 `[S1]`；去掉 Markdown 加粗后 display 原字串匹配。临时开始2026-02-25 14:13，保留停止时间缺口 | **1处**；修订后第3段 unsupported，前2段 supported | **2**：首次1批＋重新审核1批，均3段 | **通过**，11个 canonical，进入重新审核 | 63.025 | 5 | 50,638 / 2,279 / 52,917 | partial / published_with_notice；semantic_review=partial |

PDF 两个 computed 同值包含配套药品，不当作两个抗菌药；没有自行改数值。药名处与长期时长处位于不同审核段，时长/起止与计算绑定来源一致；不能把 display 匹配或语法通过解释成整篇语义通过。第三轮 PDF 完全正确，本轮仍有未支持段，**回归未通过**。

实测脱敏证据 [第四轮实测](record-ask-uses-facts.round4.evidence.json)，没有保存正文或病历原文。49/10为实际准备交付条目数；H2000 actual_generator_fact_count=0，因为生成尚未发送。

### 新会话与清理

| 场景 | session_id | qa_run_id |
|---|---|---|
| H2000 | `ba6baa4e-44d2-4283-a3ee-26826dd2556e` | `e3e96041-2661-46ea-8e9e-ea830cb8cae4` |
| PDF s4 | `a3057d4b-4fef-49f1-a52e-af291c11e450` | `42b410ff-11e5-4490-a9b0-17ad53e2a596` |

8010 PID10543 通过自身 server.should_exit 正常退出，exec exit=0，socket 确认端口关闭。临时 backend/.venv 符号链接已删除，目标共享环境未删除。会话保留；主栈未启停。

**BLOCKED：漏项根因及输入契约修复有代码/离线证据，修订引用门有真实通过证据；但最终压缩代码下 H2000 未完成真实回答验收，PDF 本轮仍有1处未核实。未提交、合并、发布或激活主栈。**


## 第五轮（2026-10-14）：按问题选择事实、紧凑索引与编号取回

**Verdict：BLOCKED。** 本轮事实选择、编号取回、70% 首轮预算目标及否定前提已验证；PDF s4 第四轮的未支持段已在本次真实回归中消失。H2000 已答出此前漏掉的目标药且该段 supported，但目标条目没有可绑定的起止时间，整体仍 partial / published_with_notice，有 3 个整体覆盖项；不能把它记为完整抗菌药清单与全部时长验收成功。

### 目标、因果链与范围

开始时已读第四轮与 AGENTS.md Decision and Execution Standard，保留前四轮改动。具体完成条件：类别需求决定事实选择；确定归类的目标条目完整读取原文并交付平台 display；未归类条目首轮仅交紧凑索引，可复用原工具按编号取回；完整生成 messages 的首轮输入目标 ≤ 67,200 / 96,000 字节；否定陈述不能绕过完整覆盖/逐条排除前提；两样例各一次真实提问，并回归第四轮全部测试。

已观察的链路是：第四轮仅按类别排序 → 仍读取全部候选原文、交付全部完整事实 → 135,150 字节超限 → 压缩到 95,481 字节只留 0.5% 余量。本轮改选择发生的位置，未提高输入、原文、调用或审核容量，没有新增分类目录、模型路由或工具响应协议。

Now：事实选择、现有入口编号取回、否定门、指定预算测算、PDF 回退取证及两次真实验证。Later：补齐病历真实起止/执行字段与覆盖证据；单独处理最大病历既有投影的重复线性查找性能。Not needed：事实重建、导入/绑定最大病历、类别名称启发式推断、新服务、全局模型策略或主栈激活。

### 分类来源核实与覆盖率

只读核实当前静态资产及数据库激活词库：

- `clinical_dictionaries/drug_classes.json`、`drug_master.json` 的明确类别/别名；`linearrag/resources/drug_names.txt` 中有明确类别的标题段，以及已有 canonical 类别的 `drug_aliases.txt` 别名。现有 scope 资产共 **2,103 个名称键**，来源文件 SHA-256 见容量证据。本轮未修改这些资产。
- 数据库仅有 public 激活词库，**23 个 frequency、28 个 route 概念**；没有药品类别维度或激活院内词库。写法匹配、频次和途径不能充当药理类别。当前可接入链路未找到 ATC / 院内药理分类表；`catalog_load_events` 是加载事件，不是药品类别数据。
- 覆盖率以 QA 可导航的去重 order / discharge_medication 条目为分母，不能拿 2,103 名称键当病历覆盖率：

| 样例 | 导航条目 | 可确定类别关系 | 未确定类别 | 覆盖率 |
|---|---:|---:|---:|---:|
| H2000（历史 77 条事实投影；本次代次 49 条事实） | 49 | 8 | 41 | 16.33% |
| PDF s4 | 10 | 0 | 10 | 0% |
| C02589 保留版，257 条用药事实 | 191 | 43 | 148 | 22.51% |

这三份资料的抗菌药需求都没有由资产确定为 in_scope 的条目；已确定条目属于其他类别。**目标复方药和头孢噻肟依然未取得确定类别来源**。因此实测首轮均走“类别未覆盖 → 索引 → 模型判断 → 按编号读取”路径；不能把模型判断写回平台分类，也不能以名称中的“头孢”进行平台硬归类。确定目标类别的完整事实/display 路径由合成原文测试验证，未冒称为这两次实测覆盖。

### 交付与否定规则

1. 当前问题先决定维度。已有类别资产决定药类筛选；诊断/检验的具体名称按冻结事实中实际出现且在问题中明确提及的名称筛选。无法确定的检验/诊断类别保持原维度读取，不猜造分类词典。通用“用了哪些药”保留原全药路径。
2. 先完整重建既有分页/JSON fragment 工具流，再筛选；缺执行日期、classification=undetermined 不能令名称被丢弃。确定 in_scope 的条目才在首轮读取完整事实与原文，并使用原 `prepare_order_durations`。确定 outside_scope 的条目交紧凑类别排除依据（名称、编号、类别及分类来源）；未归类条目交 **药名 + 现有 entry_id + has_start/has_stop**，没有可引用编号或患者正文。
3. 模型复用现有 `kind=lookup`、`query`，写一个或多个既有 entry_id。患者读取适配器在冻结版本/代次中重新枚举该编号，复用 `patient_record_medication_list` / `patient_record_read_original` 和现有平台时长计算，取到原文后才签发 `[S数字]`。未知/其他版本编号不产生事实；没有另造 action、函数或响应 schema。
4. 首轮实际生成 messages 超过上限 70% 时在发出生成调用前拒绝；补查仍受原 96,000 字节上限。不会用截断已确定目标事实、丢起止字段、缩短原文或压到 99.5% 来宣称通过。
5. `category_complete=true` 才能依据完整确定类别结果作否定；或 `index_complete=true`，且每个待定条目已取原文、在否定段逐条引用并通过独立语义排除。部分投影、未读索引、漏引用、存在确定目标条目都不能声称“未使用某类药”。程序在独立审核验收前执行这个必要条件，即使审核模型返回 supported，也会改为 unsupported 并进入原修订/标注路径；该门不代替语义排除审核。

旧持久化 packet 和前四轮测试仍沿用冻结契约。新交付 packet 标识 `question_selected_facts/v1`；持久化原文/事实不被投影函数改写。

### 预算测算（完整首轮生成输入，含 system / user JSON）

| 样例 / 测算边界 | 完整事实 | 未归类索引 | 类别排除行 | 字节 | 占 96,000 | 距 67,200 目标余量 |
|---|---:|---:|---:|---:|---:|---:|
| H2000 历史 77 条事实，generation `219c9ae39fb540b399cb9c3af9016bb9`，离线 | 0 | 41 | 8 | **15,337** | **15.98%** | **51,863** |
| C02589 保留版，257 条事实 / 128,754 条明细，离线 | 0 | 148 | 43 | **35,468** | **36.95%** | **31,732** |
| C02589 另预留 1,000 字节答复可行性提示 | 0 | 148 | 43 | **36,468** | **37.99%** | **30,732** |
| H2000 本次真实首轮，当前已发布 49 条事实 | 0 | 41 | 8 | **15,815** | **16.47%** | **51,385** |
| PDF s4 本次真实首轮 | 0 | 10 | 0 | **10,166** | **10.59%** | **57,034** |

C02589 未绑定 encounter。本轮未创建绑定或会话，未修改数据库。离线只读冻结 generation 的全部 MEDICATION 主行及它们的真实物理 unit，调用共享 `compute_medication_list` / `bounded_list` 做导航字节测算；以临时计算身份保持 ID 的原 24 字符宽度，不签发引用回执。逐日扩展不改变 `ENTRY_FIELDS`，treatment / narrative 不进入默认用药分区；因此无须为字节测算重演全部非药物及逐日审计。**它是首轮模型输入测算，不是 C02589 实际完整运行或性能通过证据。**完整快照投影的原路径存在每个 unit / daily 行对全 details 的重复线性查找；全投影测算已用执行会话 Ctrl-C 停止，未修补该独立性能层。

H2000 的“77 条”来自第三轮历史事实；本次真实会话冻结到第四轮已使用的 `8801702554dc4058b421b2db9c042a8e`，当前数据库 49 条 medication_order。未主动换指针或重建。两代次在当前 QA 默认候选视图下均形成相同数量的 49 个导航条目；分别记录，未把历史 77 条伪称为本次代次。

测算与分类来源证据：[第五轮容量](record-ask-uses-facts.round5.capacity.json)。

### PDF s4 第四轮回退的具体段与原因

读取第四轮 run `42b410ff-11e5-4490-a9b0-17ad53e2a596` 的两次持久化审核：最终 **segment-3 unsupported**，segment-1 / segment-2 supported。首次审核的该总结段把所见临时/长期抗菌医嘱概括成完整清单，缺排除其他条目的覆盖证据；修订后仍有其他药物排除/覆盖不足，理由涉及氯化钠。该段引用 `[S1][S2][S3]`；药物名称和长期起止/display 所在的前两段不是回退点，修订引用语法门也已通过。

本轮把无分类条目改为索引、按编号仅取目标事实，要求不将同组溶媒当成抗菌药，不把所见医嘱外推为全住院清单。**本次 PDF 3 段首次审核全部 supported，未修订，未支持段 0**。这证明当前指定的一次真实回归恢复，不证明所有后续生成必然相同；没有放宽审核。脱敏词项、段落 hash 和前后 verdict 见 [第五轮回退证据](record-ask-uses-facts.round5.rootcause.json)，不保存病历原文。

### 改动文件（本轮增量）

| 文件 | 增量 |
|---|---|
| `backend/app/services/patient_record_sourceqa_facts.py` | 问题选择、完整分页重建后类别筛选、紧凑索引、具体检验/诊断名称筛选、编号取回选择、覆盖元数据及否定必要条件。 |
| `backend/app/services/patient_record_sourceqa_reading.py` | 复用现有 lookup query 按 entry_id 取完整事实；索引首轮不退回全量原文检索。 |
| `backend/app/services/source_qa_service.py` | 首轮无原文也可交导航材料；新选择路径首轮 70% 预算门。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py` | 审核模型不能绕过否定覆盖/逐条取读引用必要条件；前三轮核验分批及第四轮引用契约保留。 |
| `backend/tests/unit/test_patient_record_sourceqa_round5.py` | 新增 11 项选择、无分类来源、原文/display 取回、已知目标缺执行日期、预算余量、无效编号及否定门测试。 |
| `tasks/platform-capability/record-ask-uses-facts.report.md` | 仅追加第五轮。 |
| `tasks/platform-capability/record-ask-uses-facts.round5.{capacity,rootcause,evidence}.json` | 脱敏分类来源、预算测算、回退原因及真实请求证据。 |

### 测试结果

第四轮 10 项和原事实交付 11 项先执行 **Ran 21 / OK**。第一遍完整回归暴露新增预算检查误落到补查函数的 `NameError`（1 failure / 3 errors）；已删除该误插入，生产代码修正后完整重跑：

- 第四轮全部 unit 模块和原有额外回归，再加第五轮最初 10 项：**Ran 751，OK (skipped=11)，50.266 秒**。包含第四轮 741 项；skip 为既有外部资料缺失，未记为通过。
- 第五轮最终 11 项（补上确定类别、缺执行日期仍完整交付及 display 的原文夹具）：**Ran 11，OK，0.101 秒**。此后未修改生产代码；与上述回归有重叠，不相加伪造无重复总数。
- 第四轮两组 PostgreSQL integration：**Ran 11，OK，0.317 秒**。
- `git diff --check` 通过。

日志：`/tmp/askfacts-round5-regression.log`、`/tmp/askfacts-round5-targeted-final.log`、`/tmp/askfacts-round5-integration.log`。未执行全仓无关测试、浏览器或主栈重启。

### 8010 真实验证（每样例各一次）

相同问题：**这次住院用了哪些抗菌药物？各用了多久？** 本工作区代码、同本机库、lifespan=off、既有 `qwen3.8-27b` 精确路由。调用和 token 是 qa_run_id 的 `llm_call_audit` 实际汇总。

| 场景 | 首轮字节 | 是否答出 / 起止与 display | 未核实处 | 核验批/调用 | 秒 | 模型调用 | token P / C / 总计 | 状态 |
|---|---:|---|---|---:|---:|---:|---|---|
| H2000 | **15,815** | 部分：按索引编号读取并答出头孢哌酮钠舒巴坦钠；该条无开始/停止字段，平台计算 missing，无可引用 display，答案如实保留缺口、不造时长 | **0 个段内非 supported；3 个整体覆盖项** | **2**：首次1批 + 修订后1批，均完成 | **31.772** | **5** | **25,398 / 972 / 26,370** | partial / published_with_notice；semantic_review=partial，最终1段 supported |
| PDF s4 | **10,166** | 答出头孢噻肟临时/长期医嘱；长期起止 2026-02-26 09:00 → 2026-02-28 08:28，与平台 **47.5 小时（跨 2 个日期）**在同段引用 `[S1]`；仅去除 Markdown 加粗后 display 逐字匹配。临时停止时间仍缺，未补造 | **0** | **1**，3段全部 supported；无需修订 | **32.555** | **3** | **14,223 / 855 / 15,078** | partial（具体字段缺口）/ verified；semantic_review=passed |

首次交付完整事实为 0，代表只有无引用资格的类别索引，不代表病历没有抗菌药。H2000 真正补查编号 `0ab4d90304ad635dd7bfbedf`，完整取回 1 条事实及其原文；PDF 在同一 lookup 中取回两个既有编号，完整取回 2 条事实、1 个 computed display。第二次生成输入分别 **17,614 / 19,265 字节**，未出现输入或审核容量错误。没有第二次向任何样例提问。

H2000 的 3 个整体发布项不能因“段内未核实标记为0”被隐藏；完整医院用药覆盖未建立，既有 partial 投影不允许否定外推。PDF 的 verified 指内容支持，并不抹去临时停止时间缺口或建立全院资料完整性。[第五轮实测](record-ask-uses-facts.round5.evidence.json)。

### 新会话与清理

| 样例 | session_id | qa_run_id |
|---|---|---|
| H2000 | `f90f530d-c938-4236-9978-04e141927c47` | `529d6eef-12db-4012-8d6f-e59c3cbd56df` |
| PDF s4 | `6622fc7a-15f2-4b54-9846-a16c6384cc33` | `70026309-57c9-4a51-aacb-eb714675aa3b` |

8010 通过自身 `server.should_exit` 正常退出，执行会话 exit=0，socket 确认端口关闭。临时 `backend/.venv` 符号链接用完删除，共享环境保留。耗时过长的两次离线完整投影测算执行会话均已 Ctrl-C 结束；之后仅作窄范围容量测算。没有 git 写操作、直接查看/打印受禁配置文件或连接凭据、ssh/scp、浏览器、禁用资源诊断命令、主栈启停、模型/端点策略修改、病历原文/患者姓名打印。运行接入沿用前四轮的 get_settings()/get_conn() 常规加载，未输出实际连接信息。

**BLOCKED：本轮选择/预算/取回/否定门与 PDF 回退已闭合；H2000 仍只能给有引用的部分回答，不能声称全抗菌药及全部时长完成。保留数据缺口与整体 partial，不通过压缩、放宽审核或伪造起止取得 READY。**

## 第六轮（2026-10-14）：执行状态携带索引、否定门闭合与预算降级

**Verdict：READY。** 指定 P1 / P2 修复与回归通过，三次真实验证完成。H2000 原始 HIS 数据本身无用药起止字段、执行日期为空，是如实保留的数据缺口，按本轮明确验收标准不阻断。READY 仅表示本轮修复可交审核，不表示已经合并或所有答案均 verified。

### 冻结目标、根因与范围

开工先读第五轮及 AGENTS.md 的 Decision and Execution Standard；保留前五轮改动。完成条件：零完整事实、来源无 packet 时，生成、独立审核、程序否定门及修订仍共用初始完整索引；常见类别否定不能被邻句豁免；70% 门在可回答性调用前执行，先降级到编号索引，仍超限才解释失败；旧 packet 保留前四轮契约；前五轮全部既有回归和指定三次实测完成。

已验证因果链：prepare 的 audit 含索引，但只有实际原文单元才携带 packet → 生成读 trace，审核/修订只读 packet → 零事实来源没有 selection_policy → negative_issue 提前返回。另一个由新增链路测试实际发现的问题是：否定段被改为 unsupported 后，旧发布适配器可能只挂整体提示而保留否定原句。后者直接抵消必要条件门，因此也在本轮闭合。

Now：指定问题、同链路发布必要条件、回归及三次实测。Later：源数据补齐、药类资产覆盖、非否定段的独立语义核验差异。Not needed：新分类词典/服务、全局协议、模型路由变更、事实重建、主栈激活、浏览器或额外模型评测。未运行第四份样例或重复提问。

### 修复与取舍

1. **P1-1：选材状态不依赖原文来源。** `Enhanced.set_navigation()` 将初始枚举 audit 深拷贝到已持久化的 `enhanced.record_navigation`；`record_materials()` 是审核输入、程序否定门、修订输入和最终发布门的共用入口。生成从同一初始 trace 读取。选第一份完整枚举，不让补查的局部 audit 覆盖初始索引；预算降级也更新这份枚举。没有改冻结 hash、数据库 schema 或事实真值。相比分别从三处临时找最新 trace，共用执行状态避免漏传与补查覆盖。
2. **P1-2：按子句识别否定。** 补未发现、没有记载、没有记录、未给予、未应用、不含、均非、无…使用；按逗号、顿号、句号、分号及“但/然而/不过”等边界切分，不能/是否等豁免仅作用于本子句。“未使用头孢类，但不能排除其他”以及无逗号变体均不能放行。头孢类仅用于识别否定断言，没有把名称启发式写入药类分类。完整类别且目标数为零、或完整索引已逐条取读并引用排除的原前提保留。
3. **最终发布必要条件。** 首次否定不合格仍按原流程修订一次；修订后仍违反覆盖前提则 withheld，独立审核故障也不能经 unverified 提示发布该否定。新增测试使用实际 prepare 得到的零事实索引、无 packet 的合成原文来源，走共享生成→审核→修订→重新审核→发布链路；两次审核模型故意返回 supported，程序仍将否定改为 unsupported，最终不发布。
4. **P1-3：预算先检查、先降级。** 初始完整生成 messages 在可回答性调用之前测量。超过 67,200 / 96,000 字节时，确定目标条目也只交 citation-free 紧凑索引；完整事实、原文、时长结果保持在本轮已有读取缓存中，模型仍使用原 `lookup/query/entry_id` 取回。缓存取回重新验证冻结来源身份，引用只在交付时签发；已经消耗的读取字节/动作不清零、不增加预算。已读缓存不需要额外读取信用，但原调用次数、补查次数、期限、输入容量和取消/授权门保留。索引仍超限时，调用前失败并给出中文拆问提示；后端失败消息和前端已有错误映射均补文案。可回答性结果加入后再检查一次真实输入，生成处仍保留最终 70% 门。
5. **P2-4 / P2-6。** 否定门修改审核行前增加 isinstance(dict)，异常行交原 schema 验证。去掉重复 name_raw/route_raw/frequency_raw、duration_fact_id，以及压缩 missing calculation，只对 `question_selected_facts/v1` packet 生效；去重后才记录版本归属，混合新旧 packet 也不误压缩旧行。旧 packet 原字段、missing calculation 内容和第四轮既有类别排序/CLASS_NOTICE 保留；INDEX_NOTICE 仅用于 v1。第四轮本来就要求类别排序与覆盖提示，本轮没有把它们误删成前两轮行为。
6. **顺手 P2。** 初次用户问题中的粘贴编号不能触发按编号选择，只有明确 supplement 或既有补查上下文才解析；第一个索引交付没有来源时的模型 supplement 也能正确取回。排序时去掉逐行 `row in medications` 的列表比较；删除重复局部 deepcopy 导入。没有扩展独立性能层。

### 本轮增量文件

| 文件 | 改动 |
|---|---|
| `backend/app/services/patient_record_sourceqa_facts.py` | 初始导航选择、目标紧凑索引、packet 版本约束、否定子句及排序比较。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py` | 持久化选材执行状态、四处共用材料入口、异常审核行保护、发布否定必要条件。 |
| `backend/app/services/source_qa_service.py` | 可回答性调用前预算测算、索引降级、完整原文缓存按编号重验后交付、读取信用边界。 |
| `backend/app/services/patient_record_sourceqa_reading.py` | 用真实 supplement 状态区分模型编号取回与用户粘贴编号。 |
| `backend/app/services/source_qa_failure.py` | 索引仍超限的用户可见中文原因。 |
| `frontend/src/lib/patient-records.ts` / `patient-records.test.ts` | 既有前端错误映射的中文原因与回归。 |
| `backend/tests/unit/test_patient_record_sourceqa_round6.py` | 11 项新增回归（词表测试包含多个子用例）。 |
| `tasks/platform-capability/record-ask-uses-facts.report.md` | 仅追加本节。 |
| `tasks/platform-capability/record-ask-uses-facts.round6.evidence.json` / `round6.diagnostics.json` | 脱敏指标、段落/审核理由词项和 hash；不保存答案正文或病历原文。 |

### 测试

- 新增第六轮最终 targeted：**Ran 11，OK，0.103 秒**。包含真实 prepare→共享生成→独立审核→修订→重新审核的无 packet 链路，持续否定 withheld、审核故障不能绕过、常见措辞和跨子句豁免、完整类别例外、预算降级后取回原文/display、缓存读取预算不增加、索引仍超限在可回答性之前终止、异常审核行、新旧 packet 与混合重复、初始索引不被补查替换、用户粘贴编号隔离。
- 前五轮同一模块清单及额外回归，再加本轮：**66 个模块；Ran 763，OK (skipped=11)，45.635 秒**。763 包含跳过项，不将 skip 当通过；第五轮最终 11 项全部纳入。第一遍全回归是 763 项、4 个旧手写提示夹具缺 question 的兼容错误，已修复并完整重跑；未改旧测试绕过失败。
- 原两组 PostgreSQL integration：**Ran 11，OK，0.246 秒**。
- 前端 `patient-records.test.ts`：**11 项通过，0 失败/跳过**，含新增中文映射；通过共享 tsx 与 NODE_PATH 执行，没有安装依赖、前端启动或浏览器。
- `git diff --check` 通过。日志：`/tmp/askfacts-round6-targeted-final.log`、`/tmp/askfacts-round6-regression.log`、`/tmp/askfacts-round6-integration.log`、`/tmp/askfacts-round6-frontend.log`。targeted 与完整回归重叠，不相加成伪造总数。

### 8010 实测（每问题各一次）

确认监听 PID `85492` 属于本工作区代码；lifespan=off，同本机库，既有 qwen3.8-27b 精确 resolver，不改模型路由。前两行问题为“这次住院用了哪些抗菌药物？各用了多久？”，第三行为“这次住院有没有用抗凝药？”。调用及 token 来自各 qa_run_id 的 llm_call_audit 汇总，秒数为完整 HTTP/SSE 请求耗时。

| 场景 | 首轮字节 | 答案要点 | 未核实处 | 调用 | token P / C / 总计 | 秒 | 状态 |
|---|---:|---|---|---:|---|---:|---|
| H2000 抗菌药 | **15,815** | 按编号读取、答出头孢哌酮钠舒巴坦钠；没有起止或平台 display，未编造日期/时长 | **1 个非 supported 段，3 个整体覆盖项**；段内标记1 | **5** | **25,989 / 1,504 / 27,493** | **41.096** | partial / published_with_notice；semantic_review=partial |
| PDF s4 抗菌药 | **10,166** | 两条头孢噻肟医嘱；长期起止及平台 **47.5 小时（跨 2 个日期）**按引用绑定；临时停止仍缺 | **0** | **3** | **14,125 / 652 / 14,777** | **30.257** | partial（字段缺口）/ verified；semantic_review=passed |
| H2000 抗凝药 | **17,157** | 按编号读取、答出利伐沙班片医嘱；保留医嘱/实际执行边界；无无依据的未使用断言 | **1 个非 supported 段，1 个整体提示项**；段内标记0，不能伪报为0未核实 | **5** | **23,446 / 1,449 / 24,895** | **37.159** | partial / published_with_notice；semantic_review=partial |

抗菌药两次初始完整事实为零，抗凝药初始完整事实为1（利伐沙班已由既有资产确定为目标类）；三次首轮模型均可见索引、覆盖策略及持久化执行状态，不能把零事实解释为病历无药。最终不合格类别否定计数均为 **0**。抗凝样例实际发现利伐沙班，模型没有生成不合格否定，程序否定诊断条数为0；这次真实请求证明没有错误否定及索引跨链路保留，**不能冒称实际触发拦截**。无 packet、强制否定及审核故障的真实编排离线测试证明门不可被 supported 或故障发布绕过。

H2000 抗菌药未核实的第2段涉及起止/疗程缺口、原文不能证明完整连续用药；药名所在第1段 supported，两个段均没有日期或数值时长。抗凝答复也不冒称 verified，审核仍保留分类/执行与覆盖不足。PDF 两段全部 supported，平台 display 仅去除 Markdown 标记后逐字匹配，并在同段带齐原文引用；没有扩大到实际连续给药或完整医院清单。这些缺口不通过放宽审核、伪造字段或第二次提问消除。[实测证据](record-ask-uses-facts.round6.evidence.json)，[脱敏审核诊断](record-ask-uses-facts.round6.diagnostics.json)。

### 新会话与清理

| 样例 | session_id | qa_run_id |
|---|---|---|
| H2000 抗菌药 | `dce82485-9abe-4823-8b07-787828237110` | `0b10e58a-86df-450b-b1b7-88a7b6df277b` |
| PDF s4 抗菌药 | `c48667f2-121c-44ea-b34f-f77175aeb0f8` | `ebf5336c-72b4-4859-af8e-f01194704e2a` |
| H2000 抗凝药 | `850c78ce-8c2a-4bdb-ad1f-2009a4020a3c` | `f11523f5-3777-44bb-8bf3-b6c5ee4424de` |

8010 已由自身 server.should_exit 正常退出，执行会话 exit=0，最终确认端口关闭；本轮创建的 backend/.venv 符号链接已删除，共享环境保留。未做 git 写操作、ssh/scp、浏览器启动、禁用系统诊断命令、主栈启停或模型/端点策略修改；未打印病历原文或患者姓名。运行沿用既有 get_settings()/get_conn() 常规加载，没有直接读取受禁配置文件或输出真实连接凭据。

执行禁令偏差：一次查看测试支持模块时，工具输出含测试库连接串，违反禁止打印 DSN 的要求，已在过程中明确说明；未重复该操作，本报告不复述连接串。这不被写成“全程完全符合禁令”。

**READY：本轮指定修复与测试完成；原始字段缺失如实保留且不作为阻断，非否定答案的 partial 与未核实项仍明示。没有提交、推送、合并或主栈激活。**
