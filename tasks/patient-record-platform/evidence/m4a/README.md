# M4-A 后端交付证据

范围：事实契约、全量工作清单、来源门禁、内部批次发布、只读接口。未改前端；未提交、推送、切分支或启动应用服务；未运行事实 CLI、真实模型或 OCR。数据库测试仅使用 `pharmacy_review_prp_test` 中临时 schema。

## 表结构

- `encounter_fact_generations`：上传版本、parse_run、structure_id、输入哈希、ruleset/model_name、不可变输入 snapshot、映射缓存、状态、租约、次数、覆盖和失败清单。
- `encounter_fact_work_items`：批次与 work_index 联合主键；文书 ID、输入哈希、完整输入、终态、尝试次数、原因码、逐单元回执和模型审计。覆盖粒度为文字片段／表格原始行，再汇总到输入单元。
- `encounter_facts`：批次与 occurrence_id 联合主键；稳定 fact_id、维度、质量，以及原值、标准化值、日期精度、明确组合和报告分组。相同 fact_id 的重复出现仍有独立 occurrence，不去重。
- `encounter_fact_sources`：批次、occurrence、source_index 联合主键；稳定 source_id、单元／页／行／文书、原文摘录、逐字段片段、内容哈希及坐标能力。允许一条事实的字段来自多个已验证片段。
- `encounter_versions.current_fact_generation_id`：当前已发布批次；与 version_id 一起受复合 FK 约束，不能指向别人的版本。新表名称已核查没有既有定义；初始化和已有 schema 的迁移同步维护。

## 字段契约

字段均先存原文字符串；可选字段没有证据时留空。

| 维度 | 字段 |
|---|---|
| basic_info | name、value、date |
| diagnosis | name、code、category、assertion（原文明示属性） |
| medication_order | name、order_type、start_time、stop_time、dose、unit、route、frequency、combination；没有执行状态字段 |
| lab_result | name、result、unit、reference_range、abnormal_flag、report_time、sampling_time、report_id |
| exam_report | name、findings、conclusion、time、report_id |
| vital_sign | name、value、unit、time |
| procedure | name、date、details（原文明示的操作字段／内容） |

另有 normalized、time_precision（datetime/date/month/unknown）、quality（confirmed/needs_review）、combination_unclear、combination_group、report_group、稳定 fact_id。标准化数值使用十进制字符串避免浮点精度损失；只解析明确数字，单位保留原样，日期仅在明确格式可解析时标准化，不补年、时间或零。

## 工作项与模型调用预算

来源是 M3 已完成文书目录及 M2 阅读视图的选用 `units`。目录角色单元仍进入覆盖，避免遗漏页眉身份；`other_text` 不进入整理。

按文书和处理类型打包；同文书相同表头的跨页片段复用映射。以 10,000 原文字符为打包目标，每项最多 80 个块／行；单个表格行保持完整，不为字符上限截断；超长文字单元按不重叠字符段处理。表格从原始 HTML／原生 rows 读取全部行，不使用阅读界面的 500 行显示截断。row_no 与表头列索引均从 0 开始。每个原始行有唯一回执；表头是上下文，重复带入不产生重复行所有权。

可靠表格：模型只映射表头，规则复制单元格数值；所有列必须被映射、明确声明无相关事实，或交给语义补充。护理文字列独立补充，不让模型复述已映射的数值。结构缺陷／无法对应的行由模型处理并标待核对。电子检验字段分散在不同块时，模型须逐片段引用，不得拼造摘录。

| 样例 | 页数 | 输入单元 | 工作项 | 表头映射 | 叙述窗口 | 预计调用数（不含重试） |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 49 | 1653 | 37 | 4 | 33 | 37–41 |
| 2 | 17 | 201 | 9 | 1 | 8 | 9–10 |
| 3 | 119 | 1562 | 59 | 11 | 40 | 51–70 |

详见 `call-estimates.json`。使用真实 M2 回放和现有 M3 离线语义桩推导；上限按每个表格窗口都另需一次语义补充计算。不是远端实测，也不代表临床事实召回率。模型任务为 `patient_record_fact_table_map_v1`、`patient_record_fact_extract_v1`，固定 qwen3.8-27b、任务级关闭 thinking、exact 调用及逐工作项审计，不改全局默认路由。

## 来源门禁与原因码

- `SOURCE_MEMBERSHIP_INVALID`：单元、文书、页、表行不匹配，或跨不同明确报告拼接。
- `EXCERPT_NOT_SUBSTRING`：摘录不是来源原文子串。仅允许空白规范化。
- `FIELD_NOT_IN_EXCERPT`：字段原值不在其逐字摘录／字段片段里；表格数值来自其他行也拒绝。
- `NORMALIZATION_INVALID`：标准化值不能按确定性规则从原文推出。
- `FACT_SCHEMA_INVALID`：维度字段不合法，含推断执行状态等未声明字段也拒绝。
- `COVERAGE_MISSING`／`COVERAGE_INVALID`：没有明确终态、空返回、重复／缺失回执或覆盖不一致。
- `TABLE_MAPPING_INVALID`：列号、表头常量无效或存在没有交代的列。
- `MODEL_MOCK_REJECTED`／`MODEL_FALLBACK_REJECTED`／`PATIENT_RECORD_MODEL_MISMATCH`：整工作项失败。
- `MODEL_NOT_AUTHORIZED`、`PATIENT_RECORD_QWEN_NOT_REGISTERED`、`PATIENT_RECORD_QWEN_AMBIGUOUS`、`FORBIDDEN_MODEL_CONFIGURATION`：路由／授权明确失败。
- `PAGE_PARSE_FAILED`／`SOURCE_UNREADABLE`：来源页解析失败或无可读文字，保留缺口。
- `FACT_WORKER_INTERRUPTED`／`FACT_STEP_FAILED`：租约中断或其他处理异常。未知异常只存白名单通用码，不存提供方异常原文或患者文字。

