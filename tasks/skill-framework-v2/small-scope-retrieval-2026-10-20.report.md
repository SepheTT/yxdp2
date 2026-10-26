# 小范围检索优化交付

基线 HEAD：`6761a53b9874e33e868f1ceb9396049e6d59a47a`；初始工作区干净。未做 Git 写操作，未启动服务，未访问远程机器，未读取本地敏感配置。只改当前工作区。

实现已完成；**性能验收 NOT READY**：真实 PostgreSQL 等价性、EXPLAIN 与中间机 95% ≤1.5 秒仍待执行，不能以本机单元测试代替。

## 改动与结果不变的依据

| 文件 | 改动 |
| --- | --- |
| `backend/app/retrieval/pg_fts.py` | 沿用现有 32 份去重文档上限，先按文档范围物化 chunk_id、chunk_tsv、doc_title，再执行原 tsquery，正文改按已命中 id 读取。 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 仅在同一次 LinearRAG 包装器调用内复用相同输入的成功原始词法候选，保留融合、enrichment、资格复核及失败语义。 |
| `backend/app/services/document_source_version_service.py` | 默认文档资格查询仅投影 doc_id 与实际使用的两个状态字段，移除整行 JSON 和旧包装读取。 |
| `backend/tests/unit/test_small_scope_retrieval.py` | 增加五类范围键、多文档、NULL、中英文、数字、文件名的真实 PG 逐条/分数等价性及计划形状测试，并测试资格投影语义。 |
| `backend/tests/unit/test_scoped_lexical_reuse.py` | 验证网关及并行/串行分支调用次数、回退前后逐条相同、空结果复用、部分失败不缓存、输入隔离与调用间隔离。 |
| `backend/tests/unit/test_scoped_retrieval_bench.py` | 验证只读事务、admin_diagnostic 身份、显式范围、默认时限、失败后继续、比较及错误信息输出。 |
| `backend/tests/unit/test_lexical_candidate_driven.py` | 小范围结构断言更新为按已命中 id 读取正文。 |
| `backend/tests/unit/test_lexical_index_admission.py` | 冻结旧实现的测试辅助代码从最终结果 JOIN 提取真实表名，避免把新的范围 CTE 当作底表。 |
| `scripts/dev/scoped_retrieval_bench.py` | 增加逐题网关只读影子基准及离线结果比较，输出候选顺序、分数、耗时、状态和超时。 |
| `scripts/acceptance/offline_manifest.json` | 三个新增测试模块登记到现有全文检索组。 |
| `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` | 末尾追加被替换路径、保留路径及原因。 |
| 本报告 | 记录实现边界、实际测试及中间机验证方法。 |

1. 五类精确范围键均包含 doc_id，先取文档集合只是必要条件预筛；候选、tail、标题的精确版本/生命周期判断仍在原位置执行。索引判断使用同一语句快照、同一 tsquery，所有评分表达式、候选上限和总排序键保持原样。超过 32 份及非 keyed 查询保留原路径；没有新增索引或配置。
2. 原约 694/740 行的并行与串行分支互斥，单次 hybrid 本来只执行其中一个。代码中可重现的重复链是 `search_kb_linearrag_with_meta → lexical safety net → router/graph fallback → hybrid`。缓存键包含查询、完整范围、上限、searchable、优先词、facet、标题及 facet 文档列表；仅缓存完整成功读取，复制候选避免消费者修改缓存；不跨包装器调用复用。交付前资格检查继续执行。中间机原测量没有随本任务提供完整调用栈，不能断言其两条记录必然都来自这条链。
3. `eligibility_reason` 仅使用 source_version_state 和 default_retrieval_excluded；原生列值与 JSON 中这两个值相同，仍按原逻辑处理 NULL、缺失文档、历史授权、去重及输入顺序。其它调用方只接收筛选后的 id 和排除计数，不依赖 source_state 包装。

## 实际验证

均从工作区根目录运行。普通测试初始化会访问 PostgreSQL；为避免其自动启动私有 Redis，显式指定一个未启动的测试 Redis 地址：

```bash
TEST_REDIS_URL=redis://127.0.0.1:16379/15 \
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/yxdp2-scopefirst-pycache \
backend/.venv/bin/python -m unittest \
  tests.unit.test_small_scope_retrieval \
  tests.unit.test_scoped_lexical_reuse \
  tests.unit.test_scoped_retrieval_bench -v
```

结果：**0 项执行，测试初始化失败**，异常类别为 psycopg.OperationalError；本机 PostgreSQL 连接不可用。未执行真实 PG SQL、计划或数据等价性验证。

