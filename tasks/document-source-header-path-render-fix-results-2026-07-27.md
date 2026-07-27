# document_source 表格行 header_path 渲染修复 —— 执行结果

> 日期：2026-07-27
> 分支：`fix/document-source-header-path-render`（基线 `main = origin/main = 1fbd4c11`，即 `8aefe68b` 的父提交）
> 提交：
>   - `8aefe68b fix: render table header paths as text in document_source chunks`
>   - `461e6dc4 test: stop preflight test from writing into the shared retrieval index`
> 计划沿革：v1~v11（`…-fix-plan-{,v3~v11}-2026-07-27.md`，保留为 review ledger）
> 复核：Codex closure-only round-9 判 CHANGES REQUIRED（2 P1）→ 已全部关闭（见 §7）→ round-10 判 **APPROVE，分支可合并**。round-10 的三条 P2 均为 Later（L11 / L7 / 见 §5），不阻塞
> 合并状态：**未合并**，等待用户明确指示

## 1. 根因

`document_mineru_ir_service.py:828-837` 把每个表头路径条目写成对象：

```python
{"axis": "column", "cell_id": "...", "text": "药物", "row_index": 1, "column_index": 1}
```

`document_source_retrieval_service.py:122` 把**整个对象**交给 `_compact()`，其内部为 `str(value)`（`:42-43`），于是 Python dict repr 被写进 `chunk_text`。该文本同时是 BM25 `chunk_tsv` 的输入与 Qdrant embedding 的输入，受影响切片中 60–80% 的字符是 cell_id 哈希与网格坐标。

**性质**：结构化元数据的序列化契约错配，**不是**切片边界算法问题，与存储层无关。

## 2. 已交付的代码改动

`backend/app/services/document_source_retrieval_service.py`

- 新增 `_header_label()`：dict 取 `.text`，仍接受历史纯字符串形态。`_compact` 未改（另有 6 个调用点）。
- `:124` 标签去重语义写死：原 `value not in headers` 对 dict 列表恒为真、从未生效；改为仅当 `label == value` 时省略标签，多级路径保留上层。
- `retry_document_source_index` 复用判定收紧为 `retrieval_mode == "hybrid"` 且 `semantic_ready is True` 且 `embedding_status == "remote_ok"`（`is True` 而非 truthiness，畸形的 `1`/`"true"` 不合格）。identity 四字段、`chunk_count > 0`、`receipt.chunk_count == 数据库计数` 三项既有守卫原样保留。`ensure_document_source_index` 语义未动。

`backend/tests/unit/test_document_source_retrieval_service.py`

- fixture 由字符串数组改为真实 dict 形态（`_header()` helper）。**这是本 bug 长期未被发现的直接原因**：旧 fixture 用的形态生产者从不写出，断言正确但输入失真，测试长绿。
- 新增 8 个测试：正文不泄漏对象身份、历史字符串形态兼容、标签语义三态、`ensure` 保持复用 lexical-only、retry 复用契约（semantic 七种降级形态 / identity 四字段 / chunk_count 两种）。

## 3. 验证证据

### 反证（证明测试真能抓住缺陷，而非恰好通过）

| 撤销的修复 | 结果 |
|---|---|
| `_header_label` | 5 个测试变红，精确复现线上文本：`表格行：{'axis': 'column', 'cell_id': 'dcell_h1', 'text': '药物', ...}: 拉莫三嗪` |
| retry hybrid 三条件 | 7 个 subTest 变红（`AssertionError: True is not false`） |

### 测试

```
backend.tests.unit.test_document_source_retrieval_service          32 tests OK（基线 24）
10 模块回归（改动前后各一次）                                       232 tests OK（基线 224）
```

命令（**基线记录的 `python3 -m unittest` 会报 `ModuleNotFoundError: No module named 'app'`**）：

```
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest <module> -v
```

## 4. 数据操作（用户批准：测试数据可弃、引用断链可接受）

### 删除

四个 run 的 document_source 投影，Qdrant 先于 PG：

```
distill-20260716-e8717f27de              198 条（抗癫痫共识，不重建）
distill-20260724-87ad372b38              314 条（触发文档，重建）
run-1                                      3 条（测试残留）
scope-full-anti-seizure-adr-20260711-r7   38 条（不重建）
                                   合计  553 条
```

