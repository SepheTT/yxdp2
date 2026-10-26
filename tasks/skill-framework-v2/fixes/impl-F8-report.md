# F8 续表投影实现报告

## 目标与结论

在同一 parse run 内恢复续表行的完整表题、列名和列顺序；不修改原始解析事实、OCR、检索排序/打分、check_runner 或运行配置。

工作区为 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablecont`，分支 `fix/document-table-continuation-caption`，初始 HEAD 为 `8fee372c4a322fceadf53d9966bb433171dfe8f8`，开始时工作区干净。未执行 Git 写操作、真实库写操作或服务启停。

## 已核实的因果链与入口

- `document_parse_orchestrator_service.persist_document_ir_rows` 将 IR 的 caption/header_rows 等事实写入 `document_tables`；`caption_json` 等字段与 IR 的 `caption` 等字段对应。表格预览读这些结构记录，但检索投影的权威输入是 parse run 固定、经过哈希验证的 IR 文件，不应在行渲染中另查数据库。
- `document_retrieval_projection_service.build_document_retrieval_projection` 为 V2 生成带“表题：/表格行：/表格结构状态：”的完整文本。
- `build_document_retrieval_projection_v3` 为 V3 生成 evidence/search 双文本；`rebuild_v3_evidence_text` 回放证据。
- `document_source_retrieval_service.build_document_source_chunks` 为兼容 document_source 和旧 KB 表格投影提供相同的行渲染能力。旧 KB `_build_document_chunks` 经此入口，故同步接入同一个续表解析器。
- 原代码只使用当前表自己的 caption/header_path；合并单元来源 ID 附加在行 ID 列表尾部。因此标题缺失、重复表头被当数据行、rowspan 值移到行尾有同一个投影层修复点。

## 改动文件

1. `backend/app/services/document_retrieval_projection_service.py`：新增纯投影视图解析器，接入 V2/V3；复用行渲染/线性化路径；新增续表行的版本化回放与投影策略身份。
2. `backend/app/services/document_source_retrieval_service.py`：兼容投影接入相同解析器。
3. `backend/app/services/canonical_ingest_service.py`：计算待复用投影身份时包含续表策略，保持与 builder 一致。
4. `backend/tests/unit/test_document_table_continuation_projection.py`：14 项新增单测，全部为虚构设备手册内容。
5. `backend/tests/unit/test_document_rag_vnext_builders.py`：更新既有投影身份预期，显式包含新增策略。
6. `scripts/acceptance/offline_manifest.json`：登记新增测试模块。
7. 本报告。

## 续表判定与渲染

- 在 parse run 分组内按 `order_index` 排序判定，不依赖输入列表顺序。
- A：仅整条表题匹配 `续表\s*([0-9]+)` 时查找同组 `表\s*([0-9]+)` 开头的完整表题。数字按完整捕获值匹配，不用前缀匹配；支持半角/全角空白。重复编号优先取最近的前序表，否则取同组匹配表。找不到保持原样。继承后的表题统一保留一个“（续）”。本表无表头且列数相同时才继承列头，已有表头保留。
- B：本表无表题、无表头，且与前一张表的 order_index 差恰好为 1、同 parse run、同页或紧接下一页、列数相同、前表有有效表题，才继续判断。
- B 的证据之一为：本表第一行按列展开后的文字与前表每列的表头文字逐一相等。命中时仅在投影视图中去掉重复表头行，原始 row/cell/row_count 不改。
- B 的另一证据为：本表位于前表末页的下一页，且为该页首表。页首判定还计入横跨该页的更早表，避免把中途出现的表误认作首表。
- 列数不同、缺少前表表题、order/page 不相邻、跨 parse run、同页首行不匹配、下一页非首表等情况不推断。已有 header_rows 元数据也会阻止 B，即使对应表头文字缺失。
- 继承列头后为 cell 的投影副本补充原始表头路径，继续调用现有 `render_table_row` / `linearize_table_row`。新增的列排序只作用于已认定续表的投影视图；rowspan 来源仍用原 slot_map 的 `merged_inherited → origin_cell_id`，按来源 cell 的 column_index 归位。
- 原始 IR、原始解析记录及结构预览不写回、不合并。`structure_status` 保持原值；现有投影逻辑读取解析器的状态，没有“补齐表题/表头后自动升级 structured”的判定。因此 `needs_human_review` 仍保留，补全不会绕过结构质量门禁。

## 证据身份、哈希及新旧共存

文本发生变化，哈希也必须变化；不沿用旧哈希伪装成同一份证据。

- V2：沿用 `canonical_chunk_id`（包含 text_hash）和现有 source_ref 铸造方式。新增上下文使相关行 text_hash/chunk_id 改变；table_id、row_id、cell_id、页码等源位置不变。
- 兼容 document_source：同样沿用其现有包含文本哈希的 ID 公式；重建后得到新行 ID，不能把旧 ID 当作新文本的 ID。
- V3：继续使用现有 projection_id/source_unit_id/window_index 铸造 chunk ID，exact_evidence_scope、凭证签发和校验代码均未修改。表和行的原始 ID 保持不变；新的投影实例拥有新的 projection_id/chunk_id。
- 仅新增的续表行使用 `serialized_evidence_kind=table_row/continuation-v1`；其 evidence_text/search_text 均包含完整继承上下文，evidence_text_hash/search_text_hash 由现有函数计算。派生表题段明确标为 continuation_caption，并记录来源表 ID，继承表头保留原表头 cell ID。
- 旧 `table_row/v1` 始终使用原始 IR 和原始顺序回放，不经过续表补全。这保留了旧证据文本、字符范围和哈希，包括旧版 rowspan 来源排在尾部的行为。新增测试同时验证旧/新两种回放和哈希。
- 新 `table_continuation_policy=table_continuation/v1` 显式进入 V3 projection_identity_hash。测试发现单纯向 chunk_policy 添加字段会被旧身份函数忽略，已补充身份计算分支并固定测试：新旧身份必须不同。缺少该字段的历史策略继续按旧公式校验。
- 现有 `projection_repair` 先构建新版本，再走 staging/验证/原子切换；旧投影及证据快照保留，旧检索版本被 supersede，新查询使用新 active pair。不会原地改写旧投影/旧凭证文本。原快照的哈希回放不因本次渲染改变而失败。
- 生命周期边界仍生效：旧 active scope 不能冒充新 active scope；对已 supersede 的版本发起当前源读取可能按现有规则被拒绝。旧引用不自动改绑到新文本，使用新内容须重新读取并取得新凭证。这与文本篡改导致的旧哈希失败不同。

## 已入库单文档如何生效

已有函数入口，无需新增脚本：

`document_ingest_request_service.create_ingest_request(operation_kind='projection_repair', target_parse_run_id=当前活动解析版本)` → `canonical_ingest_service.run_canonical_ingest`。

`_resolve_parse_run` 的 projection_repair 分支核对目标必须仍是当前活动解析版本，加载其已保存 IR 并校验原解析凭据，不调用 parser/OCR。新策略身份防止复用旧投影。本次没有对真实文档执行该流程。

以下为仓库根目录下对单个文档执行的准确命令，将 `DOC_ID` 换成目标 ID。配置必须已由进程环境提供，现有 ingest 模式必须为 active；命令不修改全局模式，并禁用配置文件读取。要求原文件和固定的 IR/解析凭据仍存在，PG/Qdrant/embedding 可用。同步执行已有流程，无须另起 Redis 队列任务。

```bash
PYTHONPATH=backend backend/.venv/bin/python - DOC_ID <<'PY'
import sys
from unittest.mock import patch

