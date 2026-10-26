# 全文检索索引预筛实施与验证（2026-10-19）

> 合并说明（10-19）：第 2、3 轮执行计划文本与 Codex 沙箱专用的无服务测试运行器（lexical-index-admission-no-service-tests.py）属于已废弃过程产物，未随代码提交；下文对它们的引用仅为过程记录。现行测试命令见第 5 轮之后各节（直接 `python -m unittest`，需本机 PG）。

## 目标与边界

基于 `fbbc6a09c501c0d5b422fd51638d3eae3e5ea960`。目标是相同输入得到完全相同的候选 chunk_id、顺序和 lexical_score，减少入围前的正文规范化、LIKE 和逐行子计划；不改变召回策略或截止时间。已实施，离线检查通过；真实 PG 等价性、自然执行计划和大库性能验收尚未完成。

本次未执行 git 写操作、数据库写入、服务启动、模型调用或远程连接；未修改其他工作区。默认 unittest 引导首次尝试在绑定私有 Redis 端口阶段被沙箱拒绝，尚未启动进程。后续使用无服务运行器，显式跳过实际数据库/网络依赖。

## 当前代码核对与等价性依据

- `pg_fts.upsert_retrieval_chunks` 把 evidence_text（缺省取 text）截取 6000 字符保存到 chunk_text/evidence_text；search_text 缺省取 evidence_text，截取 12000 字符后保存并交给 `analyze_search_text`，再经 PostgreSQL `to_tsvector('simple', ...)` 写入 chunk_tsv。标题不参与这个向量，独立 evidence_text 也不参与。
- v3 投影的 `_combine_search_text` 通常把章节上下文放在正文前面，因此 search_text 和 chunk_text 不相等仍可能完整覆盖正文。不能仅凭字段不同就把全部章节增强行送回昂贵 LIKE 路径。
- 新预筛仅接受 `%[U+4E00–U+9FFF]{2,}%`。每个模式拆为全部相邻二字组 AND，不同模式之间 OR，并与原 admission_query OR。纯汉字 LIKE 命中 search_text，必然存在这些二字组。离线测试遍历了此范围全部字符，核对共享分析器的相邻二字组契约。
- 若当前分析器版本已知且 `position(chunk_text IN search_text) > 0`，同样能证明 chunk_text 的汉字子串已被索引。其余行继续用原 content_text LIKE 条件；用 CASE 保证已证明覆盖的行不因优化器重排条件而执行 lower/LIKE。
- 模式包含英文词内片段、标点、通配符、混合字符、单字或其他未证明安全的字符时，整次查询保留原范围读取路径。单字没有 LIKE 模式时，原独立 FTS 分支保持原样。
- FTS 命中直接被原 admission_query 覆盖；标题命中按原范围内去重的 `(doc_id, title_lower)` 集合独立补入，包含 NULL 文档编号的原语义。三种入口 UNION 去重后，再进入原 scoped/matched/coarse/评分 SQL。预筛无新增 LIMIT，不调整 coarse_limit、标题频率、评分精度、标题前两项窗口或最终排序。
- GIN 谓词放在独立 MATERIALIZED CTE 中，仅返回 chunk_id，再与确切范围连接，避免 doc/run unnest 的嵌套循环把它重新变为全范围逐行 @@。范围、版本、生命周期和 searchable 限制仍保留。
- scope_titles 先按原始标题去重，再 lower 并去重；所得集合与原来相同，减少重复标题的转换。

这些是基于写入契约的等价性推导，不代替实际 PostgreSQL 对照测试。历史向量损坏或错误标记分析器版本不在本次修复范围。

## 文件清单

| 文件 | 变更 |
| --- | --- |
| `backend/app/retrieval/pg_fts.py` | 增加保守的中文子串超集构造及索引、标题、未覆盖正文三路入围，复用原评分实现。 |
| `scripts/dev/lexical_bench.py` | 增加只读全资料范围基准和离线结果对比 CLI。 |
| `backend/tests/unit/test_lexical_index_admission.py` | 增加预筛证明边界、参数/范围、旧 SQL 等价性和自然 GIN 执行计划测试。 |
| `backend/tests/fixtures/lexical_scope_scan.sql` | 仅在测试中冻结改造前的 scoped SQL，作为同一评分链的对照。 |
| `backend/tests/unit/test_lexical_bench.py` | 验证只读事务、完整范围、参数、哈希脱敏、候选/分数对比及错误输出。 |
| `scripts/acceptance/offline_manifest.json` | 把两个新测试模块加入现有全文检索组。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 追加替换入口、保留兜底及原因的退场记录。 |
| `tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py` | 保存本次沙箱使用的无服务测试运行器，失败只输出测试标识与异常类型。 |
| 本文 | 记录实施依据、实际检查和未实施的单字入围方案。 |

## 基准脚本

```sh
PYTHONPATH=backend:. backend/.venv/bin/python scripts/dev/lexical_bench.py --questions questions.json --out after.json
python3 scripts/dev/lexical_bench.py --compare before.json after.json
```

以上数据库基准命令未执行。问题文件为字符串数组；连接只通过 get_conn。一个 READ ONLY 事务覆盖资料筛选、版本范围解析和全部问题。范围为 kb_documents.is_searchable 为真、default_retrieval_excluded 不为真的资料，经 `_resolve_kb_version_scope` 冻结。

每题调用 `_grouped_lexical_candidates`，candidate_limit=40、require_searchable=True、prioritize_query_terms=True；与当前资料问答一致关闭 facet ranking、开启 title context，不添加截止时间，以便完整记录超时阈值之外的候选。

结果只含格式标识、问题序号/SHA-256、耗时毫秒、chunk_id 列表和对应 lexical_scores。对比按序号与哈希核对问题身份，逐题比较列表/顺序，并额外检查分数；打印一致题数、不一致题号及前后 p50/p95。候选或分数有差异时退出码为 1；依赖/输入错误为 2，错误文本只含异常类型。

## 实际测试结果

本机 `127.0.0.1:5432` TCP 探测为 PermissionError（errno 1）。不能访问 PG，也不能绑定 Redis 私有端口。因此没有运行真实 SQL、EXPLAIN ANALYZE 或生产规模基准。

标准测试引导会自动启动 Redis 并初始化数据库，与本次“不启动服务”的约束冲突。临时运行器跳过该引导，以测试模式禁止 dotenv、mock 模型、临时存储目录、拒绝全部实际网络和 get_conn/psycopg 连接；数据库依赖显式 SkipTest。它不模拟 PostgreSQL，不是完整离线验收的替代品。

下列命令均从本工作区根目录执行。`/tmp/lexical_test_runner.py` 是当时临时运行器，其内容已保存为上表的无服务运行器；保存版另增加临时目录清理。下面的跳过数字是 unittest 跳过记录，可能是整个测试类或参数化子测试，不能与执行方法数直接相加。

新增测试最终命令：

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_index_admission tests.unit.test_lexical_bench
```

结果：12 个测试方法通过，0 失败、0 错误；1 个 PG 测试类跳过（其 2 个方法分别覆盖小语料候选/顺序/分数等价与自然 GIN 执行计划）。PG 小语料包括中文、英文词内片段与大小写、全角、标点、标题独立命中、标题前两项与同分排序、未索引正文、独立 evidence_text、NULL search_text、旧分析器标记、章节增强和截断情形。

现有核心检索测试最终命令：

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-pycache LEXICAL_TEST_REPORT=/tmp/lexical-regression.json backend/.venv/bin/python /tmp/lexical_test_runner.py tests.unit.test_lexical_generic_term_scoring tests.unit.test_source_qa_retrieval tests.unit.test_source_qa_lexical_deadline tests.unit.test_source_qa_retrieval_notice tests.unit.test_source_qa_parallel_retrieval tests.unit.test_source_qa_title_context tests.unit.test_query_priority_terms tests.unit.test_document_retrieval_boundary tests.unit.test_document_retrieval_v3_adapters tests.unit.test_document_retrieval_gateway tests.unit.test_document_source_retrieval_service tests.unit.test_document_grounded_chat_service tests.unit.test_retrieval_gates tests.unit.test_chat_rank_fusion
```

结果：执行 344 个测试方法，292 个通过，0 失败、0 错误，73 条依赖跳过记录。旧的 300 份大范围性能/召回测试类、真实语句取消与 SQL 浮点等价、数据库连接组合及部分需要数据库的网关/并行测试没有实跑。调试临时运行器时，曾因禁用日志导致 assertLogs 测试失败；修正运行器日志捕获后按上述命令重跑，通过，未为此修改生产代码。

