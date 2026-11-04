# 平台通用缺陷修复（2026-11-04）

工作区：`yxdp2-wt-recgaps`，分支 `fix/recreation-platform-gaps`，基线 `1c46b88a0`。初始工作区干净。

原始复现：技能 `a4aac5e3-f0f8-44f6-948b-3fc1ffdf6451`，版本 `c18e1e41-14a2-4b6d-805a-2cf1879bf742`；158 页运行 `49b18b16-b25f-4b43-8fbb-fc1ebdf771cd`、院内病案运行 `492b9217-c399-4b76-903d-8905fd9cfdfa`、43 页运行 `0459e82c-3396-432f-8b00-9efe20f1fb9a`。原始证据只读路径：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/medication-review-recreation-2026-11-04/`。

目标与完成条件：同文件重建切片不撤销人工身份确认；失效资料在准备阶段显式阻断；Studio 试跑在既有权限内可查标准详情；PDF 文书边界及文书 ID 原文读取正确；无法给结论时显式显示需人工及原因。各项补正反例测试，以原始三次运行的持久化证据做离线回放。大病历导航效率只分析。

约束：不改技能内容、完成判定、限额显示；不读环境文件/密钥；远程只有 SELECT；不改远程数据、不重启、不提交、不合并、不部署。

现场因果链：切片激活 → 自动抽取草稿把确认状态置 needs_review → 卡片/目录/权限分别钉住切片 → prepare 未校验 → 运行读说明书失败。其他项分别位于标准详情目的筛选、PDF 边界/定位接线、作者结果安全降级。

## 交付结论

第 1–4 项的通用修复已落在本工作区；第 5 项只分析。没有修改技能/药品规则、运行完成判定或限额显示，没有提交、部署、重启或修改远程数据。当前不具备整体验收通过的证据：本机业务库只读模拟需代跑；真实模型试跑未执行；最终全量已跑完，剩余三个已复现的基线断言失败，详见下文。

## 1. 说明书确认、文件身份与切片身份

### 根因

- 基线 `document_identity_extractor.snapshot` 把文件摘要与 parse/projection 三字段放进同一个快照；`document_identity_service.view`、`mutate`、`document_source_version_service._confirmed` 用整个快照相等判断人工确认是否仍有效。
- 基线 `document_identity_service.refresh_after_activation` 在每次激活后无条件执行系统 extract；`mutate` 会把已有确认卡写成 needs_review。单纯删除读取处的比较无法恢复这些已写入的状态。
- `material_blocks/label_catalog.py:124` 的资格判断、`:212` 的目录、`:258` 的未确认身份统计、`:422` 的运行冻结核对，以及 `library_file_service.py:241` 的 UI 过滤，使用了不同的失效判断；同一资料可以“可选中”却在运行读原文时失效。
- `material_blocks/label_sections.py:210` 还把旧章节 chunk/字符范围当成当前切片的定位；这部分确实依赖切片，不能把它也改成只看文件。
- `general_authoring_service.py:160` 的 `_resolve_resources` 原先只检查正式文档类型、索引标记，没有检查说明书确认状态与当前可读章节。`authoring_form_compile_service.py:472` 的 prepare 因此能通过。

### 改法

1. 新增 `document_file_identity_service.py:9`：统一文件确认判断与 SQL 过滤，文件身份为 **source_file_id + file_sha256**。新快照显式记录文件 ID；旧快照只允许从同一 doc、当前文件 ID 和摘要的历史 parse/projection 三元组核验，历史缺失/摘要为空/文件变更一律不放行。沿用 #1287 的只读兼容原则，不回填旧卡、旧运行、旧 scope 或审计 JSON。
2. `document_file_identity_service.py:25`：已落库 needs_review 只有在“存在人工确认、此后全部事件都是 canonical activation 的系统抽取或偏好操作、自动草稿与事件记录吻合”时，才在读取时恢复有效确认。人工编辑、预核对、类型变更、来源不明均继续阻断。`:50` 另外核验冻结版本到当前版本之间的完整事件尾链，裸改 revision 不能放行。
3. `document_identity_service.py:213`：同文件激活不再抽取并覆盖已确认卡/人工修改中的卡。显式编辑/预核对/确认按文件核验；无文件的历史管理条目仅保留原有精确快照的元数据预核对，不由此获得说明书读取权。
4. 确认卡、资料库筛选、说明书目录、系列版本管理、Q&A 来源去重、站点产品偏好和运行冻结使用相同语义。产品卡正文/hash 变化、ACL 撤销、替代/排除仍阻断。站点偏好的实时切片快照只作审计，资格由已核验文件和确认卡内容 hash 决定；同文件重切片后新设置的偏好也不会因两份切片快照不同而失效。历史冻结时已经记为不可用的资料不追改为历史成功。
5. `document_identity_extractor.py:481`、`label_sections.py:210`：确认随文件保留，章节按当前切片重新 assemble/split/定位；校验 chunk hash、范围、顺序与当前检索权限后才铸回执。原文元数据加载复用既有身份抽取入口，未新增直接读取检索表的入口，交付原文仍须重新经过 retrieval gateway。定位缓存同时钉住当前切片和卡内容。没有当前切片、缺章、锚点异常显式返回原因，不用旧 chunk 冒充新来源。
6. `_resolve_resources` 在 prepare/生成的既有入口核验版本、确认和当前章节可读性。选中的资料不可用时按现有 `ResourceBindingError` 返回带资料名称和原因的 422；不会再报准备成功后才发现整份说明书不可读。缺少某一专业章节仍是显式资料缺口，不推断临床结论。

### 全平台清单与保留边界

完整逐文件判断见 [IDENTITY_AUDIT.md](IDENTITY_AUDIT.md)，每处原语句与行号见 [projection-reference-inventory.json](projection-reference-inventory.json)。扫描覆盖 backend/app、frontend/src、scripts，并补查身份确认、内容发布、证据令牌的间接调用；共 197 个文件、2958 处引用。这不是把所有字段删掉：

| 用途 | 判断与处理 |
|---|---|
| 人工身份确认、产品选择、说明书目录、资料绑定授权 | 同文件应继续有效。本次修确认链；`skill_reference_scope_service.py:68` 的 #1287 文件身份/旧摘要历史核验保留。 |
| 运行冻结的说明书确认、站点偏好 | 同文件且确认内容相同可继续；仅系统抽取/偏好事件允许 revision 差异。人为修改和权限变化仍阻断。 |
| 章节 fragment、read continuation、chunk/source_ref、证据令牌、结果引用展开 | 依赖具体内容和字符范围。说明书重新定位；其他入口保留精确切片与摘要验证，失配明确报错，不静默指向新片段。`evidence_version_anchor.py:105`、`general_run_knowledge_source_service.py:361` 保留历史精确来源核验。 |
| Fast Answer/检索结果缓存 | 缓存的是候选片段/已交付引文，必须随切片失效并重新检索；不是撤销人工确认。`kb_fast_answer_service.py:671` 保留。 |
| 内容发布 | 原文件及 reference scope 走文件/包摘要；`content_deployment_service.py:2032` 的 active_parse 是检索探针审计。`content_projection_hash` 是内容包摘要，不是说明书切片 hash，不改。 |
| 已发布 workflow 的 knowledge_scopes、蒸馏/派生结果、表格审阅、试跑条件快照 | 冻结的是经测试/核对的实际内容。重解析可改变 OCR/表格/覆盖与派生结果，保留明确的 drift/重新核对要求。例：`general_workflow_v2_service.py:3230` 的 `workflow_knowledge_version_drift`、`document_distillation_publish_service.py:93`。不把这类内容审核伪装成文件身份审核。 |
| 病历物理原文、分类/事实/医嘱快照、子运行证据、原文逐段整理 | 依赖具体内容版本与覆盖范围；保留精确 parse/范围核验及显式重算/失配。例：`document_section_organize.py:416`。 |
| 解析/切片构建缓存、激活 CAS、作业去重、UI 展示、运维审计 | 产物与构建策略确实变化；保留。`agent_authoring_revision_service.py:156` 的 projection_hash 是候选内容摘要的同名字段，也不改。 |

### 两机只读核对

查询只通过获授权的 mm.sh/vm.sh 执行 SELECT；SQL 使用修复代码实际生成的同一谓词，不是手工把所有 needs_review 算成可恢复。命令脚本 [audit_label_identity.py](audit_label_identity.py)，完整 SELECT [label-identity-audit.sql](label-identity-audit.sql)，结果 [middle-label-counts.json](middle-label-counts.json)、[validation-label-counts.json](validation-label-counts.json)。

| 机器 | 说明书总数 | 有已确认卡且当前失效 | 同文件历史可核验 | 新逻辑可恢复确认/当前目录条目 | 仍失效的已确认卡 | 从未确认、不自动恢复 |
|---|---:|---:|---:|---:|---:|---:|
| 中间机 | 916 | 698 | 698 | 698 | 0 | 218 |
| 验证机 | 732 | 408 | 408 | 408 | 0 | 324 |

两机这些已确认卡全都是旧快照不等于 active 切片、且只有系统激活抽取导致的 needs_review；没有文件身份无法证明的已确认卡。**这是全库材料侧资格统计，未按某个用户的 ACL 过滤；证明确认目录的恢复数量，不等于已经验证每份说明书的所有章节。** 未执行远程读模型或重新确认。

“说明书数据包不可用”不能直接等同于文件丢失：`tool_runtime/reference_data_tools.py:84` 会同时探测数据包和本院确认目录；有本院可读卡时可抵消数据包不可用，否则会输出两种来源都不可用的提示（`:59`）。本次已证实两机“本院确认目录归零”部分同根；没有读取生产环境配置或数据包路径，不能宣称独立数据包文件也因切片而坏掉。修复后按现有 ACL 可读的确认卡可恢复本院来源，不依赖强行安装/更改数据包。

### 改动文件与验证

生产：`document_file_identity_service.py`（新增）、`document_identity_extractor.py`、`document_identity_service.py`、`document_source_version_service.py`、`library_file_service.py`、`general_authoring_service.py`、`label_qa_source_service.py`、`material_blocks/label_catalog.py`、`material_blocks/label_sections.py`。

测试：`test_document_file_identity.py`、`test_label_catalog.py`、`test_document_identity_api.py`、`test_label_qa_source.py`、三个 identity/source-version/label-catalog PG 模块。覆盖真实换文件/换摘要、历史缺失、人工修改、裸 revision 漂移、系统自动恢复、同文件重切片重新定位、空切片、撤权、替代与并发读锁。历史卡 JSON 不改写、新回执指向新 projection 已有 PG 断言。

本机业务库只读连接返回 `fe_sendauth: no password supplied`；没有读取环境文件补密码。四张本机诊断卡的现场恢复数量留待下文代跑 SQL。不能把两机统计当作本机统计。

## 2. 未发布 Studio 试跑标准详情 404

根因：`skill_run_router_service.py:948` 原先只读 production view、定时/固定对话和特例 batch trial；普通 studio_eval 不在入口中。`general_task_service.py:2725` 的第二层查询也排除了 studio_eval，仅改第一层仍会 404。

改法：新增 `_studio_read_base`（`:839`），仅选择 internal、无 external_run_id 的 studio_eval，先限运行人本人/管理员，再执行现有对象、病历绑定 ACL。详情复用现有 general task 解析（显式 include_studio），正确保留结果、输入和冻结的未发布版本；progress/events 同步接入，events 仍保留技术权限。生产列表、运行控制/重试入口不放宽。

生产文件：`skill_run_router_service.py`、`general_task_service.py`。测试：新增 `test_studio_standard_run_reads.py`、扩展 `test_workflow_detail_runs_pg.py`，加跑原 skill-runs API/general snapshot 模块。真实隔离 PG 验证未发布版本详情/进度可读，其他用户在详情/进度/events 均 404，撤销病历访问仍拒绝，生产列表无试跑。

本机在线 URL 未声称已修好：服务仍跑主仓代码。本工作区没有切换或重启服务。

## 3. PDF 文书分类与文书 ID 原文定位

根因：原证据的 36–45 页是一份 `type_source=model` 的“评估量表”，不能误称模型把每张医嘱独立误分类。离线回放全部 158 页原始解析产物后发现：OCR 把“长期医嘱单/临时医嘱单”和“病区…/编号”合成一块；`patient_record_structure.py:74` 的 title_text 只剥离少数身份字段，冒号/长度校验拒绝整个标题。40/42 页没进入边界候选，后续类型模型看到的是合并文书。规则标题识别缺陷在上游。

另一条独立根因：`patient_record_slim_tools.py:489`、`patient_record_tools.py:216` 的 PDF 分支没有消费已声明的 record_document_id；之后按页读取的路径必然报 `PATIENT_RECORD_LOCATION_REQUIRED`。文书 ID 本身并未不一致。

改法：通用剥离带明确冒号的病区/病房/科室/病历号等身份后缀，保留叙述性文字和“病区护理记录单”等真实标题反例；结构 ruleset 升为 `/4`，使旧目录能被既有调度识别为需重建。按冻结目录的文书 ID 解析到当前版本物理页/单元范围；物理上不相邻的选定单元分开读取，不补读中间的非成员单元。复用现有范围读取、总交付预算、continuation 和回执核验；未知/跨版本 ID 404，缺单元不退化成整页读取。旧 Chat transport 同样复用这个定位能力，保留原有完整回执格式。

生产文件：`patient_record_structure.py`、`patient_record_slim_tools.py`、`patient_record_tools.py`。测试：`test_patient_record_structure.py`、`test_patient_record_slim_tools.py`，含真实量表不被改成医嘱、叙述不当标题、跨页续读、不越过前后文书、错版本/不存在单元、旧 transport 回执与续读。

原始产物回放 [original-evidence-replay.json](original-evidence-replay.json)：40–41 页规则识别为长期医嘱，42–45 页为临时医嘱，40/42 页首单元恢复为边界候选。原文书 ID `503d477ba29243978a82b8c255c8cb8d:15` 可在 3 次有界续读内交付 36–45 页，共 10215 字符、32 份回执逐一匹配原文，所有物理单元均属于选定文书。此回放未调用模型，**只证明标题/候选和定位修复，不冒充新的真实模型分段结果**。现有持久化目录未改写，需现有结构重建流程重新产出。

## 4. 人工降级后的结论空值

根因：`author_result_service.py:360` 把模型提交的“待人工判断”和“所有问题均需人工”主动转成 None；`:426` 的整理失败也无明确结论。`AuthorResult.tsx:162` 与 Word 导出 `:85` 已读取统一 display，并非前端丢失一个合法临床选项。

改法：保留现有作者样子/平台 schema 允许的“待人工判断”（PENDING），附原有具体原因；不强迫三选一临床结论。无结论字段的样子仍不凭空增加字段，运行没查成也不伪造判断。`skill_result_view_service.py:148` 对历史 manual_required + null 只做读取投影兼容，既不改历史 JSON，也不掩盖原因。

生产文件：`author_result_service.py`、`skill_result_view_service.py`。测试：`test_author_result_service.py` 与 `AuthorResult.dom.test.tsx`（前端生产组件无需修改）。正常有依据结论保留；全部需人工时即使整理模型试图给“合理”，仍显示待人工及原因。屏幕和 Word 导出均已验证。

158 页原报告的离线整理回放已得到 `manual_required / 待人工判断`，原因“查出的问题都需人工确认，结论待人工判断”；历史 null 投影也明确显示待人工。没有改完成判定、覆盖计算或运行终态。

## 5. 大病历按需读效率：只分析，不实施

现场计数见 [hospital-navigation-analysis.json](hospital-navigation-analysis.json)：674 条用药医嘱；58 次工具中 54 次 list_records、1 次 read_original、1 次 medication_list、1 次 overview、1 次 prepare。不能把 54 次翻分类导航算作 54 次原文读取。

更关键的执行事实：原文方案只预备“入院记录 max_packages=1”和一次主题检索，药物分母 `expected_entry_ids=[]`。首包 3224 字符，实际 `input_mode=fast`，不是 catalogue。后续 8 个待读对象、0 个完成交付；这里不修改其完成判定。

根因链与锚点：

1. **材料大小检测看已准备首包，不看真实病历/医嘱总量。** `material_blocks/templates.py:38,106` 的分类暂停方案默认只预备一包入院原文，其余按需读；这与冻结方案一致。`material_blocks/skill_input.py:503` 以首请求 token 估计从 fast 切 catalogue，674 条医嘱没有进入估计。`:107` 的 FAST_INSTRUCTION 却固定声称“默认材料为完整药表…”，和本次实际输入不符。
2. **原文模式没有禁止已有分类导航。** `material_blocks/skill_input.py:32,179` 仍选择通用 READ_TOOLS，包含 list_records；`patient_record_run_context.py:53` 的 facts_required 只决定是否必须准备分类，不清除历史 generation；`patient_record_slim_tools.py:54` 的 list_records 仍暴露已有分类。模型选了这个可用入口；原文模式不等于工具会强制读原文。
3. **导航单位太细且不能直接作证。** `patient_record_slim_tools.py:10` 的 medication compact_fields 仍逐 fact 输出多个列，`:17` 明确不能引用；`:64` 每次调用又先把该类别全部事实以 200 条分页读出，再对小页投影分页。`patient_record_output_budget.py:10,39` 的 8000 字符封装预算与 page_size 同时限制每页，调大 page_size 不能保证一次交付全类。导航翻了很多页仍没有得到药表原文证据。
4. **已有文书级原文入口未成为主要读取路径。** `patient_record_slim_tools.py:216` 已支持院内快照按文书 ID 连续交付，但仍按原始 unit 串行、受同一封装预算约束；没有医嘱表行集合的有界导出/分组读取。`material_blocks/assembly.py:442` 只按方案选定文书取原文，本次选的是入院记录。
5. **模型偏离与入口默认共同作用。** 模型连续选择分类导航而非技能要求的医嘱原文，是执行选择问题；通用默认提示、首包大小判定和分页单位又增加了这种走法的成本。证据不支持把问题归因于缺少剂量/频次/途径，也不支持仅增加模型预算或更换模型。

持久化数值调用中的参数/返回体已做脱敏，仅保留参数名和状态；因此不能从现有证据精确还原每次分类分页的行数或把 54 次全部认定为同一类别。逐次重扫是代码可确认的通用成本，尚未量化其占 598 秒的比例。

| 方案（均未实施） | 解决什么 | 代价与边界 |
|---|---|---|
| A. 按实际交付材料生成提示，区分导航清单与可引用原文；首包同时给目录/数量和医嘱文书 read_ref | 消除 fast 模式“已交完整药表”的错误暗示，让模型少走错路 | 改动小；仍依赖模型选择，不能保证全读。建议优先小范围验证。 |
| B. 提供文书/表级原文行交付，可按列选择、按行范围分块或导出文件，并保留每行原始位置 | 用通用表能力交付医嘱类原文，减少逐 fact 导航 | 中等成本：需要物理行到原文回执的精确映射、跨分块表头和范围校验。不能把 674 行无上限塞入一次模型消息，也不能以导出文件冒充模型已经读过。可“一次导出表、模型按需读行块”。 |
| C. 导航先按文书/日期/来源分区聚合，列表查询按 cursor 在数据库侧分页；仍保留既有原文读取 | 降低每次重读全类的 CPU/IO 和导航页数 | 中等成本：cursor 稳定性、并发快照、字段选择和老客户端兼容要验证。导航仍不是证据，需要配合 A 或 B。 |
| D. 原文任务限制重复导航，显式引导切换到文书原文 | 减少连续 54 次导航的机会 | 政策成本更高：可能误伤需要分类筛选的其他任务，必须基于通用声明和观测验证，不能按某技能/药品硬编码。当前不直接推荐实施。 |

Now：保留诊断与上述选项；本任务不实施。Later：先 A，小样本测导航/原文调用比例、实际交付字数、耗时及引用正确性，再决定 B/C。Not needed：加预算、更换默认模型、用药专用分支、重构覆盖/完成判定或新增服务。

## 测试与可复查命令

解释器使用主仓 venv，但 `PYTHONPATH` 指向本工作区 backend；测试通过项目隔离环境使用测试库/临时目录/mock，不读取业务环境文件。没有向主仓写生产代码。

| 检查 | 结果 |
|---|---|
| 10 个针对性后端模块（最终代码已补跑） | 168 项，167 通过、1 因缺少既有真实样本跳过；见 target-tests.log。 |
| 4 个真实隔离 PG 模块 | 57 项；56 通过，1 个既有测试方法的两个子例失败。失效确认恢复/文件变化/人工编辑/重定位/并发锁/未发布版本权限的新回归通过。见 target-pg-tests.log。 |
| 已有失败的基线核对 | 基线 label_catalog 复现两个原因码差异（baseline-absence-test.log）；基线 backend/app 完整快照复现 chat scope 多 file_ids 的旧断言差异（baseline-chat-scope.log）。未修改这些断言或业务逻辑把它们“刷绿”。 |
| 前端 AuthorResult DOM/Word | 10/10 通过；见 frontend-author-result.log。 |
| 其他直接调用方单测 | 57 项，56 通过、1 缺样本跳过；含身份抽取、通用参考数据工具、病历工具目录、文书结构旧反例；见 additional-unit-tests.log。 |
| 资料绑定/准备/作者入口 PG 补跑 | 118/118 通过；含 general_authoring、authoring_gaps、资料选择器、form compile、#1287 reference scope；见 additional-reference-tests.log。 |
| 全量发现后的闭环 | 106 项，除已确认基线原因码两个子例外均通过；直接 SQL 边界与三个 Node 合同回归均通过，见 final-closure-tests.log。9 项 decision preview 串行重跑全部通过，见 serial-preview-tests.log。 |
| 原始 158 页产物/原作者结果离线回放 | 通过，见 original-evidence-replay.json；不是模型真试跑。 |
| 两机 SELECT 模拟 | 中间机 698、验证机 408 可恢复确认；没有数据库写入。 |
| 最终全量后端 | **15050 项，0 errors，3 failures，106 skipped，1425.232 秒**。3 个失败来自两个基线测试方法（原因码两个子例、资料范围一个断言），均已在基线代码复现。源码冻结前后 29 份文件摘要一致；见 full-tests-frozen-final.log、final-validation-summary.json。 |
| git diff --check | 通过。 |

针对性后端（工作区根运行）：

```bash
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_document_file_identity backend.tests.unit.test_studio_standard_run_reads backend.tests.unit.test_label_catalog backend.tests.unit.test_document_identity_api backend.tests.unit.test_patient_record_structure backend.tests.unit.test_patient_record_slim_tools backend.tests.unit.test_author_result_service backend.tests.unit.test_skill_runs_api backend.tests.unit.test_general_run_snapshot backend.tests.unit.test_label_qa_source -v
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.integration.test_document_identity_pg backend.tests.integration.test_document_source_version_pg backend.tests.integration.test_label_catalog_pg backend.tests.unit.test_workflow_detail_runs_pg -v
```

前端实际执行目录为 frontend，命令为 `node --import tsx --test src/components/result-view/AuthorResult.dom.test.tsx`；本工作区 frontend/agent-runtime 的 node_modules 仅软链到主仓已有依赖，没有安装依赖或修改主仓文件。缺 ajv 的 Node 回归在补链后通过。

离线回放（已执行，可重复）：

```bash
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/recreation-platform-gaps-2026-11-04/replay_original_evidence.py --evidence-dir /Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/medication-review-recreation-2026-11-04
```

## 需代跑 / 未完成

**需代跑：本机业务库只读模拟。** 以下只执行 SELECT；`-W` 由操作者交互认证，不从环境文件读取或打印密码：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recgaps
psql -X -W -h 127.0.0.1 -p 5432 -U postgres -d pharmacy_review -At -f tasks/recreation-platform-gaps-2026-11-04/label-identity-audit.sql > tasks/recreation-platform-gaps-2026-11-04/local-label-counts.json
```