with patch('app.core.config._load_env_file'):
    from app.core.database import fetch_one, get_conn
    from app.services.document_ingest_contract import unified_ingest_mode
    from app.services.document_ingest_request_service import create_ingest_request
    from app.services.canonical_ingest_service import run_canonical_ingest

    if unified_ingest_mode() != 'active':
        raise SystemExit('Existing ingest mode must be active; no mode changed')
    with get_conn() as conn:
        document = fetch_one(
            conn,
            'SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s',
            (sys.argv[1],),
        )
        if not document or not document.get('active_parse_run_id'):
            raise SystemExit('Document has no active parse run')
        request = create_ingest_request(
            conn,
            doc_id=sys.argv[1],
            operation_kind='projection_repair',
            target_parse_run_id=document['active_parse_run_id'],
            created_by='f8-projection-rebuild',
        )
        conn.commit()
        result = run_canonical_ingest(conn, request_id=request['request_id'])
        print({key: result.get(key) for key in
               ('request_id', 'status', 'parse_run_id', 'projection_id')})
PY
```

此命令适用于 canonical `kb_documents` 当前解析版本；历史 workbench document_source 的已有 `retry_document_source_index(run_dir)` 是另一兼容重建入口，其替换旧检索行不提供 V3 多投影快照语义，不能混当作 canonical projection_repair 使用。

## 验证结果与限制

标准 unittest 入口首先被测试包的专用 Redis 启动阻断：沙箱不允许 `bind(127.0.0.1, 0)`，报 EPERM。没有启动共享服务或放宽隔离。

因此在 `/tmp/f8_offline_tests.py` 使用临时离线 harness：设置测试模式与临时存储、阻止受保护文件访问、阻止网络访问及 PG 连接；跳过需真实 PG 的明确测试类。harness 不属于生产改动，也没有把依赖服务的测试伪装成通过。

最终结果：共选择 629 项，603 项通过，26 项因 PG 不可用未运行，0 失败。

| 分组 | 选择 | 通过 | 未运行 |
| --- | ---: | ---: | ---: |
| F8、V2/V3 builder、document_source_retrieval、document_source_continuations、KB 表格投影、canonical ingest、ingest lease、EvidenceToken | 162 | 147 | 15 |
| 全部 19 个 `test_*check_runner*.py` 模块 | 292 | 282 | 10 |
| retrieval boundary/adapters/consumers/gateway、source reading、quote publication、formal evidence projection | 175 | 174 | 1 |

新增 F8 模块的 14 项全部通过；覆盖 A/B/C、输入不变、跨 parse run 隔离、历史序列化回放、哈希随文本变化及新旧策略身份分离。`git diff --check` 通过，manifest JSON 可解析。

check_runner 的聊天 DOM 单测原 tsx CLI 因沙箱不允许创建 IPC 管道失败；同一脚本经 `node --import tsx src/components/chat/ChatView.check-runner.dom.test.tsx` 通过。最终离线 harness 只将该 CLI 调用转为这一等价入口，测试断言和被测文件未修改。

未运行项：

- document_source_retrieval：CurrentDocumentSourceChunkReaderTest 13 项、CurrentDocumentSourceTableRowOrderTest 2 项。
- check_runner：SnapshotPGTests 2 项、TrialStatusPGTests 1 项、TableObjectPersistencePGTests 3 项、TrialPersistencePGTests 2 项、TrialPreparePGTests 2 项。
- GatewayHardDeadlineTests.test_real_postgres_slow_scope_is_cancelled_and_timeout_restored 1 项（其自身检测到 PG 不可用后跳过）。
- 真实 PG/Redis/Qdrant 端到端投影修复、真实文档重建及部署后验证均未执行；不能将离线回放测试当作真实库激活验收。

离线执行命令与日志：

```bash
PYTHONPYCACHEPREFIX=/tmp/f8-pycache backend/.venv/bin/python /tmp/f8_offline_tests.py --skip-pg \
  backend.tests.unit.test_document_table_continuation_projection \
  backend.tests.unit.test_document_rag_vnext_builders \
  backend.tests.unit.test_document_source_retrieval_service \
  backend.tests.unit.test_document_source_continuations \
  backend.tests.unit.test_kb_table_projection \
  backend.tests.unit.test_canonical_ingest_v3 \
  backend.tests.unit.test_document_ingest_lease \
  backend.tests.unit.test_tool_runtime_evidence_tokens