扩展关联检查命令：

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-pycache LEXICAL_TEST_REPORT=/tmp/lexical-sourceqa-extra.json backend/.venv/bin/python /tmp/lexical_test_runner.py tests.unit.test_document_retrieval_consumers tests.unit.test_document_retrieval_diagnostics_service tests.unit.test_source_qa_common_reserves tests.unit.test_source_qa_section_completion tests.unit.test_source_qa_selection_budget tests.unit.test_source_qa_admission_relevance tests.unit.test_source_qa_caption_navigation tests.unit.test_source_qa_parent_siblings tests.unit.test_source_qa_following_context tests.unit.test_source_qa_patient_merge tests.unit.test_source_qa_figure_text tests.unit.test_source_qa_figure_text_real_ir tests.unit.test_patient_record_sourceqa_isolation tests.unit.test_patient_record_sourceqa_trial tests.unit.test_patient_record_sourceqa_lock_boundary tests.integration.test_source_qa_figure_text_pg tests.integration.test_figure_text_consumer_boundaries
```

结果：执行 143 个测试方法，117 个通过，0 断言失败；26 条依赖跳过记录；另 1 个测试类初始化错误：`test_patient_record_sourceqa_lock_boundary.LockBoundaryTests.setUpClass` 为 KeyError，其真实 PG 夹具依赖未运行的标准环境引导，未开始测试方法。未将其算成通过，也未修改无关夹具。

其他检查：5 个本次 Python 文件 AST 语法检查通过；JSON 清单解析及两个新模块的登记检查通过；`git diff --check` 通过。首次标准运行停在测试模块导入前的 Redis 端口绑定，实际测试数为 0，不算测试通过。

## 单字入围评估（未改生产行为）

### 方案 A：多字查询仅由二字组/字母数字词入围，单字仍参与评分

在原 admission_query 中只保留至少两字的可用项；LIKE 与标题入口如何保留需要一起明确，最终 ts_rank_cd 仍使用完整原 query。相对当前行为，将删除“仅命中单字前缀、无多字 LIKE、无有效标题命中”的候选。目标词只以分隔、缩写、OCR 断裂形式出现的切片也可能被删除；这些切片可能正是正确答案，不能称为等价提速。

保留切片的正文 rank 公式可以不变，但粗排名额释放后会出现新候选，文档标题前两项窗口也可能改变，因此候选列表、顺序，乃至同一切片最后的标题加分都可能变化。不能只验证旧结果集的子集。

单字药名、单字符实体、元素符号、汉字索引以及真正的单字查询没有二字组。若直接删除全部单字入围项，可能变成空查询或零结果；多字问题中夹带一个有意义单字实体时，仅给“整句为单字”的查询兜底仍不够。需要先明确纯单字与多实体场景的通用产品语义，不能加药名白名单或关键词路由。

### 方案 B：按当前精确范围的正文文档频率限制单字

计算命中该单字的不同文档占比，而不是切片占比或标题占比；高频单字不独立入围，低频单字仍可入围并评分。相同文档的大量切片不应重复计频，canonical/projection/lifecycle 范围必须和正式检索一致。

该方案能够保留部分有辨识度的单字，但仍会丢失“高频且具有语义必要性”的单字查询结果。单字与其他索引词的前缀关系也必须按当前 `:*` 语义计频。范围大小、语料更新和阈值边界会引起结果跳变，正文统计自身需要扫描索引命中并聚合文档，不能假定成本小于现有预筛；本次不增加统计缓存、物化表或维护任务。

### 分期与验收

- **Now**：仅本次可证明等价的预筛、只读基准与对照测试；收集旧/新候选和耗时后再判断原截止能否满足。原单字前缀仍可能让大量行进入 matched，不能承诺 3.5 秒内完成。
- **Later**：若需要改变单字入围，单独冻结召回质量指标与单字查询语义，使用通用多语言/单字/分隔/OCR/多实体样例核对新增和丢失候选、标题加分与真实出处支持，再确定方案 A/B 或组合。此任务不开展大规模评测。
- **Not needed**：业务停用词、药名白名单、关键词路由、扩大截止、重建索引或新服务。

## 尚未证明的事项

- GIN 谓词已与范围连接隔离，但 PostgreSQL 对高命中率查询仍可能自然选择顺序扫描；MATERIALIZED 不等于强制 GIN。新增 PG 计划测试不更改优化器设置，尚未实跑。
- 未测真实 131,851 切片库的前后 p50/p95、字段覆盖比例、兜底行占比和内存/排序开销，不能报告提速倍数或已消除超时。
- 等价性依据与离线检查已完成，真实数据库对照及性能验收缺失，因此不能宣称相关现有测试全部通过或完整验收 READY。

## 第 2 轮：冗余单字不再单独决定入围（2026-10-19）

### 目标、规则与因果链

第 1 轮未提交改动继续保留，当前 HEAD 与本地 origin/main 均为本文开头的基线，分支为 `perf/lexical-index-admission`。本轮有意改变召回，不再要求与第 1 轮候选完全相同。用户提供的中间机观察为：131,851 条切片中，原单字前缀让 65,052 条进入 matched；本轮未连接该机器复测。

完成条件：原文相邻且实际发出的汉字二字组所覆盖的单字，不再独立触发 FTS 入围；孤立单字、纯单字、字母数字项保留原入围能力；评分仍收到完整原 query；纯中文普通问题仍能进入第 1 轮预筛。标题入口、LIKE 子串入口、标题文档频率规则、粗排上限、排序和截止不改。

- `_build_admission_tsquery` 只从本次实际发出的 OR 前缀项中删冗余汉字单字，不发明词项、不查词表。原文存在但因 24 项预算未发出的二字组，不足以证明其单字冗余；隔空、跨标点组成的二字组也不算。
- 同一字若既出现在连续汉字串中，又有孤立出现，保留单字项。去重后的 query 无法区分出现位置，保留才能保护孤立出现。
- 删后为空回退到原 query。汉字判断采用现有 tsquery 可发出的 U+4E00–U+9FFF 范围，其他脚本及字母数字项不改。连续出现的单个字母同样保留原有行为。
- `rank_terms` 继续来自完整 query；`admission_terms` 单独来自精简 query。标题频率筛选只作用于后者，全被频率规则排除时也回退到精简 query，防止冗余单字重新入围。现有 `ts_rank_cd` 对未命中前缀的等价剔除保持原样。
- 同一 FTS 函数中的无 LIKE 直接入口及 patient_record 入口也使用精简 query 判断 FTS 入围，排名仍使用完整 query，防止从另一 SQL 分支绕过规则；不改这些入口的范围与标题/LIKE 语义。

理由是完整连续汉字串必然带有它的相邻二字组，冗余单字不增加对完整串的召回。这个理由不覆盖仅含缩写、拆字或 OCR 断裂片段的切片，因此本轮明确属于召回政策改变。

### 核实出的例子修正与 LIKE 兜底

“维生素C和铁”中的“铁”与“和”相邻，实际发出“和铁”，按本规则不是孤立单字；仅含“铁”的正文可能被删除。将孤立示例修正为“维生素C、铁”。不把“和”当停用词，也不加入语义分词例外。测试固定了这一区别。

当前入围/正文 LIKE 主模式已经先经 `len(term) >= 2` 过滤；facet/anchor 等评分模式不会传给 `_substring_superset_query`。因此普通中文问题不产生单字 LIKE 主模式，无需改写该兜底。测试核对“奥美拉唑的适应证”等普通问题仍构造 GIN 预筛，且主 LIKE 模式无单字。

纯单字问题走现有直接 FTS 分支。“铁 与 钙”同样保留各单字入围。英文词内子串、20mg 等数字字母 LIKE、标点或混合模式继续范围扫描，因为 LIKE 命中不能推出现有词首 FTS 命中；删除这些模式或强制走索引会丢召回。本轮不优化这一独立问题。

### 预期变化与风险

- 明确会少掉：只命中被删除单字前缀，且没有任何保留的 FTS 项、正文 LIKE 或有效标题入口命中的切片。测试含“的”“明亮”等只触发冗余单字的正文，并对照保留的二字组、标题及未索引正文 LIKE 命中。
- 保留：孤立“铁 与 钙”、纯“铁”、混合“维生素C”、孤立实体“维生素C、铁”、数字剂量“20mg”；同时测试某字有连续及孤立两种出现、二字组未发出及不连续的情况。
- matched 预计减少，但没有本机数据库执行结果，不能量化减少数或提速。粗排名额释放及标题前两项窗口变化可能改变最终候选顺序和标题加分，即使评分公式不变，也不能承诺所有保留切片的最终分数不变。
- 长问题的原有 24 项预算、原有标题频率排除仍存在；本轮只保护已经发出的项，不扩大词项预算。高频二字组、英文 LIKE 范围扫描和旧向量未覆盖正文仍可能产生较大候选范围。

### 文件与退场

本轮仅修改 `pg_fts.py`、已有索引预筛测试、离线清单、本文及退场清单，新增 `test_lexical_single_character_admission.py`。删除以完整 `rank_terms` 直接生成入围 query 及其全量回退的旧路径，生产不保留策略开关或两套实现。

旧 SQL fixture 继续作为“同一第 2 轮入围政策下，索引预筛与范围扫描”的对照；不再把该等价测试解释为第 1 轮与第 2 轮召回相同。新增 PG 测试临时恢复原入围项作对照，固定单字候选退出、LIKE/标题候选保留及单字/混合/剂量召回。

`lexical_bench.py` 未修改，原 v1 输出与离线比较仍可用。旧、第 1 轮和第 2 轮报告可分别做两两 `--compare`；本轮出现候选差异及退出码 1 是预期可报告的变化，不能要求强行一致。

### 实际验证

所有后端命令从工作区根目录执行，带 `PYTHONPATH=backend:.`。标准引导会启动服务，故继续使用已有无服务运行器：屏蔽 dotenv 与实际数据库/网络调用，失败仅输出测试标识和异常类型。未读取配置秘密文件，未启动服务。

实施前第 1 轮基线检查：12 方法通过，0 失败/错误，1 个 PG 类跳过。新增测试先红灯：8 方法，1 通过，14 条方法/子测试错误（新 helper 尚未实现的 AttributeError）。实施后的最终命令：

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-round2-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_single_character_admission tests.unit.test_lexical_index_admission tests.unit.test_lexical_bench
```

