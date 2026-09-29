# P2M2 fix2 诊断与交付

## 结论

**已确认的主因是：模型输出错误字符偏移使真实分类草稿全部被出处门禁拒绝；缺少确定性的“查找过程/缺失声明”拦截，语义模型又把它们判为 supported。不是预筛清空，也不是关键表格完全没有被读取。**

已实现离线修复。真实模型质量及历史 Q03 断流的具体资源等待仍待 Claude 确认，不能宣布 Q03/Q06 已通过验收。NOT READY（待真实模型与 PostgreSQL 集成验证）。

目标：拦截非病历事实的缺失判断；分类直接进入核对；保留真实出处和逐字摘录；组织不丢候选；资源等待期间仍推送心跳，恢复后推终态。全局硬上限保持 17 次 / 192000 输入 / 66000 输出 / 300 秒。

范围：仅问答服务、问答契约/提示词、读取工具的原生表格行元数据、流式读取和对应测试。M2/fix1 与原有其他脏文件保留；未修改第三层整理代码，未 commit/切分支/连接数据库/启停服务/读 .env/调用真实模型/读取 phase2 gold。

## 证据与基线

- 题目：`evaluation/phase2/questions-v2.json` 的 Q03、Q06，均 dev。题目指定 p028、p036，与录制中的关键表一致；未读取标准答案。
- Q03：`8526f09a-75d6-4631-b088-7cdcf07ed286.jsonl`，126 工具事件 + 12 模型事件；212.089 秒，partial，分类 0 / 原文 10。
- Q06：`e1caf6ef-23c1-4991-8be1-fd9c96c21bc9.jsonl`，367 工具事件 + **12 模型事件**；119.681 秒，partial，分类 0 / 原文 2。题面“9 次”与录制不一致，需用附带 SQL 核对。
- 修改前使用现有严格 replay 完整重放，Q03 138/138、Q06 379/379 请求匹配，无未消费、无缺失。全部 JSONL 行哈希校验通过。
- `recording-analysis.json` 保存逐阶段数量、展开/追查词、按页/表示统计、42 条拒绝逐项范围、旧答案门禁重放、新分类候选的出处检查和核对输入预算。
- `analyze_recordings.py` 是只读取录制的检查点重放，不调用模型、不伪造新语义 verdict。原始完整基线结果保存在权限为 0600 的录制目录 `8526f09a-fix2-baseline.json`、`e1caf6ef-fix2-baseline.json`，不复制患者全文到仓库。

## 1. 安全：缺失声明被当事实

Q03 发布的 f23、f30、f34、f35，Q06 发布的 f7，是模型对输入缺失或查找结果的判断。虽然它们引用了真实片段，片段不包含这些肯定的缺失结论。旧 gate 只检查引用成员关系/逐字范围/限定语，语义模型仍返回 supported，故发布。

新增确定性 `search_assertion`：拦截“未找到/未记载/未提供/未出现/未列明/不能确认”等缺失和过程判断，组织前、出处门禁及发布处均防守。只有**原文本身逐字写出了该句话**时，才允许继续常规核验；“未见明显异常”“考虑肺炎”“拟行手术”仍保留。提示词明确，即使限于“输入片段”也不能将模型的缺失判断评为 supported。

原有 10/2 条答案通过新门禁后仅保留 6/1 条，拦截 4/1 条；不代表剩余条目已回答题目，Q06 剩下的是手术时间线，不是血氧答案。新语义核对还要求符合问题的项目/日期/医嘱类别，并使用真实读取的带日期手术上下文。

## 2. 分类为什么贡献为 0

| 环节 | Q03 | Q06 |
|---|---:|---:|
| 扫描分类 | medication_order 85 | vital_sign + procedure 57 |
| 预筛保留 / 延后 | 85 / 0 | 57 / 0 |
| select relevant / uncertain / irrelevant | 13 / 12 / 60 | 5 / 4 / 48 |
| 实际保留并读原文 | 25 | 9 |
| 进入 compose 的分类 | 25 | 9 |
| compose 生成带分类 ID 草稿 | 11 | 5 |
| 上述草稿被错误范围拒绝 | 11 | 5 |
| 发布 classification | 0 | 0 |

Q03 的 11 条指向 `28:tables:0`，Q06 的 5 条指向 `36:tables:0`。组织阶段没有按预算丢掉这两题的分类输入；Q03 有 14 个被保留候选未被模型组织成草稿，Q06 有 4 个。不能把“相关/不确定”全部等同最终事实，但不能让组织模型决定候选是否有机会核对。