```

全部 check_runner 模块按 `backend/tests/unit/test_*check_runner*.py` 枚举后传入同一 harness。证据组为 `test_document_retrieval_boundary`、`test_document_retrieval_v3_adapters`、`test_document_retrieval_consumers`、`test_document_retrieval_gateway`、`test_document_source_reading_service`、`test_document_source_quote_publication_service`、`test_evidence_token_formal_evidence_projection`。

最终日志：`/tmp/f8-final-related.log`、`/tmp/f8-final-check-runner.log`、`/tmp/f8-final-evidence.log`。这些是本机临时文件。依赖服务可用时，应使用仓库标准 `backend/.venv/bin/python -m unittest backend.tests.unit.<模块> -v` 入口补跑上述 PG 项，无需修改测试文件。

Now：本次投影层实现及离线验证完成。Later：由有权限的操作者对目标文档执行上述 projection_repair 并补验真实库。Not needed：重新 OCR、解析器修改、检索排序调整、check_runner 修改、跨文档合并。

## Claude 审查补记（2026-10-16）
- 审查结论：只改检索投影、不改解析原始结果；新旧证据文本分别回放；策略身份进入投影身份哈希，重建会产生新投影而不是原地改写。接受。
- 真实库只读试算（51 份已入库文档、488 张表，脚本只调用 resolve_table_continuations，不写库）：认定续表 31 张，均为跨页表或“续表 N”，未见误认；审方规则共识中同页拆开的“表 5 某品种(口服制剂)”后半张（20 行）补上了表题与列名。
- Claude 小改：把“首行是否重复前表表头”抽成 repeated_header_row，“续表 N”在本表无自有表头时也丢掉重复表头行（原只在无表题续表时丢）；新增 2 个测试。带自有表头的表，其表头行仍按现有行为投影为一行（全平台既有行为，不在本次范围）。
- 生效方式：合并后由 Claude 在本机对审方规则共识执行 projection_repair（不重新 OCR），再重跑 old60。

READY
