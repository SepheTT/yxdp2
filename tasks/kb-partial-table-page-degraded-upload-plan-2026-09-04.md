# 知识库部分表格页降级上传——最小开发计划

状态：已确认并开发完成
日期：2026-09-04
替代关系：本文件是新的开发依据；`kb-table-alignment-degraded-activation-plan-2026-09-03.md`仅保留为历史事故证据，不继续修订。

## 1. 唯一目标

对于新上传、采用`mineru_table_first`解析的PDF：如果文档整体结构合法，只有部分页面的表格文本无法通过现有page-local alignment校验，则排除这些页面，以剩余安全内容完成索引并进入`ready_with_warnings`，而不是让整份文档或后续任务失败。产品语义固定为“任务级不阻断、证据级隔离”：模型入口继续执行，但只消费可证明安全的剩余内容；没有安全内容时跳过该来源并返回证据不足，不把已知不可靠页当证据。

完成不以“接口返回200”为准，而以一个三页fixture证明：

- 第1页包含唯一标记`SAFE_ALPHA`；
- 第2页包含无法通过alignment的表格和唯一标记`EXCLUDED_TABLE_BETA`；
- 第3页包含唯一标记`SAFE_GAMMA`；
- 上传后文档可搜索，`SAFE_ALPHA`和`SAFE_GAMMA`可检索；
- active projection、`kb_chunks`、retrieval PG、Qdrant、知识库问答、Default Agent KB search、三个原文旁路和Workflow v2最终模型上下文中，`EXCLUDED_TABLE_BETA`出现次数均为0；
- UI显示“文档可用，但第2页因表格校验失败已排除”。

## 2. 已核对的当前事实

1. `document_parse_orchestrator_service._validate_mineru_table_page_contract()`目前在发现失败页后直接抛出`structured_table_page_alignment_failed`，因此整份上传失败。
2. alignment调用目前早于后续部分page/item/coverage完整性检查；如果要允许降级，必须先证明结构整体合法，不能把未知或损坏输入降级成成功。
3. canonical ingest目前固定构建Retrieval Projection v3。
4. 当前activation已经具备projection状态校验、PG/Qdrant/本地chunk三路验证和原子active pointer切换；本轮应复用，不重写并发/lease/timeout协议。
5. Chat优先读取`kb_chunks`，但读取失败后可能回退到PDF `inline_context`；Agent的`read_reference_file`和sample路径也可直接读取原文件。Workflow v2还会从active parse加载完整Document IR。这四处必须改为消费同一安全过滤结果，而不是阻断整个任务。

开发前只做一次错误身份确认：当前失败必须确认为`structured_table_page_alignment_failed`并能给出具体失败页。若现场实际错误是`table_html_dimensions_invalid`、OCR timeout、coverage/identity错误或其他code，本计划不适用，停止并按该真实根因另行讨论，不把不同故障混在一起。

## 3. Now

### 3.1 只允许一种降级

调整MinerU表格合同校验顺序：先完成现有page identity、item identity、coverage、candidate完整性和native page text可用性检查；任一检查失败仍走原hard failure。

只有以下条件全部满足才允许降级：

- 输入是新建的canonical PDF parse；
- strategy是`mineru_table_first`；
- structured payload及页覆盖完整；
- native alignment扫描完整；
- 唯一失败是某些页面的表格cell低于现有阈值，或该页表格没有可用于alignment的有效cell。

`execute_parse_plan()`增加显式、默认关闭的`allow_table_page_degradation: bool = False`。只有canonical ingest创建新parse时传`True`；ensure/re-entry只重放已验签artifact，不重新执行降级判定。document distillation及其他共享caller不传或显式传`False`，继续抛原`structured_table_page_alignment_failed`，防止范围外流程被意外放行。

满足条件时不再抛出整份失败，而是生成最小收据：

```json
{
  "contract_version": "table_page_safety/v1",
  "mode": "exclude_pages",
  "excluded_page_numbers": [2],
  "reason_codes": ["table_alignment_failed"],
  "checked_page_numbers": [],
  "checked_cell_count": 0,
  "minimum_similarity": null,
  "threshold": 0.9,
  "receipt_hash": "sha256:..."
}
```

`excluded_page_numbers`就是未通过现有page-local gate的唯一升序页集合。扫描异常、页码不可信、候选页缺失、原生文本不可用、结构矩阵非法等情况不得生成该收据。

### 3.2 持久化收据，不新增数据库字段

- 在现有parse artifact generation中增加可选`table_page_safety.json`，并由现有manifest/files/hashes覆盖。
- degraded parse必须存在并通过hash验证；普通full parse不生成该文件，现有artifact与hash行为保持不变。
- re-entry只从`document_parse_runs.artifact_paths_json`指向的artifact读取并复验，不重新计算或猜测排除页。