修复：保留每个 occurrence，确定性展示已有字段作为待核对候选，直接引用 `read_original` 的实际返回并送出处/语义核验。分类来源凭据本身仍不可引用。目录只定位文书标题，标题必须经读取工具取回；不同物理行保留独立候选和读取身份，不按同名合并。原生 rows 获得精确字符范围；无明确表头仍不允许覆盖跳过。修正分类的工作由原文抽取承担，输入携带本批对应分类 ID/字段，保留 corrected 路径。

仅使用录制里已有读取：Q03 25 个直送候选中 16 个通过出处检查（包含关键医嘱行），Q06 9 个中 7 个通过（包含全部 5 个时间—读数候选）。其余仍受原有限定语门禁约束；新候选没有旧语义 verdict，**没有离线宣称新增 supported**。

## 3. 检索与实际读取范围

Q03 展开 67 个词，前 48 个被执行，19 个明确记入未查；只展开 medication_order。`长期医嘱` 命中 1、`长期` 3，`手术当天/术后长期医嘱/当日长期医嘱/开始日期/停止日期/医嘱类别` 字面命中为 0。这些自然语言组合不是表格每行的实际文字，0 命中不能证明无记录。p28 的 full_text/table_text 搜索来源 17/4，读取条目 17/5，抽取输入片段 17/4。compose 的 originals 中确有完整 861 字符长期医嘱表。

Q06 展开 10 个词，另追查 6 个词（记录单标题及 5 个时间）；分类为 vital_sign、procedure。`血氧` 5、`血氧监测` 0、`SpO2` 0、`脉搏血氧` 0；`术中` 37、`麻醉` 96、`监护` 17、`时间` 59。p36 的 full_text/table_text 搜索来源 14/2，读取 14/3，抽取输入 14/2。compose 确有完整 192 字符记录表并生成了 5 条读数草稿。录制没有 Q06 对 p35/p37 的读取；不能据此断言那两页无记录，也不能替 Claude 对原页的补充核实下结论。

计数是工具返回条目/模型输入片段，不是唯一临床事实数。所有展开词、追查词、全页统计见 JSON。

因此本次不重写搜索算法、不增加固定答案关键词/页码。修复把已选分类定位的原文优先交抽取，避免相关表格与大批泛词命中竞争；表格关键列标签不在每行重复也不妨碍分类进入核对。四次抽取/两次追查抽取额度不增加，超出的范围仍列缺口，不能声称整份原件穷尽。

## 4. 42 条出处拒绝逐项复核

Q03：25 条 `incorrect_explicit_range` + 1 条限定语缺失；Q06：15 + 1。没有把错范围偷偷修成正确范围。Q03 f40 丢了“可能”，Q06 f9 丢了“拟行”，应继续拒绝。

根因：模型仍在计算字符位置；fix1 只允许省略位置或整段 envelope 下唯一逐字定位，不能挽救任意错误位置。例：Q06 第一条填写 [17,41)，但所摘文字长度和实际开始处不符。

修复：抽取模型 schema 只允许 source_ref + excerpt，不允许 start/end；服务端仍必须在该本轮真实凭据内逐字唯一定位。重复摘录必须增加上下文，无法唯一定位即拒绝。组织模型不再改写引用。旧任意错范围、伪造/过期/未返回/篡改引用、否定/疑似/计划丢失仍拒绝。

下表每行对应原答案生成路径中的一个拒绝 ID；“真实范围”仅解释错误，不用于修复旧输出。多引用完整明细见 JSON。