Qdrant 用既有 `delete_qdrant_by_run()`（过滤 `run_id` + `source_scope` + `projection_kind`，`wait=true`）；PG 单事务限定 `source_scope='document_source'` + 四个 run_id。

### 重建

触发文档经 `retry_document_source_index`（与 admin endpoint 同一条身份绑定路径）从其自有 `document_ir.json` 重投影，**不涉及解析或 OCR**：

```
reused=False  retrieval_mode=hybrid  semantic_ready=True  embedding_status=remote_ok  chunk_count=314
```

### 验收（全部 PASS，**在最后一次回归之后重跑**）

```
case/kb 未受影响                    case=13008  kb=7576（与执行前基线一致）
document_source 重建为 314 条
四类字段名零残留                     'axis' / 'cell_id' / 'row_index' / 'column_index' → 0
全部行属于触发 run
PG ↔ Qdrant 双向集合相等             PG 314 / Qdrant 314；Qdrant\PG=0；PG\Qdrant=0
每个 Qdrant payload 身份正确         run_id / doc_id / file_id / paragraph_id / page_no /
                                    source_scope / projection_kind / embedding_identity
doc/file 身份为触发文档
```

`reused=false` 仅为 `retry_document_source_index()` 的当次返回值，**receipt 未持久化该字段**；重建事实由 314 行统一的 `created_at` 与 receipt 更新时间佐证，不应表述为「receipt 显示 reused=false」。

重建后样本：

```
表格结构状态：structured
表题：表 4 1998 年 Oslin 建议的 ARD 的诊断标准^{[88]}
表格行：分层诊断: 1.很可能的ARD；诊断标准: (1)诊断标准包括以下情况:1痴呆的临床诊断距离最后一次饮酒最少60d以上;…
```

## 5. 执行中发现的运行环境问题