结果：20 方法通过，0 失败、0 错误；1 个 PG 类跳过，包含 3 个方法（范围扫描等价、自然 GIN 计划及本轮候选增减/召回），这些数据库断言未实际执行。

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-round2-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_single_character_admission tests.unit.test_lexical_index_admission tests.unit.test_lexical_bench tests.unit.test_lexical_generic_term_scoring tests.unit.test_source_qa_lexical_deadline tests.unit.test_query_priority_terms tests.unit.test_source_qa_title_context tests.unit.test_document_retrieval_boundary tests.unit.test_document_retrieval_v3_adapters tests.unit.test_document_source_retrieval_service tests.unit.test_chat_rank_fusion
```

结果：执行 123 方法，89 通过，0 失败、0 错误，36 条依赖跳过记录（含类/子测试，不能与方法数直接相加）。这是离线回归结果，不是完整验收。

4 个相关 Python 文件 AST 检查、JSON 解析及新测试登记检查通过。对 127.0.0.1:5432 的一次 TCP 探测得到 PermissionError，故未运行真实 PostgreSQL SQL、EXPLAIN、300 份范围性能测试或真实问题基准；没有服务启动、数据库写入或远程连接。

- **Now**：规则实施、离线回归和数据库回归用例已完成；真实数据库验收待具备访问条件后执行。
- **Later**：由用户以同一组真实问题生成三版报告，核对候选减少类型、出处召回和 p50/p95；本轮不启动大规模评测。
- **Not needed**：词表、关键词路由、语义分词例外、新索引/迁移/服务、更改截止或 Git 写操作。

## 第 3 轮：候选驱动回表（2026-10-19）

### 目标与依据

在本工作区未提交的第 1、2 轮改动上继续实施，不覆盖其他工作。用户提供的 742 份资料、131,851 条切片及 40 个问题的热缓存结果：第 2 轮本机 p50 1547ms / p95 2450ms；目标是本机 p95 ≤ 500ms，并保持与第 2 轮最终候选、顺序和分数一致。

已读 `lexical-explain-round2-midcopy.txt`：GIN 6369 行约 5ms；标题全范围半连接约 223ms、零结果正文兜底约 281ms、全范围规范化建 hash 约 936ms。普通 JOIN 允许先计算全范围正文再连接编号；因此仅把候选编号 MATERIALIZED 不够，需在回表和成员校验之前阻断文本计算。

### 本轮实现与语义

1. `scope_titles` 仍只有一次 doc_id/doc_title 窄扫描，先按原始标题去重再 lower，保留同文档多个不同标题及 NULL 的原集合语义。没有改用文档表里的单个当前标题替代切片标题。
2. 先从该小集合找出命中的 doc_id，通过现有 doc_id 索引可用的相关 LATERAL 取这些文档的切片编号；NULL 文档编号单独处理。`OFFSET 0` 阻止连接重排成全范围标题半连接。
3. GIN、标题编号和保守兜底编号 UNION 去重；`candidate_rows MATERIALIZED` 按 chunk_id 相关回表，再检查原范围成员资格，最后才进入原 scoped/matched 文本规范化、LIKE 和粗排。回表内部只按主键取行，`OFFSET 0` 阻断范围连接被推入表扫描。
4. 精排也改为 coarse 编号驱动的主键回表，避免下一阶段重新展开全范围；评分表达式、浮点类型、窗口、限额和最终排序不变。所有过滤仍在同一 SQL 快照中。
5. 兜底先用版本和等值关系产生保守编号：当前分析器且 `search_text = chunk_text` 的行已被 GIN 子串超集覆盖，无需兜底；分析器 NULL/空/旧值或两段文本不同的行才是可能未覆盖的异常候选。异常候选按主键回表并校验范围，排除已有 GIN/标题编号后，保留原 CASE 精确包含/LIKE 校验生成 fallback_matches，再 UNION 进最终候选编号。没有将这些宽正文物化到全范围临时集合。这样避免把所有章节增强行都交给 matched 做正文规范化；但异常集合仍可能较大，精确包含检查并未完全取消。

**兜底局限必须保留：** 当前不存在可信的持久化正文覆盖标记。相同分析器版本也可能对应独立正文、章节前缀或截断搜索文本；已有 hash 是完整构建文本的 hash，并非被截断后两列的覆盖关系证明。因此不能只取版本未知行。新兜底仍扫描同 source_scope 的版本和文本等值关系，等值比较也可能读取正文；章节增强行即使已覆盖正文，仍可能进入异常候选的精确包含检查。这不是纯元数据判定，也不是“连接前完全不碰全范围文本”或“完全取消包含检查”的完整实现。若绝大多数行都是章节增强且不命中 GIN/标题，包含检查仍可能接近整个范围；在不添加覆盖元数据/迁移的约束下保留这一已知局限，不能承诺消除全部固定开销或达到 500ms。真实执行计划必须检查异常集合大小及扫描成本。

### 基准脚本复现

- 将 kb_documents 的 SELECT、ORDER BY 和结果键全部从 id 改为 doc_id；测试使用真实列名的模拟结果，旧代码报 KeyError。
- 给定的 `{"format":...,"results":[...]}` 结构本身可以比较，未发现它会导致 FileNotFoundError。新增测试先生成两份 v1 输出，再用带引号的 `~/before.json` / `~/after.json` 调用比较：旧代码确实因 Path 未展开用户目录而返回 FileNotFoundError，修复后正常比较且不访问数据库。三类文件参数统一 expanduser，不改变 JSON 格式。
- 尚不能证明该路径问题就是用户原始报错的根因：未提供当时的文件路径与命令；文件不存在或相对路径工作目录不一致仍应报输入错误，不猜测文件位置或把缺失文件算作相同。

### 文件清单

| 文件 | 本轮变更 |
| --- | --- |
| `backend/app/retrieval/pg_fts.py` | 标题文档驱动取片，候选及粗排主键回表屏障，兜底先筛异常编号再精确校验。 |
| `scripts/dev/lexical_bench.py` | 使用 doc_id，并展开文件参数的用户目录。 |
| `backend/tests/unit/test_lexical_bench.py` | 修正列名夹具并覆盖生成 v1 文件后比较与用户目录路径回归。 |
| `backend/tests/unit/test_lexical_candidate_driven.py` | 新增回表屏障、标题取片、兜底及窄标题扫描的离线 SQL 形状检查。 |
| `backend/tests/unit/test_lexical_index_admission.py` | 更新参数适配，增加与第 2 轮及范围扫描的完整结果对照和主键计划检查。 |
| `backend/tests/fixtures/lexical_round2_admission.sql` | 冻结本轮实施前的入围与 scoped SQL，仅供测试。 |
| `scripts/acceptance/offline_manifest.json` | 在全文检索组登记候选驱动测试模块；现有模块继续在该组。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 追加本轮退场路径、保留原因与兜底局限。 |
| 本文 | 追加第 3 轮因果链、实现、复现与实际验证。 |

### 实际验证

所有命令从工作区根目录带 `PYTHONPATH=backend:.`，使用工作区代码及已有无服务运行器；失败只打印测试标识与异常类型，不打印断言操作数。

实施前新增检查：9 个方法中 5 通过、3 断言失败、1 KeyError，复现候选回表屏障缺失、用户目录路径错误与错误文档键。实现后先清理已被取代的 SQL 形状断言及对照参数适配，再获得如下最终结果：

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-round3-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_candidate_driven tests.unit.test_lexical_bench tests.unit.test_lexical_index_admission tests.unit.test_lexical_single_character_admission
```