全量已跑完；如需在沙箱外复核，使用以下标准命令（这不是尚未执行的检查）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recgaps
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v > tasks/recreation-platform-gaps-2026-11-04/full-tests-rerun.log 2>&1
```

未执行新的 158 页真实模型试跑，没有新 run ID。现有服务运行主仓代码，直接打现有 API 只能验证旧代码；本次没有切换服务、启动替代生产进程或重启。后续业务验收需要在实际运行本分支代码的环境重新构建目录并试跑；当前报告不把离线模型替身当作真实试跑。

## 残余风险与范围

- 新逻辑恢复确认身份，不保证每份资料都有所需专业章节；章节缺失/切片异常继续显式报缺口。
- 历史 parse/projection 记录已被清理时，旧卡无法证明源文件身份，会继续 needs_review；不会猜测恢复。
- 目录规则改动需实际结构重建才能更新已有目录，当前仅证实原始产物上标题和候选恢复。原模型仍可能作出错误的分段选择，需真实模型验收。
- 最终全量没有错误，但保留三个基线断言失败和 106 项跳过；不宣称全绿。首次并行测试产生的初始化冲突已用最终单独全量排除；测试不替代业务库模拟和真实模型验收。
- 院内病案效率选项均未实施；完成状态与报告冲突、限额/截断可见性属于另一任务，未触及。

**判定：NOT READY（整体验收）；代码修复与证据可审阅，待补本机业务库模拟与真实环境验收，基线断言失败另列。**