随后使用临时离线包装器 `/tmp/yxdp2_scope_offline.py`：禁用所有网络和数据库连接、阻止敏感配置文件读取、跳过会启动基础设施的测试 bootstrap，失败仅打印测试 ID、异常类别及位置。该包装器用于 mock/SQL 生成单元测试，不能证明 PG 运行正确。

```bash
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/yxdp2-scopefirst-pycache \
backend/.venv/bin/python /tmp/yxdp2_scope_offline.py \
  tests.unit.test_small_scope_retrieval \
  tests.unit.test_scoped_lexical_reuse \
  tests.unit.test_scoped_retrieval_bench
```

结果：**16 通过，0 失败，0 错误**，另有 2 个 PG 夹具类跳过。初次新增测试暴露的两个夹具断言问题已修正：无汉字 facet 查询本就从 gin_ids 复用 admission；网关夹具需提供权威文档标题。

最终扩大回归：

```bash
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/yxdp2-scopefirst-pycache \
backend/.venv/bin/python /tmp/yxdp2_scope_offline.py \
  tests.unit.test_lexical_index_admission \
  tests.unit.test_lexical_scope_hash_membership \
  tests.unit.test_lexical_scan_scope \
  tests.unit.test_lexical_candidate_driven \
  tests.unit.test_lexical_materialized_scope \
  tests.unit.test_lexical_single_character_admission \
  tests.unit.test_lexical_body_flag \
  tests.unit.test_lexical_bench \
  tests.unit.test_document_retrieval_gateway \
  tests.unit.test_small_scope_retrieval \
  tests.unit.test_scoped_lexical_reuse \
  tests.unit.test_scoped_retrieval_bench \
  tests.unit.test_lexical_generic_term_scoring.LexicalFailureTests.test_expired_deadline_is_explicit \
  tests.unit.test_lexical_generic_term_scoring.LexicalFailureTests.test_sql_exception_is_not_silently_empty
```

结果：unittest 计数 **150 run，148 通过，0 失败，0 错误**；另有 **8 条跳过记录**（2 个单独 PG 测试与 6 个 PG 夹具类；类跳过未计入 testsRun）。

先前还尝试整个 `test_lexical_generic_term_scoring` 模块：146 通过、1 失败、5 错误、8 条跳过记录；1 个失败来自临时包装器全局禁用 logging 导致 assertLogs 无法捕获，已修正包装器并在最终命令中通过该测试；5 个错误来自两个直接连接 PG 的入口及三个省略 conn、会申请数据库连接的旧测试。本轮未修改这些旧测试或服务初始化机制。

- `git diff --check`：通过，0 条问题。
- 修改的三个生产模块、三个新增测试、基准脚本的 AST 解析：7 通过，0 失败；manifest JSON 解析：1 通过，0 失败。
- `PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/yxdp2-scopefirst-pycache backend/.venv/bin/python scripts/dev/scoped_retrieval_bench.py --help`：退出码 0。

PG 夹具已静态复核：所有新增 retrieval_chunks 夹具插入均填写 `chunk_tsv=to_tsvector('simple', ...)`；修改参数前使用 `list(c.params)`，不原地修改 tuple。计划测试只检查范围索引输入的节点形状与 Actual Rows，不用耗时断言。未执行的测试不能视为通过。

## 中间机影子基准交接

本轮未连接中间机。部署前后用相同问题、资料和候选预算分别生成报告，不延长默认 3.5 秒时限：

```bash
PYTHONPATH=backend:. backend/.venv/bin/python scripts/dev/scoped_retrieval_bench.py \
  --questions questions.json --doc-ids DOC_A DOC_B DOC_C DOC_D DOC_E DOC_F DOC_G \
  --candidate-budget 20 --out after.json

backend/.venv/bin/python scripts/dev/scoped_retrieval_bench.py --compare before.json after.json
```

未指定 actor 时只读查询第一个有效管理员；也可使用 `--actor-user-id` 显式指定。`--lexical-only` 可单独诊断，但不能替代正常网关目标验收；前后选项必须一致。每题独立只读事务，异常回滚后继续下一题，不重试；报告只包含问题摘要，不导出问题或正文。比较检查候选顺序及分数、问题摘要和范围/选项，并单独列出状态变化；p95 使用最近秩定义，同时统计 1.5 秒内 complete 且未超时的题数。

Now：实施、离线回归、真实 PG 验证夹具和只读影子脚本已交付。

Later：真实 PG 等价性/计划、中间机 47 题影子结果；原调用栈与实测记录对应关系，以及其它 >50 ms SQL 需有真实数据库测量才能报告。

Not needed：新表、新索引、新配置、新服务、修改检索时限/打分/召回、内容发布或技能代码改造、模型策略修改、Git 写操作。