24 个方法通过，0 失败、0 错误；1 个 PG 类跳过，包含 4 个方法。数据库对照涵盖第 2 轮 SQL、范围扫描、候选驱动三种执行形状，逐项比较完整返回值（包含顺序和浮点分数）；覆盖 pairs/triples/legacy/lifecycle/混合范围/document_source、同文档多标题、NULL 文档编号、无关标题切片、旧 run/projection、隐藏/退场、独立正文与搜索截断、不同 limit 和 facet 开关。以上数据库断言未执行，不能算等价性已验证。

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-round3-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_candidate_driven tests.unit.test_lexical_bench tests.unit.test_lexical_index_admission tests.unit.test_lexical_single_character_admission tests.unit.test_lexical_generic_term_scoring tests.unit.test_source_qa_lexical_deadline tests.unit.test_query_priority_terms tests.unit.test_source_qa_title_context tests.unit.test_document_retrieval_boundary tests.unit.test_document_retrieval_v3_adapters tests.unit.test_document_source_retrieval_service tests.unit.test_chat_rank_fusion
```

扩展回归：运行 127 个方法，93 个通过，0 失败、0 错误，36 条依赖跳过记录（包含类/子测试，不能与方法数直接相加）。独立的 127.0.0.1:5432 TCP 探测得到 PermissionError；未运行真实 SQL、EXPLAIN ANALYZE、40 问题基准或 p95 验收，也未启动服务、连接远程机器、增加索引/迁移或执行 Git 写操作。

5 个本轮 Python 文件 AST 检查、离线清单 JSON 及登记检查、`git diff --check` 通过。收尾发现当前 HEAD 为 fbbc6a09c，而本地 origin/main 已为 04815fa25（PR #1045）；这三个生产/清单路径在两提交之间没有差异。遵守禁止 Git 写操作的约束，没有同步分支或宣称工作区基于当前最新 origin/main。

- **Now**：候选回表改造、基准脚本回归、离线检查和数据库对照用例已实现。
- **Later**：可访问数据库后执行真实对照和 EXPLAIN，检查 fallback_ids / candidate_rows 行数、主键取行及 temp spill，再测同一 40 问题 p95。
- **Not needed**：业务规则/词表、全局 PostgreSQL 参数、扩大截止、模型/服务/索引/迁移/缓存。
- **状态：NOT READY（性能验收）**。不能把 SQL 形状检查、保守等价性推导或未执行的数据库测试写成真实性能/等价性通过。

## 第 4 轮：修复范围集合按候选重复重建（2026-10-19）

### 冻结目标与因果链

本轮只修第 3 轮已确认的 SQL 性能回退，保持第 2/3 轮候选、顺序和分数。验收条件：同一本机副本兜底 ≤ 300ms；同一 40 题逐项等价；范围键不再按候选行重建。用户提供的第 2 轮 p50/p95 为 1547/2450ms，第 3 轮为 7495/9324ms；这些是用户给出的实测，本轮没有重新测量。

独立读取 `lexical-explain-round3-midcopy.txt` 后确认：`fallback_matches` 中范围 HashAggregate 重建 107229 次，candidate_rows 中也重复重建（该段计划实际为 6647 次候选范围聚合）。问题来自复制的范围数组 IN 子查询被放到相关主键回表旁，而非 GIN 或评分。第 3 轮还先扫描整个 source_scope 的异常编号，再逐个主键回表；该路径也一并退场。

### 实现

1. 优化的 KB 索引预筛路径只定义一个 `scope_keys AS MATERIALIZED`。三元组、二元组、生命周期、legacy、全版本输入在 Python 去重后，以带 kind 的统一窄关系表示；多类通过 UNION 去重，单类输入已去重。每种范围数组只在此处 unnest 一次。没有引入持久表、索引或迁移。
2. 标题与兜底从 scope_keys 驱动，使用现有 source_scope/doc_id/run 等索引可用的相关范围扫描；`OFFSET 0` 保留范围驱动形状。兜底仅返回 chunk_id、lexical_analyzer_version、search_text、chunk_text。版本/等值粗判、已有 GIN/标题编号排除之后，沿用原精确包含/LIKE CASE；没有对全量正文统一 lower/拼接，也不再逐异常编号二次主键读取。
3. candidate_rows 仍先按主键取候选，再显式 JOIN scope_keys，doc_id 等值可哈希，版本/lifecycle 为连接条件。`DISTINCT ON (candidate.chunk_id)` 防止多种重叠范围重复候选；去重行来自同一主键，后续评分和最终排序不受取首行次序影响。
4. 精排只读取已经过范围校验的 coarse 编号，同一 SQL 快照中不重复运行原范围谓词。原评分表达式、浮点类型、窗口、限额和排序保持不变。无法证明 LIKE 索引覆盖的英文/混合/单字等路径保留原范围读取形状。
5. SQL 形状测试使用用户允许的稳定替代断言：范围关系定义一次，候选显式 JOIN 引用，范围数组不出现在逐候选/兜底子计划正文中，兜底为范围驱动且只选所需列。EXPLAIN 不带 ANALYZE 没有 Actual Loops，无法据此断言 loops>1；小表的连接算法与扫描选择也依赖成本和统计，故不把特定小表计划当作稳定契约。
6. 第 2 轮和范围扫描 fixture 原文保留；对照适配改为按 SQL 片段同步替换参数，不再使用第 3 轮固定参数偏移。原范围谓词由未优化的单字符读取路径独立捕获。新增重叠、重复范围的对照场景；完整返回值比较继续涵盖候选、顺序、分数与 payload。

### 用户报告的两个真实 PG 失败

- GIN 计划测试原先要求小表自然选择索引，并为此插入 5000 条背景记录。这不是索引可用性的可靠验收。现已删除该背景数据和自然选型要求，仅在测试保存点内 SET LOCAL enable_seqscan=off，EXPLAIN 验证 GIN 与主键索引可用，finally 回滚到保存点并释放，恢复原设置。
- `test_round2_removes_single_only_matches_and_keeps_literal_recall`：原 before 对照也走第 3 轮优化路径，无法独立区分基线控制与优化错误；现改用冻结范围扫描作 full-admission before，并为主查询和各 literal 子查询增加第 2 轮 fixture 的完整结果对照。召回断言拆为具名子测试，保留所有原预期，没有删掉或放宽召回要求。
- **该召回失败的具体根因尚未确认，不能报告已修复。** 本机 TCP 与 Unix socket 均 PermissionError，未获得用户失败断言行号/子测试标识，不能证明上述测试独立性改进就是用户实际失败原因。已经异步请求最小失败标识；此项需真实 PG 重跑定位。此前第 3 轮的离线通过记录不构成该数据库测试通过证据。

### 本轮文件清单

| 文件 | 第 4 轮改动 |
| --- | --- |
| `backend/app/retrieval/pg_fts.py` | 物化唯一范围键、范围驱动标题/兜底、候选显式范围连接，删除全库异常编号扫描和重复精排范围检查。 |
| `backend/tests/unit/test_lexical_materialized_scope.py` | 新增稳定 SQL 形状检查与重叠范围 fixture 参数契约。 |
| `backend/tests/unit/test_lexical_candidate_driven.py` | 替换旧 fallback_ids/逐异常主键回表断言，验证范围驱动窄扫描。 |
| `backend/tests/unit/test_lexical_index_admission.py` | 更新冻结 SQL 对照适配，新增重复/重叠授权范围，隔离索引计划设置并改进 literal 失败定位。 |
| `scripts/acceptance/offline_manifest.json` | 在原全文检索组登记新范围物化测试模块。 |
| `tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py` | 加入私有文件打开拦截与 dotenv 禁用，运行期间禁止读取敏感配置文件。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 追加第 4 轮删除路径、保留项和实际限制。 |
| 本文 | 追加第 4 轮因果链、实现、实际验证和未决项。 |

### 实际验证

全部从工作区根目录、带 `PYTHONPATH=backend:.` 运行；无服务运行器禁止真实数据库/网络操作，失败只输出测试标识和异常类型，不输出断言操作数。

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-round4-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_materialized_scope tests.unit.test_lexical_candidate_driven tests.unit.test_lexical_index_admission tests.unit.test_lexical_single_character_admission tests.unit.test_lexical_bench
```

实际结果：27 个方法通过，0 失败、0 错误；1 个真实 PG 类跳过（该类 4 个方法未执行）。

```sh
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/lexical-round4-pycache backend/.venv/bin/python tasks/skill-framework-v2/lexical-index-admission-no-service-tests.py tests.unit.test_lexical_materialized_scope tests.unit.test_lexical_candidate_driven tests.unit.test_lexical_index_admission tests.unit.test_lexical_single_character_admission tests.unit.test_lexical_bench tests.unit.test_lexical_generic_term_scoring tests.unit.test_source_qa_lexical_deadline tests.unit.test_query_priority_terms tests.unit.test_source_qa_title_context tests.unit.test_document_retrieval_boundary tests.unit.test_document_retrieval_v3_adapters tests.unit.test_document_source_retrieval_service tests.unit.test_chat_rank_fusion
```

实际结果：运行 130 个方法，96 个通过，0 失败、0 错误；36 条依赖跳过记录（包含类/子测试，不能与方法数直接相加）。无服务运行器跳过数据库测试是有意行为，不是数据库可用性检测；另行只连接本机 127.0.0.1:5432 和 /tmp/.s.PGSQL.5432 的探测均得到 PermissionError，因此没有尝试真实 PG 查询、EXPLAIN 或性能基准。

实施中首次运行旧测试适配时，18 个方法中 17 个通过，出现 2 个断言子测试失败、8 个 AttributeError 子测试错误，均位于旧 fixture 固定参数偏移/旧标题 SQL 匹配器；替换适配后已由上述最终运行覆盖。未输出失败断言的操作数。

工作区 HEAD 仍是 fbbc6a09c，本地 origin/main 为 04815fa25，属于继承的第 3 轮工作区状态；遵守禁止 Git 写操作的要求，未同步分支，也未宣称当前基于最新 origin/main。没有修改 .env、读取 secrets、启动服务、连接远程机器或执行任何 Git 写操作。

- **Now**：性能查询形状改造、离线测试、冻结 SQL 对照与退场记录完成。
- **Later**：真实 PG 验证范围 JOIN 的执行次数、兜底 ≤ 300ms、40 题逐项等价及 p50/p95；定位用户报告的单字符召回失败断言并验证修复。
- **Not needed**：新索引/迁移/服务、覆盖元数据回填、全局规划器设置、业务词表、模型或截止策略变更。
- **状态：NOT READY（真实 PG 正确性与性能验收）**。不能将 SQL 形状检查或未执行的数据库对照当作实测通过。