**脚本化调用 `retry_document_source_index` 会自我死锁。** `ensure_pg_schema()` 以进程内 `_schema_verified` 缓存控制 DDL 只跑一次；在**新进程**中它尚未预热，而 `replace_retrieval_chunks_by_run` 会在**另一条连接**上执行 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`（需 ACCESS EXCLUSIVE），此时外层连接已在事务中持有 `retrieval_chunks` 的 ACCESS SHARE 锁，两者互等。

`pg_stat_activity` 实况：

```
73573  idle in transaction  SELECT COUNT(*) AS n FROM public.retrieval_chunks
73576  active  Lock/relation  ALTER TABLE public.retrieval_chunks ADD COLUMN IF NOT E…
```

长期运行的 backend 不会触发（启动即预热）。**任何以脚本方式调用该路径的场景，必须在开启事务之前先单独调用一次 `ensure_pg_schema()`。**

## 7. Codex round-9 复核关闭的两项（均为本方交付缺陷）

### P1-1 十模块回归会真实写入共享检索库

`test_document_distillation_pipeline.py` 的 `test_preflight_writes_ir_coverage_and_raw_structured_sidecars` patch 了 `get_conn` 与 `persist_parse_run`，却**未 patch `index_document_source_run`**（该文件中出现次数为 0）。`prepare_preflight()` 在 `document_distillation_pipeline.py:851-859` 真实调用它，而它自建 PG 连接并直连 Qdrant，完全绕过被 patch 的 `get_conn`；`tearDown` 只清临时目录，投影行留存。

时间戳铁证：

```
12:38:52  触发 run 重建 314 条 → 验收 ALL CHECKS PASSED
12:40:18  十模块回归写入 run-1 三条        ← 结果文档声称 314 时实际已是 317
```

**本方过程错误**：验收通过后又执行了会改数据的回归，却未重新验收；且更早已观察到 `run-1` 污染计数由 1 变 0，未追根因。

修复 `461e6dc4`：补 patch 并断言其被调用。**验证**：清除 `run-1` → 重跑完整十模块回归 → `document_source` 仅剩 `distill-20260724-87ad372b38 | 314`，未重现。

### P1-2 一致性验证是单向的

原验收从 PG 的 `chunk_id` 派生 `point_id` 再 retrieve，只能证明「每个 PG 行都有 point」，无法发现「Qdrant 有 PG 不存在的 point」。改为 scroll 整个 collection 双向比对后发现 128 个 orphan：

```
run distill-20260725-90de974144 / doc_e16aa8cc43013d4013893e0941ee9729
doc_title = PPI_说明书包_精简版_20260511/兰索拉唑
document_parse_runs 记录数 = 0
```

非本次操作产生（不在删除清单四个 run 内），属历史双写遗留；因 resolver 需精确授权 `run_ids` 而该 run 无 parse 记录，当前不可被检索到。

经用户批准删除。删前快照存证：`tasks/document-source-header-path-fix-evidence-2026-07-27/orphan-qdrant-points-distill-20260725-90de974144.json`（128 点全量 payload）。

删除后最终审计：

```
PG 314 / Qdrant 314    Qdrant\PG = 0    PG\Qdrant = 0
```

**教训**：集合一致性必须双向验证；单向派生只能证明其中一个方向。

## 6. 当前状态与后续

- 旧文档 `doc_9c35aec32cf5d0bf96f100c25b2f2f69`（抗癫痫共识）、`scope-full-…-r7` 的 source 投影已删除且未重建。其 resolver 将返回 `source_chunk_count=0`，文档页会进入需重建状态 —— 按用户决定，后期自行重新上传。源 PDF 完好（`storage_status=available`，sha256 与 `files.file_sha256` 一致）。
- 未合并到 main。

### 遗留项（未做，各有理由）

| 项 | 内容 |
|---|---|
| L1 | 前端三处同类错配：`DocumentTableViewer.tsx:92`、`CurrentDerivedDocumentView.tsx:129-130`、`DocumentContentReview.tsx:88` 及 `api.ts:8851/:9236` 类型声明（`string[]` 实为对象数组），有表格证据时显示 `[object Object]` |
| L4 | document_source hybrid 检索路径未执行 `is_searchable` 过滤（`pg_fts.py:266` 默认 `False`、`pg_qdrant_stack.py:190-218` 不传、Qdrant filter 无该字段）。**该字段绝非死字段**，消费者至少五处，禁止以此为由删列 |
| L7 | receipt 解析失败安全：`json.loads` 结果非 dict 时 `receipt.get` 抛 `AttributeError`；`chunk_count` 非数字时 `int()` 抛 `ValueError` |
| L8 | 投影层类型边界：`header_path_json` 元素定义 `TypedDict`、收窄 `_header_label` 签名。`_compact(value: Any)` 的 `Any` 是本 bug 入口。参考 Docling `SerializationResult`、Unstructured `element.text` / `metadata.text_as_html` 分离——用类型而非纪律阻止结构对象流入文本口径 |
| L10 | `SOURCE_PROJECTION_SCHEMA` → v2 + ensure schema gate。本轮不需要（投影已清空重建），仅服务未来投影版本治理 |
| **L11** | **retry 的「完整 hybrid」未绑定 embedding identity** —— 与本轮已修的 F18 是同一类缺陷的另一面：receipt 的复用条件没有覆盖全部会让投影失效的维度。`upsert_document_source_semantic_chunks` 返回 `embedding_identity`（`vector_qdrant.py:454`），但 `index_document_source_run` 构造 receipt 时丢弃它（`document_source_retrieval_service.py:250-264`），retry 复用判定也不比较它；而语义搜索**按 `embedding_identity` 精确过滤**（`vector_qdrant.py:801`）。故 embedding model/revision/dimension 一旦变更，旧 identity 的向量会被搜索全部排除，retry 却仍可能答 `reused=true` 而永不重建。修法：receipt 落 `embedding_identity`，显式 retry 复用时与当前 `distilled_embedding_identity()` 精确比较，并补一条旧 identity 的反例测试。当前 314 个 payload 均为当前 identity，故不阻塞本次合并 |
| — | `CLAUDE.md` 记录的测试命令 `python3 -m unittest …` 在当前环境不可运行，应改为 `PYTHONPATH=backend backend/.venv/bin/python -m unittest …` |

### 明确不做

更换切片框架或引入 Docling/Unstructured 依赖（其**契约**已由本次修复实现，换框架需推翻 MinerU IR 层与发布门禁精确比对契约）；更换 MinerU；改 `header_path_json` 存储结构（`document_distillation_publish_service.py:275-278` 做精确相等比对）；现在换 pgvector（本 bug 与存储无关；document_source 仅占 chunk 总量 2.6%，改造波及 case 13008 + kb 7576 两条主检索路径、19 个文件、1147 行 `vector_qdrant.py`，且 pgvector 未安装）。