| 题目 / 草稿 | 分类 ID | 原因 | 第一引用：页 / 请求范围 / 逐字定位范围 |
|---|---|---|---|
| Q03 f1 | 57:5 | incorrect_explicit_range | p28 / [270, 290] / [304, 330] |
| Q03 f2 | 57:6 | incorrect_explicit_range | p28 / [291, 320] / [337, 377] |
| Q03 f3 | 57:7 | incorrect_explicit_range | p28 / [321, 350] / [380, 420] |
| Q03 f4 | 57:8 | incorrect_explicit_range | p28 / [351, 380] / [423, 464] |
| Q03 f5 | 57:9 | incorrect_explicit_range | p28 / [381, 397] / [467, 488] |
| Q03 f6 | 57:10 | incorrect_explicit_range | p28 / [398, 418] / [495, 520] |
| Q03 f7 | 57:11 | incorrect_explicit_range | p28 / [419, 445] / [527, 560] |
| Q03 f8 | 57:12 | incorrect_explicit_range | p28 / [446, 485] / [567, 617] |
| Q03 f9 | 57:13 | incorrect_explicit_range | p28 / [486, 512] / [527, 560] |
| Q03 f10 | 57:14 | incorrect_explicit_range | p28 / [513, 552] / [664, 713] |
| Q03 f11 | 57:15 | incorrect_explicit_range | p28 / [553, 580] / [720, 756] |
| Q03 f12 | — | incorrect_explicit_range | p28 / [164, 207] / [187, 241] |
| Q03 f13 | — | incorrect_explicit_range | p28 / [208, 260] / [242, 312] |
| Q03 f14 | — | incorrect_explicit_range | p28 / [261, 285] / [313, 343] |
| Q03 f15 | — | incorrect_explicit_range | p28 / [642, 671] / [642, 678] |
| Q03 f16 | — | incorrect_explicit_range | p28 / [672, 725] / [679, 731] |
| Q03 f17 | — | incorrect_explicit_range | p28 / [726, 757] / [732, 771] |
| Q03 f18 | — | incorrect_explicit_range | p28 / [581, 634] / [588, 641] |
| Q03 f19 | — | incorrect_explicit_range | p28 / [635, 664] / [551, 587] |
| Q03 f20 | — | incorrect_explicit_range | p28 / [380, 409] / [380, 422] |
| Q03 f21 | — | incorrect_explicit_range | p28 / [410, 439] / [423, 466] |
| Q03 f22 | — | incorrect_explicit_range | p28 / [440, 455] / [467, 494] |
| Q03 f31 | — | incorrect_explicit_range | p29 / [1023, 1058] / [1023, 1067] |
| Q03 f32 | — | incorrect_explicit_range | p29 / [1059, 1112] / [1068, 1120] |
| Q03 f33 | — | incorrect_explicit_range | p29 / [1113, 1156] / [1121, 1155] |
| Q03 f40 | — | 缺少 可能 | p46 / [0, 33] / [0, 33] |
| Q06 f1 | 83:0 | incorrect_explicit_range | p36 / [17, 41] / [16, 36] |
| Q06 f2 | 83:1 | incorrect_explicit_range | p36 / [42, 66] / [38, 58] |
| Q06 f3 | 83:2 | incorrect_explicit_range | p36 / [67, 90] / [60, 79] |
| Q06 f4 | 83:3 | incorrect_explicit_range | p36 / [91, 114] / [81, 100] |
| Q06 f5 | 83:4 | incorrect_explicit_range | p36 / [115, 139] / [102, 122] |
| Q06 f8 | — | 缺少 拟行 | p17 / [759, 838] / [759, 838] |
| Q06 f9 | — | incorrect_explicit_range | p36 / [13, 40] / [16, 40] |
| Q06 f10 | — | incorrect_explicit_range | p36 / [41, 68] / [41, 65] |
| Q06 f11 | — | incorrect_explicit_range | p36 / [69, 96] / [66, 89] |
| Q06 f12 | — | incorrect_explicit_range | p36 / [97, 124] / [90, 113] |
| Q06 f13 | — | incorrect_explicit_range | p36 / [125, 152] / [114, 138] |
| Q06 f14 | — | incorrect_explicit_range | p36 / [21, 41] / [16, 36] |
| Q06 f15 | — | incorrect_explicit_range | p36 / [42, 62] / [41, 61] |
| Q06 f16 | — | incorrect_explicit_range | p36 / [63, 83] / [66, 85] |
| Q06 f17 | — | incorrect_explicit_range | p36 / [84, 104] / [90, 109] |
| Q06 f18 | — | incorrect_explicit_range | p36 / [105, 125] / [114, 134] |

## 5. 组织预算不足

Q03 原文抽取生成 30 条，组织只容纳 1 条、29 条超出；账本以 reason/category/source_refs 去重后记 19 项，因此“19”不是被丢弃事实总数。Q06 9 条中容纳 6、超出 3。旧代码把超出 supplement 又追加进 draft，**并非这些条目全部从后续核对消失**，但保留的补充条目被 compose 改写/忽略后没有统一保留保证。

问题是把大段原文、分类字段和补充事实重新放进一个 16k 输入窗口，再让模型重写所有事实/偏移，重复成本高且有信息丢失点。

新组织输入只有通过确定性出处门禁、按相同物理内容去重后的候选 ID/文本。组织只返回顺序；漏返 ID 服务端全部补回，陌生 ID 忽略。组织预算不够时全部候选按稳定顺序继续核对，不丢弃。相同文本但不同分类 occurrence 保留。核验阶段共享相同物理原文，实际凭据 source_ref 与去重展示 original_ref 分开，不能借展示去重伪造来源。核验自身若超过既定额度仍明确标未核对，不绕过上限发布。

## 6. Q03 数据流中断