收尾检查：补强范围数组不得离开 scope_keys 的断言后重跑核心命令，仍为 27 通过、0 失败、0 错误，1 个 PG 类跳过；`git diff --check` 通过，离线清单 JSON 可解析且新模块恰好登记一次。

## 第 5 轮（实测调优，2026-10-19，本机中间机副本 pharmacy_review_midcopy）

### 根因（实测确认）

- 第 3/4 轮的“候选驱动”在 PG 上失控：计划器把 `scope_keys`/`unnest` 估成 1–4 行，于是对 742 个键做逐键索引回表、按外层行重建范围聚合、`DISTINCT` 外部排序溢出；同时匹配阶段每行有 4–6 个 `unnest` 子计划，压缩正文被每个函数调用重复解压。
- 计划器估不准的东西不能靠它选对：本轮把每个读取都写成“只有一条合理路径”的形状，不依赖行数估计。

### 最终结构（KB 与 document_source 的所有“有 LIKE 词项”的读取共用一套；单字查询、patient_record 不变）

1. `scope_keys`：授权范围三元组/二元组/生命周期/legacy/全版本 Python 去重后物化一次。
2. `scope_titles`：按键逐个 btree 取 `DISTINCT doc_title`（每键在内存里去重，不对全库排序）。
3. 候选 = 三个互不重叠的读取 UNION ALL，最后只做一次对 `scope_keys` 的哈希半连接校验范围：
   - GIN 超集（位图读）：`admission_query || 纯中文词项的相邻二字组合取`；
   - 标题选中文档的全部切片（doc_id 索引），排除 GIN 已有编号；
   - 一次窄顺序扫描：只找索引担保不了的行——分析器版本不明或正文不在 search_text 中且含中文词项；非中文词项（拉丁/数字/标点）用“原文大小写超集正则”（`_case_superset_regex`，覆盖所有 lower() 能产出该 ASCII 字母的字符，含 U+0130/U+212A 及 tr/az/lt 情形），带通配符/空格/其他字符的词项保留原 `lower() LIKE`。
4. 匹配只对候选做：每行一次 detoast；纯中文与无字母词项用 `strpos`（与原拼接串上的 `LIKE '%t%'` 逐位等价：无通配符、无空格、lower 不改变这些字符）；字母词项先原文正则、命中才 lower 后 `strpos`；其余保留原 LIKE。GIN 之外、当前分析器且正文包含于 search_text 的行，中文词项可直接判否（索引已证明不含）。
5. 粗排排序键不再每行跑子查询：标题稀有度按词项升序把同一批 float8 权重相加（+0.0 精确，与原 SUM 逐位相同）。入围 tsquery 只决定“没有任何词项命中的行”能否进粗排，而这些行永远排在有命中的行之后，所以改为 GIN 编号判断，且仅当有命中的行不足 1024 时才读取（默认问题里 `admission_ids` 未执行）。facet 排序打开时保留原条件。
6. 精排按 coarse 编号主键回表，评分公式/窗口/排序原样。

### 40 题实测（本机热缓存，同一只读事务，单条语句 statement_timeout 15s）

| 版本 | p50 | p95 | max | 与第 2 轮参照一致 |
| --- | --- | --- | --- | --- |
| 改造前（同一时段重测） | 2,001 | 2,167 | 4,073 | 39/40（政策差异，非本轮） |
| 第 2 轮（参照，早前测） | 1,531 | 2,451 | — | — |
| 第 5 轮 run1 | 659 | 1,583 | 2,439（第 1 题冷启动） | 40/40 候选与分数逐位一致 |
| 第 5 轮 run2 | 599 | 1,713 | 1,895 | 40/40 候选与分数逐位一致 |

- 未达目标（p95 ≤ 800、max ≤ 1,500）。慢的 9 题（>1s）全部是“匹配集 5–7 万行”的问题：其中 7 题含英文/数字词项（如 mg、20 一类两字符 ASCII 子串命中大量切片），2 题是高频中文二字组。第 2 轮语义下这 5–7 万行都必须算出粗排键才能取前 1024，这部分与候选数成正比（约 6–9 µs/行）。
- 固定开销约 250–400ms：两次窄全范围读取（按键取标题 ~70–120ms；找“正文未被索引覆盖”行的顺序扫描 ~85–250ms），没有持久化的“正文已覆盖”标记或含标题的索引就去不掉，需迁移，本轮不做。
- 测量环境：本机 16GB 内存被 fseventsd（RSS 5GB+、CPU 100%）与两个 Chrome 渲染进程占满，空闲页极少，OS 文件缓存被挤，同一 SQL 前后相差 20–40%；各题首次执行有冷读（第 1 题 2.4–2.7s）。

### “奥美拉唑的适应证”单题计划（`lexical-explain-round5-midcopy.txt`）

总执行 493ms（函数热调用 441ms）：scope_titles 118ms；GIN 位图 6,369 行 ~10ms；标题文档 10 个 / 848 行 ~10ms；窄顺序扫描 250ms（0 行）；匹配 6,647 行 ~40ms；粗排 1024 ~8ms；精排+评分 ~45ms；`admission_ids` 未执行。

### 测试（本机真实 PG，工作区根目录）

- 指定命令（candidate_driven / single_character / index_admission / bench）+ materialized_scope：32 个测试全部通过，PG 等价类实际执行（未跳过）。
- 等价对照改为单一冻结 fixture `lexical_scope_scan_reference.sql`（HEAD 原全范围读取 + 第 2 轮入围），所有 PG 等价测试与之逐项比较（候选、顺序、浮点分数、payload），新增大小写/KELVIN SIGN/带点 I/正文不在 search_text 的拉丁词/标题拉丁词/通配符等用例；另有全 Unicode 码位检查确认大小写超集类覆盖所有 lower 来源。
- `test_round2_..._literal_recall` 的 recall='title' 失败：夹具问题，不是丢了标题入口。该测试用全版本 `doc_ids` 形状，d1 的 stale-run/stale-projection 行也在范围内且标题相同，原“每文档标题前两行”窗口按 chunk_id 选中它们，`title` 排第 3；HEAD 原代码同样不返回 `title`。改用精确三元组范围后 HEAD 与本轮都返回 `title`。
- `test_gin_predicate...`：第 4 轮的保存点内 `SET LOCAL enable_seqscan=off` 做法有效（第 4 轮代码实跑通过），本轮把断言改到 `gin_ids`/`matched`/`scored` 的索引条件。
- 扩展检索/资料问答回归（上文扩展命令的 31 个模块）：499 个测试全部通过。其中第 4 轮起就失败的 10 个（figure_text 集成测试临时表缺 `lexical_analyzer_version` 列）及本轮新增失败的 2 个（lexical_deadline 基线临时表同样缺列；v3 adapter 断言旧的行 IN 文本）已修：临时表补上生产表已有的列，断言改为检查三元组作为同一个键匹配。

### 本轮文件

`pg_fts.py`（读取重写）、`lexical_bench.py`（每条语句 15s 上限）、`test_lexical_index_admission.py` / `test_lexical_candidate_driven.py` / `test_lexical_materialized_scope.py` / `test_lexical_single_character_admission.py`（改为新结构与冻结参照）、`fixtures/lexical_scope_scan_reference.sql`（新）、删除 `fixtures/lexical_scope_scan.sql` 与 `fixtures/lexical_round2_admission.sql`、`test_document_retrieval_v3_adapters.py` / `test_source_qa_lexical_deadline.py` / `integration/test_source_qa_figure_text_pg.py`（夹具对齐生产表）、退场清单、本节、`lexical-explain-round5-midcopy.txt`。

- **状态：正确性 READY（40/40 逐位一致、全部相关测试通过）；性能 NOT READY（p95 约 1.6–1.7s，目标 0.8s）。**

## 第 6 轮：被覆盖的短字母数字片段只打分不入围（2026-10-19，本机中间机副本 pharmacy_review_midcopy）

### 查证：短片段从哪里来

- 分词器（`unicode_tokenize`）把连续的字母数字合成一个词：“20mg”“H2RA”“CYP2C19”“２０ｍｇ”都是一个词，不会被切成 20 / mg。用户原先的假设（“20mg”切出 mg）不成立。
- 短片段只有两种来源：①查询原文里本来就用空格/标点隔开（“20 mg qd”“08-17 12:26”“5~6”“0.25mg”的“0”）；②紧贴汉字（“维生素C”“第21天”）；③去掉非 ASCII 字母后的残片（“β2”在 tsquery 里变成 `2:*`，它连含“β2”的切片都匹配不上）。
- 进入入围的位置有三处：tsquery 前缀项（单字符也会发出，如 `5:*`、`1:*`）、正文 LIKE 子串（只收 ≥2 字符，如 `%mg%`、`%20%`，走窄顺序扫描的原文正则）、标题入口（同一组 LIKE 词）。
- 40 题逐题核对（只看短词本身，不看原文）：最慢的第 10/11/28 题里的短词**全部是空格/标点隔开的独立短串**（处方/病例式的剂量、频次、日期、时间、数字），第 20/36/37/38 题有紧贴汉字的数字。
- 实测成本结构（第 10/28/20/36 题）：慢的原因是**候选行数**（5–7 万行都要解压、逐词匹配），主要来自独立单个数字前缀（`1:*` 5 万行、`2:*` 4.6 万、`5:*` 2.2 万）和高频汉字二字组（单项约 2 万行）；只靠 ≥2 字符短 LIKE 入围的行只占 4–14k。