### 3.3 生成最小安全投影，不创建通用v4协议

- 保持现有Projection v3及normal路径不变；仅新增一个degraded builder分支。
- degraded builder按以下唯一规则计算权威页集合，不允许只看顶层`page_no`：
  - block取`block.page_no`、`block.source_ref.page_no`、`block.source_ref.source_item_page_no`、`block.source_boundary_receipt.page_no`和`block.source_ref.source_boundary_receipt.page_no`全部有效值的并集；任一存在但不是正整数、五处均无页或两份receipt相互冲突时排除该block；
  - table按整表处理，取`table.page_no`、`table.page_numbers[]`及所属全部row/cell的`page_no`并集；任一页字段缺失/非法，或并集与excluded set相交，则caption、row、cell和footnote全部排除，不拆表抢救；
  - figure及其node/edge在本次degraded builder中全部排除，不新增视觉来源推断。
- 任何权威页集合与excluded set相交的unit全部丢弃；页来源缺失、不合法或冲突的unit同样丢弃。
- retained unit若要使用annotation上下文，必须沿其section/list/semantic group node ID找到`heading_block_id`，再用同一block权威页算法证明标题页集合与excluded set不相交。任一node/heading缺失、页来源非法/冲突或命中excluded时，不阻断unit正文，但必须清空`section_path_json`、semantic parent/group和search context，使其成为parentless chunk且`search_text=evidence_text`。
- `stats_json`保存完整`table_page_safety`收据；其`receipt_hash`必须进入degraded projection identity和projection hash。普通v3在没有该收据时保持原identity/hash字节不变。
- 如果排除后没有安全正文，仍激活带已验证receipt的零chunk degraded Projection；所有机器消费省略该来源并返回warning，不把上传或任务标记为技术失败。

### 3.4 复用现有写入与激活

- 继续使用现有本地`kb_chunks`、retrieval PG、Qdrant的stage、verify和activation流程。
- activation前额外验证parse artifact中的`receipt_hash`与projection `stats_json`一致，并重新扫描所有chunk的页来源与excluded set不相交。
- 验证通过后沿用现有原子active pointer切换，设置：
  - `parse_status=success`
  - `index_status=success`
  - `is_searchable=true`
  - `availability_state=ready_with_warnings`
  - warning code=`table_pages_excluded`
- 不修改现有lease、receipt、transaction timeout或retry协议。

### 3.5 所有当前入口过滤后继续，不建设safe-packet平台

新增一个共享只读判断：给定`file_id/doc_id`，返回`not_canonical / full / degraded / indeterminate`及已验证排除页。

- 没有对应`kb_documents`的普通附件为`not_canonical`，保持现有行为；
- active projection及其verified stats/receipt一致时才可判为`full`或`degraded`；
- canonical文档已带`table_pages_excluded` warning，但active projection/stats缺失、JSON损坏、receipt hash不一致，或判断过程中查询异常时一律为`indeterminate`；
- `degraded`只允许读取active projection或按同一页权威算法过滤后的IR source units；`indeterminate`不得回读`inline_context`或原文件，而是省略该来源并返回warning。两者都不把整个Chat、Agent或Workflow任务标成技术失败。

规则只有两条：

1. 知识库检索、资料库问答和Default Agent KB search继续读取已过滤的active projection。
2. 同一个degraded canonical文件进入下列直接内容入口时，改为返回过滤后的安全文本和统一warning，不读取原PDF/`inline_context`；`indeterminate`或零安全文本只省略该来源并返回warning。人工下载和管理员只读预览不受影响，但显示警告。

本轮接入当前代码中已经确认可达的四个模型入口：

- `api/v1/chat.py::_read_file_content`：degraded时返回active safe chunks；indeterminate/零内容返回空内容并把warning写入该turn现有附件snapshot/metadata，Chat继续；
- `general_task_service.py`的`read_reference_file`：tool result保持`ok=true`，`content`为safe text或空字符串，并增加`warnings:[{code,excluded_page_numbers}]`；
- `general_task_service.py`的sample context构建：只拼接safe text；warning进入现有file-role context snapshot，零内容时省略该sample，不终止run；
- `general_workflow_v2_executors.py::_grounded_source_units_for_file`：加载已验签安全收据后，用3.3同一helper过滤Document IR source units；warning进入该node现有source metadata，零unit时返回正常的证据不足结果，不调用该来源的extraction模型。
- `general_workflow_v2_executors.py::exec_document_extract/_extract_one_document`：degraded只读取active verified safe chunks；`indeterminate`或零安全内容返回空内容与同一warning，不进入`inline_context`/原文件fallback，也不让Workflow节点失败；下游LLM输入不得出现excluded标记。

若开发时发现第五条实际可达的KB原文模型路径，立即停止并与用户讨论；不得自动把范围扩展到所有运行时。