已确认只代表来源质量规则通过，不代表人工核验。低可信度、对应不确定、结构缺陷和不明确组合均为 needs_review。

## 发布、失败恢复与回滚

M3 完成后建批次，同一个病历队列派发；`max_jobs=1` 保持不变。M4 排队失败不能回滚已完成 M3；`pending()` 为完成目录补建，并回收过期租约。每次 advance 仅处理一个工作项；缓存、结果、审计及回执持久化。

发布时锁定解析结果、版本和租约，再核对当前输入哈希；全部工作项到达终态，且所有原始单元／行恰好覆盖后，在同一个事务中写入事实、来源、覆盖、失败清单并切换版本指针。工作项失败可以作为明确缺口发布；基础设施异常、覆盖异常或事务中断不会替换旧指针。

输入／文书／规则变化建立新批次。旧发布批次保持当前，直到新批次成功切换时才标 superseded；旧事实、来源和原始 snapshot 不删除。异常回滚覆盖整个发布事务，包括已经执行过的指针 UPDATE。没有用户重新整理 API，也没有自动退回其他模型。已发布有缺口批次不原地改写。

内部 CLI（本任务未执行）：

```bash
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m app.services.patient_record_facts_storage --version <version_id> [--once]
```

## 只读接口

- `GET /api/v1/patient-records/versions/{version_id}/facts/summary`
- `GET /api/v1/patient-records/versions/{version_id}/facts?dimension=&page=&needs_review_only=&page_size=`
- 原进度接口增加 `facts`：status、completed、total、failed、error_code。

沿用 `_reader`、`_version`、`_parse_binding`、`private, no-store`。只读取当前已发布批次；处理中仍可读该版本旧批次。区分未开始、排队／处理中、失败、已发布。汇总返回维度数、待核对数和页号／原因大白话。每条事实返回完整来源列表及 can_highlight。

检验返回 `timeline.group_key=[原项目名,原单位]`，单位缺失时不分组；明确时间单列字段，`unknown_time=true` 供界面单独展示。不跨单位归并，也不把两个来源合成一条事实。

## 验证范围与风险

`test-first.txt` 记录生产模块创建前的红灯。固定结构化输出见 `backend/tests/fixtures/patient_record_facts/structured_outputs.json`，它们是从回放编写的离线 fixture，不声称来自真实远端录制。

回放覆盖三份完整 PDF；断言包含样例 1 电子医嘱与分块检验，样例 3 第 40–46 页医嘱、粘贴检验单及双栏检验、首页身份和诊断；另外覆盖 1200 行长表、跨页打包、组合符号、多来源、伪造值、空返回、租约、失败补建、原子指针回滚、权限和版本隔离。没有运行真实模型、OCR 或浏览器验收。

最可能的三个真实数据问题：

1. 电子文字层项目、数值、单位分散成独立块，模型虽然引用的字符串都是真的，仍可能对应错列。来源门禁不能替代原页语义核对。
2. 粘贴报告的报告号／时间被 OCR 漏掉、错读或残留在前一张单据中，报告分组可能不完整；不得用猜测补时间或报告号。
3. 多层表头、跨页护理、手写剂量和断裂的输液组合符号可能使字段对应不明确。发布待核对／失败提示，并保留原页。

Now：本后端及离线工程验收。Later：按原计划由 Claude 跑三份真实模型样例，对照原页核验召回与准确率，以及 M4.5 前端。Not needed：Agent 循环、全局模型切换、用户重新整理接口。

## 最终测试统计

- 病历相关后端：`patient-record-final.txt`，**172 项，全部通过**，耗时 80.726 秒。其中本次新增 M4 测试 29 项。
- 全量后端：`backend-final.txt`，**10,484 项**，91 failures、219 errors、63 skipped，耗时 263.742 秒；没有宣称全量全绿。
- 基线对比：`baseline-comparison.json`；基线 306 条 failure/error，当前 310 条。差集只有用户事先说明的 **5 条沙箱 ps 环境失败**；另有 1 条基线失败未再出现。**新增功能失败为 0**。
- 重置引用保护专项：`reset-regression.txt`，12 项通过；同样已纳入全量回归。
- `git diff --check` 通过。未进行真实模型、真实 OCR、前端或浏览器验收。

判定：**READY（M4-A 后端及离线工程验收）**。事实召回率 ≥95%、字段准确率 ≥98% 的内容验收仍由后续真实模型运行及原页核对证明。

复现测试使用用户指定的 TEST_PG_DSN、PYTHONPYCACHEPREFIX、PYTHONPATH 和主 checkout 的 Python 虚拟环境；命令分别为 `-m unittest discover -s backend/tests -p 'test_patient_record*.py' -v`、`-m unittest discover -s backend/tests -p 'test_*.py' -v`。运行 `python3 tasks/patient-record-platform/evidence/m4a/compare_baseline.py` 可重新生成差异报告。