### 规则（一句话）

一个 1–2 位 ASCII 字母数字词，若它在查询原文里的**每一次出现**都被一个更长且实际发出的入围项盖住——紧贴的汉字与其相邻汉字组成的二字组已发出（“维生素C”的 c 被“生素”盖住），或它是更长词去掉非 ASCII 字母后的残片且那个更长词已发出（“β2”的 2）——就只参与打分、不参与入围；只要有一次是用空格、标点或首尾隔开的独立出现（“C、铁”“20 mg”“5-HT”“甲乙 21”），或整条查询没有能覆盖它的更长项，就保留入围。

- 理由与第 2 轮相同：含该字面（“生素C”）的切片必然含覆盖项（“生素”），短词对这类切片不增加召回；只删“只靠这个短词进来”的切片。
- 覆盖项必须是本次实际发出的 tsquery 项或 LIKE 词（预算外未发出的不算），且必须与短词直接相邻（隔空格/标点不算，只隔一个汉字单字也不算——单字不比短词更有辨识度）。
- 去掉的位置：入围 tsquery（GIN 超集与 admission_ids）、窄扫描的正则/LIKE、标题入口的可选标题词、粗排“有正文命中”的入围判断（新列 `admit_content`）。保留：评分 tsquery 全量、每个词的命中标志、粗排排序键（仍用全量 `content_match` 与全量标题稀有度）、最终评分公式、标题前两项窗口。删后为空时回退原 tsquery（第 2 轮语义）。patient_record 的标题 LIKE 入口与第 2 轮一样未改（单一病历的标题等于整份病历）。

### 与任务建议规则的差异、反例

- 任务建议“更长的连续字母数字串的一部分”：因分词器不拆连续字母数字，这一条在真实问题里只剩“去字母残片”一种情形，实际生效的是“紧贴汉字被二字组覆盖”。
- 未把“.”“-”“*”“/”等连接符算作“连续”：“0.25mg”的 0、“20mg*14”的 14、“NT-proBNP”的 nt 也能用同样的字面覆盖证明，但“阿司匹林、5”这类列表分隔与它在字符层面无法区分，再往下就要维护标点清单，属于新政策，留待用户决定。
- 已知代价（与第 2 轮“维生素C和铁”的“铁”同类）：“K的正常值”里 K 紧贴“的”，“的正”被发出，于是 K 只打分；只写“K 3.5”而不含“的正/正常/常值”的切片会退出。测试固定了这一行为。

### 40 题实测（本机热缓存，同一只读事务，单条语句 statement_timeout 15s）

| 版本 | p50 | p95 | max | 与参照 bench3-r2-2 一致 |
| --- | --- | --- | --- | --- |
| 第 5 轮 run2（参考） | 599 | 1,713 | 1,895 | 40/40 |
| 第 6 轮 run1 | 702 | 1,564 | 1,685 | 39/40 |
| 第 6 轮 run2 | 609 | 1,659 | 1,687 | 39/40 |

- 只有第 20 题不一致：去掉被覆盖的“23”后少 16 条、多 16 条。核对脚本逐条确认：少掉的 16 条对任何保留的入围项（tsquery 前缀、LIKE 词、标题）都是 0 命中，只命中“23”；多出的 16 条都在第 5 轮更深的排名里且分数逐位相同（腾出的名额）；其余候选顺序与分数和参照逐位一致。两次运行该题结果相同。
- 第 8/36/37/38 题也排除了短词（i、7、21、21），但前 40 名不受影响。
- **性能基本无变化**（差异在本机 20–40% 噪声内）：真正慢的第 10/11/28 题短词全是独立出现，本规则按要求保留；第 36/37/38 题略快约 100–200ms。p95 仍约 1.6s，未达 0.8s。

### 测试（本机真实 PG，数据库 pharmacy_review_midcopy 的 TEMP 表，全部回滚）

- 新增 `test_lexical_short_fragment_admission.py`：规则单元（覆盖/不覆盖/一次独立即保留/只认已发出且相邻的覆盖项/评分 tsquery 保留全部词/标题与扫描只去被覆盖项/扫描为空时省略）；PG：15 个查询与冻结参照逐位一致，且“第 6 轮 = 第 5 轮去掉被删行”（顺序、分数逐位相同），每条被删行都核对为“只命中被删短词”；固定预期损失（“维生素C”丢只含 C 的行、“甲乙21”丢只含 21/2021/标题含 21 的行、“β2受体激动剂”丢只含 2 的行）和召回（孤立 C/K、纯短串、“20mg”“20 mg”“5-HT”“5-HT受体”“H2RA”“PPI治疗”）。
- 冻结参照 `lexical_scope_scan_reference.sql` 同步新政策：可选标题词和 matched 入围 LIKE 只用入围词，评分/排序仍用全量；第 2 轮测试中“维生素C”的“只含 C 的行”预期改为第 6 轮政策。
- 指定 5 个模块 + 新模块：41 个测试通过；扩展回归 31 个模块：499 个测试通过，0 跳过。

### 本轮文件

`pg_fts.py`（规则与入围接线）、`test_lexical_short_fragment_admission.py`（新）、`test_lexical_index_admission.py` / `test_lexical_single_character_admission.py`（参照适配与第 6 轮预期）、`fixtures/lexical_scope_scan_reference.sql`、`offline_manifest.json`、退场清单、本节。

- 只改查询：无索引、迁移、表结构、全局配置或数据改动；中间机已有知识库与切片原样复用，不需要重新上传或重建切片。
- **状态：正确性 READY；性能 NOT READY（p95 ~1.6s）。** 剩余慢题的主因是独立短数字前缀与高频二字组，要继续提速需要用户就“独立出现的短串在已有其他入围项时是否仍入围”（或连接符是否算连续）作出政策决定。

### 第 6 轮已撤回

已撤回，原因：独立短串才是慢题主因，覆盖型短词去掉无性能收益；短词入围政策维持第 5 轮。`pg_fts.py`、冻结参照 fixture、第 2 轮测试预期、离线清单与退场清单已恢复到第 5 轮；新增的 `test_lexical_short_fragment_admission.py` 已删除。撤回后 40 题与 `bench3-r2-2.json` 逐题 40/40 一致（候选与分数），指定 5 个模块 32 个测试通过。

## 第 7 轮：去掉固定开销（新增可空列 + 触发器 + 在线索引；本机中间机副本 pharmacy_review_midcopy）

### 表结构变更（只新增，不删不改已有列与数据）

| 对象 | 内容 | 作用 |
| --- | --- | --- |
| 列 `lexical_body_in_search BOOLEAN`（可空、无默认值） | `COALESCE(position(chunk_text IN search_text), 0) > 0` | 记录“正文是否包含在已索引 search_text 中”，替代每次查询逐行 position() |
| 函数 `retrieval_chunks_body_in_search()` + 触发器 `trg_retrieval_chunks_body_in_search` | `BEFORE INSERT OR UPDATE OF chunk_text, search_text, lexical_body_in_search`，只给 NEW 的新列赋值 | 所有写入路径（含旧版本程序、脚本）自动同步新列；显式写错值也会被重算 |
| 部分索引 `idx_retrieval_chunks_body_unproven (source_scope) WHERE (lexical_body_in_search IS NOT TRUE OR lexical_analyzer_version IS DISTINCT FROM 'cjk_lexical_analyzer/v1')` | 回填后只含 2 行 | 纯中文问题的“找未被索引覆盖正文”的窄扫描变成索引读取 |
| 覆盖索引 `idx_retrieval_chunks_title_cover (doc_id, doc_title) INCLUDE (source_scope, run_id, projection_id, retrieval_tier, lifecycle_identity, lifecycle_hash, lifecycle_status, is_searchable) WHERE` 这 9 个文本列 `octet_length` 之和 ≤ 2000 | midcopy 约 35MB | scope_titles 改为纯索引读取（不回表）；条目最长约 2000 字节加列头，远低于 btree 单条目上限 2704，任何行都不会因它写入失败（评审修复后的定义，见下文） |
| 部分索引 `idx_retrieval_chunks_title_overflow (doc_id) WHERE NOT（上述长度条件）` | midcopy 中 0 行 | 条目可能偏长的行单独读，两段正好划分全部行；键 doc_id 本身已有单列索引，不增加写入失败风险 |

- 为什么用触发器而不是只改 `upsert_retrieval_chunks`：程序回滚到旧版本后，旧代码的 `ON CONFLICT DO UPDATE` 会改正文却不改新列，再升级时新列就会过期并导致漏召回。触发器让任何版本、任何写法都保持新列正确，回滚不需要删列。项目启动 DDL 已有函数 + 触发器先例（kb_documents 身份同步）。
- 启动 DDL（`ensure_pg_schema`）：列、函数、触发器在同一个短事务里一起建（沿用启动迁移连接的 lock_timeout/延后规则；已装好则只查目录不加锁）。表小于 32MB（新装）时顺带普通建索引；已有数据的库由脚本用 CONCURRENTLY 在线建。

### 查询改动（新列为空时退回原判定，三种状态结果逐位一致）

