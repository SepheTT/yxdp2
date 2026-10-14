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