### 3.6 最小UI

- 上传完成、知识库列表和文件详情显示`ready_with_warnings`及排除页号；backend响应字段固定为`excluded_page_numbers: number[]`，只从当前active、verified projection中已验签的stats/receipt投影，不从warning文本或历史projection推断。
- 文案固定为“文档已可用，AI将跳过表格校验失败页面；相关回答可能不完整”。
- 不新增复杂restriction枚举、工作模式或新设置页。

## 4. Later

- 从问题表格页中进一步抢救普通正文；
- 人工修表和表格级而非整页级恢复；
- 蒸馏、视觉问答、Sandbox等其他功能对degraded文档的安全内容消费；
- 通用citation、安全packet、跨owner审计和新Projection v4协议；
- 中间机清理、部署和canary runbook。

## 5. Not needed

- 历史数据迁移、回填或兼容；现有数据均为测试数据；
- 新数据库表/列或Alembic migration；
- 修改模型、provider、prompt、embedding或reranker；
- 修改alignment阈值；
- 重写lease、跨epoch recovery、activation timeout或审计事件系统；
- Agent/Chat产品模式改造；
- 自动repair、reset、部署、提交、push或发布。

## 6. 实施顺序

1. Parser：先补测试，再把唯一alignment失败从throw改为安全收据。
2. Parse artifact：持久化并重放验证收据。
3. Projection：增加degraded builder及excluded membership断言。
4. Activation/API：复用现有三路验证，投影warning和排除页。
5. Consumer：把三个已确认的原文旁路改为安全内容降级，并接入Workflow v2过滤。
6. UI：显示warning和页号。
7. 运行下方验收；满足即停止。

## 7. 验收

### 单元测试

- 正常无表、正常表格：现有行为和projection identity/hash不变。
- 单页alignment失败：返回`exclude_pages`收据，不抛整份失败。
- 多个失败页：页号唯一升序、hash稳定。
- coverage、identity、candidate、native scan任一异常：仍然hard fail。
- degraded builder对excluded/unknown-page unit为0 membership；无安全正文时只允许带已验证receipt的零chunk Projection通过并激活，普通空Projection仍失败。
- parse收据、projection收据或hash任一篡改时拒绝activation。
- 跨页表格任一页被排除时整表不生成chunk；block输出页与原始来源页不同且任一命中excluded时不生成chunk。
- 同一IR使用两份不同excluded-page收据时，projection identity、projection hash、artifact identity和retained chunk集合都不同；normal路径保持原值。
- 原文判断的stats缺失、非法JSON、receipt hash不一致和查询异常分别得到`indeterminate`；三个直接内容入口省略该来源、返回warning并继续任务，不能进入raw fallback。

### 隔离集成测试

使用唯一测试PG schema、Qdrant collection和临时artifact root执行三页fixture：

- ingest最终`ready_with_warnings`且active；
- PG/Qdrant/本地chunk只含`SAFE_ALPHA`、`SAFE_GAMMA`；
- `EXCLUDED_TABLE_BETA`计数为0；
- 搜索能命中两个安全标记；
- active pointer只在三路验证完成后切换。

### Consumer与UI测试

- 知识库问答和Default Agent KB search最终模型输入不含excluded标记；
- Chat fallback、`read_reference_file`和sample只得到safe text与warning；零安全内容时省略来源且任务继续；
- Workflow v2只生成retained source units；零unit时产生证据不足且不调用该来源的extraction模型；
- Workflow v2 `document_extract`对degraded只返回safe chunks，对indeterminate/零内容返回空结果与warning，禁止raw fallback且后续任务继续；
- 人工下载仍可用并显示警告；
- list/detail API的`excluded_page_numbers`只来自active verified projection；刷新文件详情后warning和排除页仍存在。
- 四个入口的warning均包含同一code和排除页，且不把既有任务status改成新的枚举。

## 8. 开发完成门

以下条件必须全部满足：

1. 三页fixture在第1节列出的检索、资料库问答、Default Agent KB search、三个直接内容入口和Workflow v2中满足全部断言；
2. 正常PDF回归测试通过且identity/hash未变化；
3. 所有非alignment错误仍fail closed；
4. 没有schema、模型、历史数据、部署或运行时协议扩张；
5. diff只包含本计划列明的parser、artifact、projection、三个直接内容入口、Workflow v2、API/UI和对应测试；
6. 当前用户已有dirty worktree文件零改动。

满足后报告证据并停止，等待用户决定是否提交或部署。

## 9. 防止再次失控的执行约束

- 本计划不自动启动任何子进程或独立评审。
- 开发前必须得到用户明确确认。
- 代码事实与本计划不符时，只报告差异并停止，不自行扩展计划。
- 实施期间最多做一次范围内代码复核；任何新增需求单独列为Later。
- 不再生成R35、R36等连续修订版本。