1. 窄扫描：中文词项条件改为 `NOT COALESCE(新列, position(...) > 0)`；若查询只有中文词项，再加上与部分索引谓词逐字相同的前置条件，于是走部分索引。含英文/数字/复杂词项的问题仍需原文正则全扫（未变）。
2. 候选标志 `body_contained` / `han_unproven` 同样先用新列，新列为空才算 position()。
3. scope_titles：同一组“按授权键 DISTINCT 标题”，按标题长度拆成“短标题或 NULL”与“超长标题”两段 UNION（两段正好划分全部行）；标题读取里的 `source_scope = %s` 写成等价的 `source_scope || '' = %s`（该列 NOT NULL），让计划器不再选 (source_scope, doc_id, …) 普通索引回表、而走覆盖索引的纯索引读取。
4. 不开 facet 时“只被入围 tsquery 命中、没有任何词项命中”的行不再随候选一起读出和解压：GIN 只读中文子串超集；“标题有词项、靠入围 tsquery 才进粗排”的行由 `admission_title_ids`（tsquery ∩ 行级标题 LIKE）补读；粗排尾部（命中词项的行填不满 1024 时）改为按编号从 `admission_ids` 主键回表、只取 updated_at，且仅在需要时执行。facet 打开时保持原读取。

### 回填脚本 `scripts/backfill_lexical_body_flag.py`

- 步骤：检查/安装列+函数+触发器（同一短事务，lock_timeout 默认 5s）→ 按主键 keyset 每批 2000 行（`FOR UPDATE SKIP LOCKED`，每批独立短事务）只更新新列为空的行 → `CREATE INDEX CONCURRENTLY IF NOT EXISTS`（发现中断留下的无效索引先 `DROP INDEX CONCURRENTLY` 再建）→ 可选 `--analyze` / `--vacuum`。
- 只读 chunk_text/search_text 计算新列，不改其他列；打印进度与剩余行数，不打印正文；`--dry-run` 只报状态，`--ddl-only` 只装列与触发器。中断后重跑只处理仍为空的行（重跑实测 updated=0）。
- midcopy 实测（145,190 行）：回填 18.7–20.5s，三个索引共约 0.8s，`VACUUM (ANALYZE)` 约 2.5s；回填后 `updated_at` 无一行变化，新列与表达式逐行一致（0 行不同），145,188 TRUE / 2 FALSE。中间机行数与 midcopy 相同（约 14.5 万），按本机速度估约 20–60 秒（中间机磁盘/内存较慢时取上限），期间每批只锁 2000 行、约 0.3s。
- 上线顺序：推荐先在旧版本程序运行时执行脚本（装列与触发器、提前回填、在线建索引、VACUUM），避免上线后有一段慢期；但先部署代码也不会出错——新代码在列不存在时按“新列全为空”处理（即第 5 轮判定），覆盖索引不存在时不改写标题读取，结果不变、只是慢，列和索引出现后自动使用（见下文“列与索引是否存在”）。

### 40 题实测（本机热缓存，同一只读事务，单条语句 statement_timeout 15s；本机后台 mediaanalysisd 占 CPU，同时段交替跑第 5 轮代码作对照）

| 状态 / 版本 | p50 | p95 | max | 与 bench3-r2-2 一致 |
| --- | --- | --- | --- | --- |
| 第 7 轮代码，未回填、无新索引 | 898 | 1,621 | 1,780 | 40/40 |
| 第 5 轮代码（同时段对照） | 731 | 1,798 | 1,865 | 40/40 |
| 第 7 轮代码，已回填 run1 | 497 | 1,299 | 1,628 | 40/40 |
| 第 5 轮代码（同时段对照） | 717 | 1,781 | 1,826 | — |
| 第 7 轮代码，已回填 run2 | 501 | 1,287 | 1,504 | 40/40 |
| 第 5 轮代码（同时段对照） | 710 | 1,789 | 1,847 | — |

- 已回填后 p50 约 −30%、p95 约 −28%，超过 1s 的题从 15–16 题降到 3–4 题；逐题取两次最小值，没有任何一题比第 5 轮慢。仍超过 0.9s 的是第 6/9/10/11/12/28/38 题：匹配集 5–7 万行（独立短数字与高频二字组）以及含英文词项、仍需原文正则全扫的题。
- “奥美拉唑的适应证”单题：scope_titles 84ms → 28ms，窄扫描 250ms → <1ms（部分索引），整条语句约 125ms。
- 未回填状态正确但比第 5 轮慢约 170ms（p50，此数在下文“标题读取只在覆盖索引存在时改写”之前测得，原因未逐项拆解）；推荐的“先脚本”顺序可避开这一段。

### 三种状态一致性（PG 测试 `test_lexical_body_flag.py`）

- 同一语料（含正文不在 search_text、旧分析器、search_text 为空、NULL 标题、超长标题、同文档多标题、旧 run、英文词、只被单字入围命中、高频标题词）依次设为未回填 / 回填一半 / 已回填，3 种范围形状 × 9 个查询 × facet 开关 × limit 3/40 全部与冻结参照逐位一致，三种状态之间也相等。
- 另测：拆分后的标题读取与原“按键 DISTINCT 标题”集合相同（三种范围形状）；触发器在插入、旧程序式 upsert 改正文、显式写错值、改其他列、search_text 置空时都给出正确值；DDL 只有新增（无 DROP/ALTER COLUMN），索引语句均为 CONCURRENTLY。

### 旧代码兼容核对

- 旧 `upsert_retrieval_chunks`：INSERT 带完整列名，ON CONFLICT 只 SET 列出的列，不触碰新列；新列由触发器维护。旧检索 SQL：`SELECT c.*` 只在同一张表的 UNION ALL 分支之间使用，最终输出列显式列出；在已加列的 midcopy 上用第 5 轮代码跑 40 题 40/40 一致，证明不受影响。
- 其他写入（`document_distillation_*` 的 UPDATE、`set_retrieval_chunks_searchable_by_run`、删除）都只改指定列，不受影响。
- 唯一需要注意：`scripts/active_kb_snapshot.py` 用 `SELECT *` 读出、按读出的列名 INSERT。从已升级的库往未升级的库复制会因目标缺列报错；两端都升级（或目标先跑脚本）即可。未发现 INSERT 不带列名或会因多一列报错的 schema 校验。
- 测试里手写列清单的临时表（资料问答图文集成测试、lexical_deadline 基线）补上了新列，与第 5 轮补 `lexical_analyzer_version` 同类。

### 列与索引是否存在（先部署代码也不出错）

- 判断：一条目录查询同时读 `pg_attribute`（列 `lexical_body_in_search` 存在且未删除）与 `pg_index`（`idx_retrieval_chunks_title_cover` 存在且 `indisvalid`），用检索调用方自己的连接（临时表、事务内的表结构都看得到），只在需要文本匹配的知识库/资料来源读取里做。
- 缓存（评审修复后的规则见“第 7 轮评审修复”）：按库与表（未限定表名再加会话）在进程内缓存。两项都存在时每 10 分钟复查、有一项不存在时每 60 秒复查，所以别的进程（或回填脚本）建好列/索引后不用重启即可自动使用；本进程启动 DDL 成功后清掉该表缓存，下一次检索立即重读一次。不缓存测试替身连接的异常结果（不返回两个布尔值时按“已具备”处理且不缓存）；目录查询失败与检索 SQL 失败同样记录并抛出（查询取消转为截止异常）。
- 列不存在：查询里不出现新列，所有判断退回 position()，部分索引前置条件也去掉——SQL 与第 5 轮相同的判定。覆盖索引不存在：标题读取不使用 `source_scope || ''` 改写，照常走原有索引。两者都不影响结果。
- 测试：同一语料复制到删掉该列的临时表，3 种范围 × 9 个查询 × facet × limit 全部与参照及“有列已回填”结果逐位一致；确认缓存命中后不再查目录；同进程内加列后，在缓存未到期、到期复查、填值后、模拟本进程 DDL 清缓存后四个时点结果仍一致；另测列不存在时生成的 SQL 不含该列名。

### 测试

- 指定 5 个模块 + 新模块 `test_lexical_body_flag`：最终 39 个测试通过（本机真实 PG，midcopy 库）。扩展回归 31 个模块：499 个测试通过（首轮 11 个错误均为测试临时表缺新列，补列后全过）。
- 启动 DDL 两条路径实测：启动迁移连接在新 schema 上建列/函数/触发器/3 个索引并可重复执行；显式连接路径在回滚的临时 schema 上建出触发器并正确计算新列。测试 schema 已删除/回滚。

### 本轮文件

`pg_fts.py`（DDL 与查询）、`scripts/backfill_lexical_body_flag.py`（新）、`tests/unit/test_lexical_body_flag.py`（新）、`test_lexical_candidate_driven.py`（结构断言）、`integration/test_source_qa_figure_text_pg.py` / `unit/test_source_qa_lexical_deadline.py`（临时表补列）、`offline_manifest.json`、退场清单、本节。

- 遗留：①（已处理）列/索引缺失时自动退回第 5 轮判定，先部署代码不会报错，只会在回填前慢一段；②回填让每行产生一个旧版本，需 VACUUM（脚本 `--vacuum`，或等 autovacuum）；③部分索引谓词写死了当前分析器版本，将来升级版本需同步新建索引（查询仍正确，只是退回全扫）；④含英文/数字词项的问题仍做一次原文正则全扫，未在本轮处理。