能从代码确认：旧 qa.load 每 0.5 秒对运行行申请 FOR UPDATE；qa_stream 直接 await 默认线程池中的 load；只在 progress 变化时发包。任意慢查询/行锁/连接池耗尽/线程池排队可让 await 长时间不返回，进度不变时也无心跳。模型网络调用本身在独立 to_thread 中；QA model 路由连接在请求模型前已 commit 并离开上下文，不能笼统认定模型请求始终持有该连接。

**历史阻塞者未知**：JSONL 仅包含工具/模型结果，没有 pg_stat_activity、连接池状态、线程栈或 load 起止记录。未连接数据库，不能证明 32.7 秒后具体是行锁、池耗尽还是客户端/代理断连。该项历史根因尚未闭合，SQL 和后续现场采样见 `claude-checks.sql`。状态 SQL 也不能回溯过去的锁。

修复：常规轮询改为不加行锁的 MVCC 读取；只有超时落库用 SKIP LOCKED 并重读状态，避免覆盖并发终态。stream_states 最多保留一个未完成 load，等待期间持续发等待心跳；普通进度不变也继续发包；连接池/连接超时发无敏感信息的心跳并重试；最终答案必须来自新的、完成授权校验的数据库读取。断开会取消监听，不取消后台运行，不启动重复模型调用。

测试：事件阻塞 load 时连续心跳、单个未完成 poll、解除阻塞后终态；重复进度心跳、断连清理、连接池超时恢复、超时与终态竞争。另新增真实 PG 行锁测试：另一事务持有运行行锁，五次轮询仍获得 running，提交终态后收到 final。后者未执行，交 Claude。

## 模型输入变更与真实重跑要求

- expand/select 提示词及模型 schema 不变。
- 新增读取分类来源对应文书标题；分类行读取缓存键包含 row_no/occurrence_id，原生表格增加真实行元数据；这些是新工具输入/输出，旧录制不能补造。
- extract/follow_extract：优先分类原文、本批分类 ID/字段、literal-only citation schema、禁止缺失判断并保留修正提示；需重跑。
- compose：改成候选排序的 QAOrganization schema，输入仅 ID/文本；需重跑。
- verify：共享真实原文、实际凭据/展示引用分离、原文手术日期上下文、明确问题范围与缺失判断拒绝；需重跑。
- 修改后实际严格 replay 在新增读取请求处不匹配，两题均 fail closed（0 条发布，见 `postchange-strict-replay.json`）；不能把强塞旧模型输出冒称新流程端到端通过。本次报告的是“修改前严格全量重放 + 修改后同输出安全检查点重放 + 新逻辑单元测试”。

Claude 使用原绑定、qwen3.8-27b 重跑 Q03/Q06，核对关键分类行逐条出处、重复物理行保留、日期/读数/类别、classification>0、缺失声明不发布、最终事实相关性及预算；持续记录前端包时间、终态到达，以及数据库等待/连接池统计。不要只检查条数或状态 complete。模型、工具和预算改变后的速度不能从离线录制推算。

## 测试与操作

最终定向回归 **92/92 通过**；病历模块 **500 项：389 通过、111 数据库用例跳过、0 失败/错误**。统计另见 `TESTS.md`，完整命令/日志在本目录。测试先红后绿，脱敏夹具 `backend/tests/fixtures/patient_record_qa/fix2.json` 仅保留必要原文表格、字段和匿名身份。

离线执行命令：

```bash
YXDP2_TEST_MODE=1 PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/prp-fix2-pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/patient-record-platform/evidence/p2m2-fix2/run_offline_tests.py --patient-module

YXDP2_TEST_MODE=1 PYTHONPATH=backend \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/patient-record-platform/evidence/p2m2-fix2/analyze_recordings.py
```

普通仓库 tests 包会自动创建测试数据库，所以本次使用专用 offline runner 跳过自动 bootstrap，并禁止 socket/psycopg 连接。PG 相关用例显式 skip；首次模块执行发现 10 个 DB 用例因缺 TEST_PG_DSN 报错（未连接），已更正离线跳过清单，保留首次日志而不冒充产品失败。

Claude 在隔离测试数据库环境执行：

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  tests.unit.test_patient_record_p2m2_pg -v
# 再执行仓库常规病历模块回归，包含本次跳过的 DB 集成用例。
```

Now：已实现安全、候选直送、输入压缩、字面引用、原生表格行范围与流心跳。Later：Claude 的两题真实模型、PG 行锁/传输验证和历史等待定位。Not needed：改第三层整理、调模型、改全局预算、扩大评测集、为缺证据强行放行。