### 第 7 轮补充：缺列兼容后的复测

- 扩展回归首次复跑有 3 个替身连接测试受影响（目录查询被替身记录或返回非布尔行）：改为对替身结果不缓存、按“已具备”处理，失败沿用检索 SQL 的记录与抛出；`test_document_source_retrieval_service` 统计 SQL 条数时排除这条目录查询。之后指定 5 个模块 + 新模块 39 个测试通过，扩展回归 31 个模块 499 个测试通过。
- 40 题（已回填）：首轮紧接回归之后、缓存偏冷（前几题 1–1.8s）p50 550 / p95 1,619；随后两轮 p50 493 / 494，p95 1,343 / 1,284，max 1,604 / 1,544，均 40/40 一致；同时段第 5 轮代码 p50 715–736、p95 1,721–1,729。与缺列兼容改动前（p50 ~500、p95 ~1.29s）持平，没有回退。

### 第 7 轮评审修复（Codex 只读评审“修后合并”的三项）

- **P1 覆盖索引条目超长会阻断写入**：原谓词只限标题 ≤2000 字节，而条目还含 doc_id 和 8 个 INCLUDE 列。改为“条目内 9 个文本列 `octet_length` 之和 ≤ 2000”（另加列头约百余字节，仍低于 2704）；不满足的行走互补的 `idx_retrieval_chunks_title_overflow (doc_id)`，查询两段用逐字相同的条件，正好划分全部行。索引改了名（`title_cover` / `title_overflow`），midcopy 上旧的两个已删、新的已在线建好。另两个部分索引核对：`body_unproven` 的键是 source_scope、`title_overflow` 的键是 doc_id，两者都已被现有索引单独索引过，新索引不增加任何写入失败的可能。PG 测试实证：用旧定义复制出的索引在插入约 3.2KB 条目时报 `index row size 3200 exceeds btree version 4 maximum 2704`；新定义下接近上限（约 1.9KB）、远超上限（约 3.9KB）与仅标题超长的行都能插入，旧式 upsert 把行改大后也成功（自动移到 overflow 分支），检索结果与冻结参照逐位一致。
- **P2 列存在缓存跨连接误用、缓存被回滚的结构**：缓存键改为（服务器 host、端口、库名、表名），表名未带 schema（按 search_path 解析，如临时表）时再加会话 backend_pid；键取自连接自身的 `conn.info`，无法取得身份的连接不缓存。目录查询同时返回 `pg_current_xact_id_if_assigned() IS NOT NULL`，当前事务已有写入（可能含未提交的 DDL）时结果不缓存。齐全状态 10 分钟复查、缺项 1 分钟复查；本进程启动 DDL 成功后清掉该表全部缓存。测试：两库同名表分开缓存、未限定名按会话分开、事务内写入与无身份连接不缓存、到期复查；真实两会话同名临时表（一个有列一个没有）各自正确，事务内加列查询后回滚，再查回到“无列”且检索不报错。
- **P2 兼容汉字未归一化**：第 2 轮“孤立单字/被二字组覆盖”的判断改为逐字先做与分析器相同的 NFKC + casefold，再用原文相邻关系判断连续/孤立。修复前 “車甲 車”（后一个是 U+F902）会把“車”当作只在连续串里出现而删掉入围项；现在保留。补了“車甲 車”“車甲 車(U+F902)”召回用例及“U+F902 开头的连续串仍算连续”用例。

修复后：指定 5 个模块 + `test_lexical_body_flag` 共 46 个测试通过；扩展回归 31 个模块 499 个测试通过（本机真实 PG）。40 题已回填：run1（紧接回归、缓存偏冷）p50 492 / p95 1,542 / max 1,712；run2 p50 487 / p95 1,263 / max 1,512；均 40/40 一致；同时段第 5 轮代码 p50 706–722、p95 1,711–1,712。没有回退。

## 第 3 轮：范围成员哈希比对（2026-10-20）

### 原因与边界

用户提供的中间机 `35d8dff52` 实测：742 个范围键、约 13 万切片，GIN 预筛约 2.9 万候选后，相关 `EXISTS + kind OR` 被规划为 Nested Loop Semi Join；每个候选平均扫描 387 个范围键，成员判断耗时约 3.1 秒。本次工作区起始 HEAD 与本地 origin/main 均为该提交，仅处理这条因果链，不改入围、分数、排序、截止、索引或迁移。

### 改法与退场

- `scope_keys` 改为 doc_id 与 member_key 两列；键是 kind 前缀加各字段的“字符长度:原值”。长度编码避免 ID 自带分隔符时串键歧义，无需假设 ID 字符集。
- 通过严格 `||` 拼接保留 NULL 传播；任一必需字段为 NULL 时键为 NULL，不通过 IN。lifecycle 仍要求 run_id/projection_id 均为空；legacy 仍要求 run_id 为空。
- 候选与 admission 尾部按实际出现的 kind 生成独立、无相关引用的 `IN (SELECT member_key FROM scope_keys)`，使成员查找可使用 hashed SubPlan/Hash Semi Join；没有 lifecycle 范围就不计算 lifecycle 键。不声称规划器在所有数据规模上必然选择哈希。
- `scope_titles` 按去重后的 doc_id 驱动原窄标题读取，覆盖索引与 overflow 两段使用相同成员判断；只改变授权集合的判定方式。删除生产旧 EXISTS/OR 及标题 kind OR，旧片段仅保留于测试对照。

### 等价性与计划证据

新增 `test_lexical_scope_hash_membership`，沿用 `test_lexical_index_admission` 的真实 PG 连接、`CREATE TEMP TABLE ... LIKE retrieval_chunks INCLUDING ALL`、事务回滚方式，不初始化生产 schema：

- 1460 条构造行覆盖五类范围、同 doc 多 run/projection、范围外同 doc 版本、NULL doc/run/projection/tier/identity/hash、lifecycle 四列部分不匹配，以及包含分隔符/冒号/中文的 ID。
- 8 组范围（单类、混合、重叠、分隔符碰撞控制）直接比较新旧成员判断的 chunk_id 集合。
- 6 组范围 × 4 个查询 × facet 开关 × 2 个 limit，共 96 组完整检索结果对照；旧成员与旧标题读取替换回当前同一份 SQL，逐项比较完整 payload、顺序和浮点分数。
- 单 projection 与五类混合各构造 742 个键，facet 开关各执行一次 `EXPLAIN (FORMAT JSON)`；只检查目标反模式“Nested Loop 的内侧关系树包含 scope_keys CTE Scan”，不固定扫描类型、成本或连接顺序，忽略独立 SubPlan/InitPlan，允许标题从范围文档驱动的正常嵌套循环。
- 上述真实 PG 用例已编写，**本轮未执行成功**：沙箱连接 `127.0.0.1:5432` 的 socket 探针返回 `EPERM`，因此集合、分数、计划及速度尚无本轮 PG 实证。不能据离线 SQL 结构检查宣称性能验收通过；可访问 PG 后仍需原 benchmark 对比。

### 本轮实际验证

- 根目录命令：`PYTHONPATH=backend:. YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python -`，stdin 安全 unittest 包装器加载 `test_lexical_scope_hash_membership`、`test_lexical_index_admission`、`test_lexical_candidate_driven`、`test_lexical_materialized_scope`、`test_lexical_single_character_admission`、`test_lexical_body_flag`、`test_lexical_generic_term_scoring`、`test_lexical_bench` 八个模块。
- 包装器跳过会启动 Redis/初始化 schema 的全套 bootstrap，阻止配置文件加载，将连接尝试固定到本机测试库；失败输出只含异常类型，不打印断言操作数或配置值。实际 **40 通过、0 失败、0 错误、9 个跳过入口**（4 个类级 setup、5 个测试方法，均需要不可访问的 PG；unittest 显示 Ran 45，类级跳过不计入此数）。
- 新测试已加入 offline_manifest 原全文检索组。未启动服务、未连接远程机器、未执行任何 git 写操作；`scripts/dev/lexical_bench.py` 未修改。

### 第 3 轮真实 PG 验收（Claude，10-20）
- Claude 补改：单一范围类型时 `IN` 会被规划器提升为半连接、连接方式按代价选择（中间机正是逐行嵌套循环），改为 `COALESCE(键 IN (子查询), FALSE)`，固定为一次建好的哈希子计划；NULL/FALSE 同样拒绝，语义不变。
- 本机真实 PG：test_lexical_scope_hash_membership / candidate_driven / materialized_scope / index_admission 共 25 个，全部通过（含计划形状检查）。
- 本机中间机副本 40 题：新旧逐题候选与分数 40/40 一致；本机耗时无变化（本机规划器原本就选哈希）。
- 中间机只读影子基准（新 pg_fts.py 只放容器 /tmp/ops/new 加载，未部署，只读事务）：40/40 一致；p50 2145→1955 ms，p95 5745→4387 ms；超 3.5 s 截止 11→3 题。
- 剩余 3 题的形状：粘贴整张医嘱表的长输入（大量数字/剂量/频次词，非汉字词无法用索引证明→全表扫描约 0.75 s，标题命中带入 4.6 万候选），以及缓存波动。属于“长输入词太多”，不是范围判断，另行处理。
