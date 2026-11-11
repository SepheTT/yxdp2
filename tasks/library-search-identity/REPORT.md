# 小修批次 A：资料库搜索与资料信息

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-libsearch`  
分支：`fix/library-search-identity`；基线：`b105c907b05d27f243198f94c01b2e5839e13365`。未提交，提交由 Claude 完成。

本批只交付已授权四条中的第 1、2 条：搜索结果与当前关键词一致；说明书厂家标签清理、常见规格换行清洗。第 3、4 条及运行结果页不在本工作区改动范围。无新界面元素，后端搜索条件与排序保持原样。

## 目标与根因

完成条件：旧搜索、旧翻页、旧筛选、旧轮询的响应均不能覆盖新条件；输入停止 300ms 后才请求，中文组字期间不请求；厂家不带标签，合法规格保留，污染内容继续拒绝。只读预览能列出可重抽草稿的产品字段差异，保护已确认/人工修改内容。

1. **搜索**：`FileTable.loadFiles` 随每次输入发请求，返回后无条件写入列表、总数和 loading；先发的短词响应晚到可覆盖长词结果，后台轮询也可覆盖新筛选。输入法组字没有拦截。
2. **厂家**：`_LABEL_PREFIX` 和 `_product_matches` 只认冒号，OCR 将“企业名称：”写成“企业名称；”时，匹配退回首行，标签跟厂家一起进入草稿。
3. **规格**：原规则已支持 `2ml:10mg`、`1ml：25mg`、单行括号公式、`0.5g`、`10mg×24片`。不能把这几种格式本身称为根因。实际代码会把每个换行、分号都当新规格，因此括号公式续行和空行使整段被拒，冒号后的换行还会把一个规格拆成两个。中间机目标文档的精确规格原文未在本机取得，不能断言其 140 份草稿全属这些原因。

## 改法与文件

| 文件 | 改动 |
|---|---|
| `frontend/src/hooks/use-library-search.ts` | 很短的共用输入工具：即时输入、300ms 防抖、组字事件；请求序号工具保护当前请求，条件变化及卸载时使旧请求失效。 |
| `frontend/src/components/library/FileTable.tsx` | 列表、翻页、筛选、刷新、2 秒轮询共用请求保护；成功、报错、loading 和投影触发都只采用当前请求。防抖/组字及前台加载时暂停轮询。 |
| `frontend/src/components/library/LabelLibraryBrowser.tsx` | 原来已有 300ms 防抖和取消标记，保留取消保护，复用输入工具补组字；输入变化即作废在途旧列表。 |
| `frontend/src/components/library/text-supplement/TextSupplementQueue.tsx` | 原来已有 200ms 延时但无响应保护。统一 300ms、补组字和请求序号；切换条件时清掉旧页游标所在的数据，避免把旧游标用于新查询。 |
| `backend/app/services/document_identity_extractor.py` | 七个已指定标签后的 `;；` 与冒号等价；厂家/持有人及通用名/商品名匹配共用分隔符。规格只合并明确续行、忽略空项，继续拒绝批准文号、地址、企业字段、标记和叙述。版本 `document_identity/v4` → `document_identity/v5`。原文引用偏移仍指向未清洗的原文。 |
| `frontend/src/components/library/FileTable.search.dom.test.tsx` | 8 个实际组件回归场景，手动控制响应顺序和输入/轮询时钟。 |
| `frontend/package.json` | 登记 `test:library-search`，保证后续全量命令包含新增回归；本次已启动全量的命令快照为原有 203 条，新增命令另行跑过。 |
| `backend/tests/unit/test_document_identity_extractor.py` | 新增标签、规格与负例 3 个方法；涵盖 9 个合法规格、9 个拒绝样例及引用原文。 |
| `backend/tests/integration/test_document_identity_pg.py` | 新增 3 个真实 PG 测试：字段差异且数据不变、人工/正式卡保护、拒绝非只读事务。 |
| `scripts/ops/preview_identity_product_cleanup.py` | 只读差异脚本；不走写入、重入库或刷新路径。 |
| `tasks/library-search-identity/specification-sampling.json` | 本机抽样统计与合成规格基线/新规则的逐项对照。 |
| `tasks/library-search-identity/local-product-preview.json` | 本机只读干跑结果。 |

**替用户作的技术决定**：选请求序号而非 AbortController，不改 API；说明书库保留已有取消标记；规格只修明确的排版续行，不把分号普遍作为标签分隔符。无需新服务、全局搜索改造或后端排序调整。

## 规格抽样与原因分类

本机业务库只读快照：73 份文档、15 份 `drug_label`；存量草稿/正式卡中 `invalid_specifications` 均为 0。对 15 份说明书的当前原文投影检查：12 个规格段原本就能接受，2 份无规格段，1 份原文不可用或无法可靠拼接。接受例：`500mg（25ml）/瓶，100mg（5ml）/瓶。`、`1875mg(15ml)/瓶`。

本机没有中间机同样的拒绝样本。按任务授权，用给定规格形式构造排版换行样例；以下“合成”计数不是中间机发生率。每类示例不超过两条、每条不超过 40 字。

| 原因 | 本机实样数 | 合成样例数 | 片段 | 放宽与否 |
|---|---:|---:|---|---|
| 括号公式续行被当作无单位的新规格 | 0 | 2 | `2ml:10mg\n（按C14H22ClN3O2计）`；`5ml:37.5mg（按 C14H22ClN3O2\n计）` | 是，只拼接明确括号/按化学式续行。 |
| 空行、尾分号产生空规格，整段拒绝 | 0 | 1 | `0.5g\n\n1g；` | 是，忽略空项。 |
| 冒号后换行造成一个规格被拆成两个（未拒绝但错误） | 0 | 1 | `2ml：\n10mg` | 是，连接冒号后的续行。 |
| 常见单行规格 | 12 | 5 | `2ml:10mg`；`10mg×24片` | 原本接受，保持接受。 |
| 混入地址/企业/批准文号 | 0 | 3 | `2ml:10mg\n地址：某地`；`2ml:10mg 国药准字H20250001` | 否。 |
| 叙述或“详见/如下” | 0 | 5 | `每次10mg，每日两次`；`详见外包装` | 否，另补堵原本会误收的剂量叙述。 |
| HTML 标记 | 0 | 1 | `<b>2ml:10mg</b>` | 否。 |
| 无规格段 | 2 | 0 | — | 不猜测。 |
| 原文不可用/拼接顺序不可靠 | 1 | 0 | — | 不猜测。 |

合成合法规格 9/9 与冻结期望一致；基线 4/9 不一致，其中 3 个被拒、1 个被错误拆分。负例 9/9 拒绝。这里只能报告确定性清洗样例的自动通过率 100%，没有进行临床判断，也没有估算中间机全库自动修复率。

## 已有数据与只读脚本

现有入口已核对：管理员 `GET /api/v1/library/identity/migration-preview` → `document_identity_migration_service.preview` → `generate_candidate`，已有只读事务；`scripts/document_identity_candidates.py` 会输出整个候选。单文档“重新识别”走 `document_identity_service.mutate(action='extract')`，会写草稿、事件和 revision。本次不调用该写入口，不使用 reingest/refresh。

新脚本只输出 `doc_id`、产品字段、旧值/新值和保护原因，无文档正文、患者身份或密钥：

    PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python -B scripts/ops/preview_identity_product_cleanup.py --output tasks/library-search-identity/local-product-preview.json

使用运维环境已注入的 DSN 时：

    backend/.venv/bin/python -B scripts/ops/preview_identity_product_cleanup.py --dsn-env PG_DSN --output /tmp/identity-product-preview.json

脚本没有写入/应用开关；连接后设 `REPEATABLE READ READ ONLY`，核心函数额外验证事务只读。任何正式卡、确认痕迹、人工编辑事件或 `manual_basis` 都保护，采用整张卡跳过的保守策略。失败只报异常类型。真实 PG 已证明事务会拒绝 UPDATE，且文档和事件行均未改变。

本机结果：扫描 15 份；13 份正式/已确认卡保护跳过，另外 2 份比较完成；**会变化的草稿 0 份，字段分布 `{}`，失败 0，业务库写入 0**。这个 0 不代表中间机不需要修复，也不代表 13 份受保护卡已被重抽比较。

`879a5c27-…`、`3fb79318-…` 标为绝不 reingest/refresh；本机均不存在，结果里的 `never_reingest_refresh` 单列 `present=false`。脚本即使遇到它们也只读；不构造或执行后续修复操作。两机运行及存量修改由 Claude 在该次部署前按用户要求另行确认。

## 验证

- 在 `b105c907b` 的生产实现修改前新增回归，确认旧响应覆盖、无防抖、组字发请求和旧轮询覆盖均失败。另以 `git show b105c907b` 的隔离组件副本复验，前 5 个搜索场景均失败；工作区基线文件未被回滚或替换。
- 识别新增测试先跑基线：3 个方法、9 处断言失败，包括分号标签、换行/空项及剂量叙述误收；随后改生产代码。
- 新搜索组件测试：8/8 通过；`FileTable.documentKnowledgeColumn.dom.test.tsx` 通过；`LabelLibraryBrowse.dom.test.tsx` 原有 8 场景通过。
- identity 单测：extractor/stage3/API 共 30 项通过。新增真实 PG 保护测试 3/3 在本次隔离测试库通过。
- `node node_modules/typescript/bin/tsc --noEmit --incremental false`：退出码 0。
- `git diff --check`：通过。
- `scripts/dev/test-affected.sh --report-dir /Users/ryan/.yxdp2/logs/tests/library-search-identity-20261111`：**PASS，退出码 0，耗时 1279.945 秒**。选测器因 `no static test coverage: scripts/ops/preview_identity_product_cleanup.py` 保守退回全量（新脚本及消费测试同时是变更起点）；未改门禁。后端选择 1284 模块，有效项 **16,193 passed / 154 skipped**，未登记失败 0，检查问题 0，隔离库清理错误 0。前端原有 203 条测试命令及附加检查共 205 条，全部退出码 0；新增 `npm run test:library-search` 另行 8/8 通过，最终 tsc 再跑退出码 0。
- 隔离清单 4 项均单独执行：`DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` 为已登记 error；`WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` 为已登记 failed；`FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results`、`TableItems.test_forged_quote_and_foreign_object_are_local` 为 passed。没有删测试或新登记失败。完整摘要：`/Users/ryan/.yxdp2/logs/tests/library-search-identity-20261111/summary.json`。
- 不开浏览器、不重启服务；截图及真实页面操作留给 Claude 合并后在本机验收。离线 DOM 测试不能替代该项。

## 资料库外同类搜索框清单（只查不改）

| 入口/文件 | 现场实现与本次处理 |
|---|---|
| 全局搜索 `components/search/useUnifiedSearch.ts`（`GlobalSearchCommand` 与搜索页） | 默认 250ms 防抖，响应有取消标记，未接组字；Later，未改。 |
| 对话侧栏 `components/search/useChatSessionSearch.ts` / `ChatSessionSidebarNav.tsx` | 250ms 防抖，active 标记作废旧响应，未接组字；Later，未改。 |
| 病历选择 `components/patient-records/useEncounterPage.ts`，消费方 `chat/PatientRecordPicker.tsx`、`skill-run/RecordPicker.tsx` | 词变化延时 200ms，请求 epoch 保护；未接组字；Later，未改。 |
| HIS 来源 `components/patient-records/HisSourceList.tsx` | 400ms 防抖、active 响应保护；未接组字；Later，未改。 |
| 样例名称 `components/skill-studio/authoring-v3/BridgeGeneratePanel.tsx` | 250ms 防抖、live 响应保护；未接组字；Later，未改。 |
| 定时任务 `app/(reviewer)/scheduled-tasks/page.tsx` | keyword 每次输入触发请求，未见防抖、组字或过时响应保护；Later，未改。 |
| 引用资料 `components/chat/ReferencedFilePicker.tsx` | 按搜索按钮/回车才查，取消标记保护；不是每键请求；未改。 |
| 绑定文件 `components/skill-editor/FileBindingPicker.tsx` | 按按钮/回车才查，列表加载未见请求序号保护；Later，未改。 |
| 增强文件选择 `components/skill-editor/EnhancedFilePicker.tsx` | 按按钮/回车才查，请求序号保护，含处理轮询；未改。 |
| 能力库 `components/capabilities/CapabilityLibraryPage.tsx` | 提交表单更新 URL 后查询，未见请求序号保护；不是每键请求；Later，未改。 |
| 用户页 `app/(admin)/users/page.tsx` | 回车后请求，未见列表响应保护；不是每键请求；Later，未改。 |
| 原文块 `DocumentSourceWorkspace.tsx`、反馈候选 `DocumentFeedbackWorkspace.tsx`、修复证据 `DocumentRepairWorkspace.tsx` | 按按钮/回车查后端；原文块有 requestId 保护；不是每键请求；未改。 |
| 病例检查 `CaseProcessingInspector.tsx` | 页/段搜索提交后更新 URL，再请求；响应有 cancelled 标记；未改。 |
| `DocumentSetPickerDialog.tsx`、病历中心关键词、`DocumentContentReview.tsx`、`DecisionRulesView.tsx`、authoring-v3 的规则及资料范围、工作流画布、对话技能菜单、仓库导入和外部连接列表 | 读回后本地筛选或页内定位，不因每键请求后端产生本问题；Not needed。 |

## 交付边界与回退

Now 已完成上述代码、离线回归、全量检查和本机只读预览。Later 是 Claude 本机浏览器验收、两机部署确认后的只读干跑及另行审定存量处理。Not needed：后端排序改造、资料库外搜索改造、新基础设施、任何模型调用。

本批无业务数据、服务或部署变更；回退仅撤销本批文件中的改动及 v5 版本号，不回退其他会话文件。未 git commit/stage/push/merge。未触碰 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-runcopy`。模型调用 0；工具未提供会话额度的精确计量。

FIX_READY

## 第二轮（closure-only，2026-11-11）

上一轮 verdict 原句：“FIX_READY”。本轮只关闭规格清洗和只读预览范围两个问题，前端搜索保持 Claude 已审通过的版本。本轮开始、结束均核对前端文件哈希；目前无变化。不提交、不调用模型、不写业务库、不重启服务、不接触两台测试机。

### 改动与纠正

上一轮新增“开头为本品/每日/一次/口服等即拒绝”的规则超出授权，并实际误伤复方制剂；本轮完整撤掉。对应两条上一轮负例“每次10mg，每日两次”“本品含10mg，用于治疗”恢复旧行为，按本轮明确要求不解决其误收；其余上一轮污染负例仍拒绝。第一轮报告关于该新增规则及 9/9 负例的描述属于历史结果，不能当成本轮保留的规则。

`document_identity_extractor.py` 的抽取版本升至 `document_identity/v6`，只在规格字段内做 OCR 公式还原：`\mathrm{…}` / `\text{…}` / `\rm{…}` 取内容，`\mug` / `\mu g` / `\mu \mathrm{g}` 归一为 `μg`，去 `$`、展开 `_{…}` / `^{…}`，收敛单位内部空格与包裹中的 `~`。实现参考了 `agent_composable_delivery_service._plain_markup` 与 `document_structure_repair_service._exact_alignment_key`；为避免引入其他运行时的私有函数依赖，在 extractor 内保留一个很小的专用实现，未改那两个服务。还原只作用于判断和存值，原文、引用范围和 evidence hash 不变；单测逐项核对引用仍指向未还原的原文。

`_SPEC` 增加“万单位/万U/万IU”和 U 的识别。保留原有 120 字上限及 `<`、`>`、“见”、批准文号、企业/地址等污染检查，没有放宽章节边界或截取首行来假装修复。

表格标记来源已 grep 核对：`document_retrieval_projection_service.py` 的普通行序列化写出“表题：”“表格行：”“表注：”（约 662–666 行，表题/表注的读回序列化也见约 2336/2342 行）。仅在整行是这三种空标记时忽略；带内容的行继续参与原有单位/污染判断。另一组带角色的“目标表格行”“本行标记关联表注”及结构冲突说明不作为空噪声普遍删除。

括号未闭合时，v5 会把任意下一行拼进去，最小重现可误收“1. 医院获得性肺炎”。本轮只允许明确化学式末尾续行、单位续行或“（按…）”续行；其余行保留为独立候选，任何一行不合法仍整段拒绝。`split_sections` 未改，**吞章节的根因修复列为 Later**，不猜边界、不丢弃后续叙述。

本轮改动文件：`backend/app/services/document_identity_extractor.py`、`scripts/ops/preview_identity_product_cleanup.py`、两份既有 identity 单测/PG 测试，以及本节报告和两个第二轮结果 JSON；无前端文件变更。

### 样例对照

下表输入展示均不超过 40 字；截断公式或复方尾部只为回归测试补齐必要字符，并非从两机取回的完整原文。旧结果来自第二轮开始时 v5 现场快照，新结果来自 v6。逐项数据见 `round2-sample-comparison.json`。

| 样例 | 输入片段（≤40 字） | 旧 v5 结果 | 新 v6 结果 |
|---|---|---|---|
| 879a5c27 | `2 \mathrm{ml}: 10 \mathrm{mg}` | 拒绝 | `2ml:10mg` |
| ff6f76eb | `20\mu \mathrm{g}(9000\mathrm{U})` | 拒绝 | `20μg(9000U)` |
| 509897d5 | `乌美溴铵（以乌美铵计）62.5\mug 与…` | 拒绝 | 保留复方说明，包含 `62.5μg`、`25μg` |
| bf6225ad | `50万单位` | 拒绝 | `50万单位`；同类 `50万U`、`50万IU` 均接受 |
| 871183db | `2ml:10mg(按 $C_{14}…计)\n表格行：` | 拒绝 | 接受规格及纯文字化学式；忽略空标记 |
| 3d7276b7 | `本品为复方制剂，每袋含：聚乙二醇 4000 64g，…` | 因新增开头规则拒绝 | 完整保留复方制剂规格 |
| be4241ff | `50mg\n米格列醇每次于正餐开始时服用，…` | 拒绝 | 整段拒绝 |
| af8a6e65 | `0.5g（按C_{10}…计\n1. 医院获得性肺炎` | 此最小片段会被错误续行而误收 | 整段拒绝；不截取前半段 |
| 同类单位排版 | `$2 \rm{~ m L}: 10 \text{mg}$` | 拒绝 | `2mL:10mg` |

此外覆盖 `^{…}`、3 类空标记各自的空行/带规格内容/带无单位内容、HTML、比较符号与吞入“用法用量”的负例。原文锚点保持断言同时覆盖规格值还原及空标记忽略。

### 干跑新增类别

保留原命令和只读事务要求。新增顶层 `formal_needs_review` 差异清单：有正式卡、状态恰为 `needs_review`，且无确认人、确认时间、任何 edit 事件、正式卡/草稿中的任何 `manual_basis` 时，允许只读重抽比较。已有草稿时按界面 `draft ?? card` 比较草稿；没有草稿才比较正式卡，结果标 `compared_card`。不执行写回。

所有差异继续汇总于 `documents` / `changed_documents`，每项新增 `comparison_kind`（`draft` 或 `formal_needs_review`）；`formal_needs_review` 仅是其中该类别的单列视图，不是额外变更数。`compared_documents` 和 `comparison_counts` 统计实际成功比较数，包含无变化的卡；因此不用再用扫描数减保护数估算比较数量。已确认、人工修改和其他状态正式卡仍整卡保护；两份绝不 reingest/refresh 的文档继续单列。

本机再次只读干跑，见 `local-product-preview-round2.json`：扫描 15，实际比较 2（`draft: 2`），`formal_needs_review` 比较 0，13 份正式/确认卡保护跳过，变化 0、失败 0、业务库写入 0。两份保护文档本机仍不存在。这个数字不外推中间机；Claude 后续再做只读复测。

### 第二轮测试摘要

- 先在上一轮 v5 现场加测试：4 个新增测试方法出现 15 处失败，复现公式单位、万单位、空标记、复方误伤及未闭合括号吞叙述。
- 改后 identity extractor/stage3/API：34 项通过。10 个 OCR 正例、6 个吞章节/污染负例及复方和空标记的冻结期望全部符合；这是片段回归符合率，未声称中间机全库自动修复率。
- 新增真实 PG 测试验证 `formal_needs_review` 两种比较来源、确认状态/确认人/时间、正式卡与草稿 manual_basis、edit 事件全部保护。五项 preview 相关 PG 测试已在本次自建隔离测试库通过，旧只读事务强制、文档/事件不变测试仍通过。
- `scripts/dev/test-affected.sh --report-dir /Users/ryan/.yxdp2/logs/tests/library-search-identity-round2-20261111`：**PASS，退出码 0，耗时 1180.787 秒**。按当前工作区整个未提交批次选测，因上一轮 `frontend/package.json` 仍是变更文件而按仓库规则退回全量；后端选择 1284 模块，有效项 **16,199 passed / 154 skipped**，未登记失败 0，检查问题 0，隔离库清理错误 0。前端 204 条测试命令及 tsc、agent-runtime 编译一致性共 206 条，全部退出码 0；新增搜索回归本次也已由登记脚本纳入。没有改选测规则；本轮没有修改前端。
- 既有隔离清单 4 项全部单独执行：DecisionRuntime 的已登记 error、WriteBoundaryAudit 的已登记 failed 各 1 项，其余 2 项 passed；均符合原登记条件，没有新增或变型失败。完整摘要：`/Users/ryan/.yxdp2/logs/tests/library-search-identity-round2-20261111/summary.json`。
- `git diff --check` 通过；前端文件最终哈希核对无本轮变更。未提交、未写业务库、未调用模型、未重启服务、未触碰两机；中间机完整文档复测由 Claude 继续只读执行。回退本轮时仅撤销 v6 的规格改动、预览类别及对应测试/记录，保留上一轮已审通过的前端搜索修复。

FIX_READY

## 第三轮（closure-only，2026-11-11）

上一轮 verdict 原句：“FIX_READY”。本轮只改 `document_identity_extractor.py` 的规格公式还原及对应单测、样例记录；前端、预览脚本和 PG 测试文件以开始时哈希核对，均无本轮改动。按授权不 rebase，HEAD 仍为 `b105c907b`，不处理已合主干的批次 B。

### 根因与改动

v6 把用于对齐的“去掉上下标标记”做法用于实际存值，使 `10^{8}` 变成 `108`；单遍替换又无法剥掉含内层花括号的外层包装。两者同属公式还原会丢信息的问题。本轮围绕“还原不能改变数值和层级”调整同一个函数，不按每个药品加例外。

- 版本升至 `document_identity/v7`。`_{数字}` / `_数字` 使用 Unicode 下标，`^{数字}` / `^数字` 使用 Unicode 上标；保留正负号等可表示字符，`^{-1}` 为 `⁻¹`。不可表示的内容保留层级：上标 `^(max)`、下标 `_(max)`，不拼入普通文字。输入本来就是普通数字的化学式不猜测补下标。
- 对包装、上下标和支持的符号循环还原到不再变化。保留未知命令供最终检查；不直接删除它们。支持 `\cdot`→`·`、`\times`→`×`、`\sim`→`～`、`\%`→`%`、`\geq/\ge`→`≥`、`\leq/\le`→`≤`、`\pm`→`±`；后几项已对照 `document_structure_repair_service._exact_alignment_key`。原有微克、单位空格还原保留。
- 单位识别同时接受保留的科学计数，如 `10⁸IU`、`10⁻¹g`；没有把上标数字转回普通数字。化学式续行允许新保留的上下标字符，仍保留第二轮吞章节整段拒绝逻辑。
- 还原后任何反斜杠或花括号残留，整段规格判无效，沿用 `invalid_specifications`；多条规格中一条无效仍整段拒绝。未知命令、未闭合包装、空上下标、裸花括号均有负例。原文引用范围及 hash 保持原值。

### 样例对照（输入展示 ≤40 字）

表中省略号仅用于展示。测试内输入和期望均写死；对截断的远端片段只补齐最小回归所需尾部，不声称已重放完整中间机文档。逐项结果及本机残留计数在 `round3-sample-comparison.json`。

| 样例 | 输入片段 | v6 | v7 |
|---|---|---|---|
| 0db2003d | `1.35 \times 10^{8}IU(3.0mg):1.0ml` | `1.35 \times 108IU(3.0mg):1.0ml` | `1.35 × 10⁸IU(3.0mg):1.0ml` |
| 879a5c27 | `2ml:10mg(按\mathrm{C_{14}…}计)` | 残留外层命令、裸下标及乘点命令 | `2ml:10mg(按C₁₄H₂₂ClN₃O₂ · HCl计)` |
| aeffc4f1 | `按\mathrm{C_{14}H_{26}N_4…}计(1)2ml…` | `按\mathrm{C14H26N_4O11P_2}计…` | `按C₁₄H₂₆N₄O₁₁P₂计(1)2ml:10mg` |
| 1c7127f5 | `0.75g(C_{25}H_{27}N_{9}O_{8}S_{2}0.5g)` | `0.75g(C25H27N9O8S20.5g)` | `0.75g(C₂₅H₂₇N₉O₈S₂0.5g)` |
| 负指数 | `10^{-1}g` | `10-1g` | `10⁻¹g` |
| 非数字上下标 | `10mg(C_{max}, x^{max})` | `10mg(Cmax, xmax)` | `10mg(C_(max), x^(max))` |
| 未支持的命令 | `10mg(\frac{1}{2})` | 半截公式被接受 | 整段拒绝 |
| 包装未闭合 | `10mg(\mathrm{C_{14})` | 半截公式被接受 | 整段拒绝 |

### 残留统计与验证

- v6 基线新增两项测试先失败：19 处断言复现数值改变、嵌套残留、下标粘连及无效公式误收；随后修实现。最终新增样例为 14 个正例、7 个残留/畸形公式负例，全部符合冻结期望，正例同时校验引用仍是原始公式文本。
- identity extractor/stage3/API 共 **36 项通过**。第二轮全部样例和负例保留；其中 3 个含显式上下标的旧期望按本轮要求改为 Unicode 层级表示。复方制剂、万单位、空表格标记、吞章节的既有回归仍通过。
- 本机业务库只读抽样：15 份说明书、12 个能定位的规格段，**还原后残留命令/花括号 0 段**；12 段仍接受，2 份无规格段、1 份原文不可用/顺序不可靠。另有冻结负例 **7/7 段因残留标记拒绝**。这是本机与测试片段计数，不是对中间机 1,149 份的统计；远端新拒绝量由 Claude 再只读复测。
- `scripts/dev/test-affected.sh --report-dir /Users/ryan/.yxdp2/logs/tests/library-search-identity-round3-20261111`：**PASS，退出码 0，耗时 873.913 秒**。因整批未提交文件仍含上一轮 `frontend/package.json`，按现有规则全量，未改选测规则。后端选择 1284 模块，有效项 **16,201 passed / 154 skipped**，未登记失败 0，检查问题 0，隔离库清理错误 0；前端 204 条测试命令与 tsc、agent-runtime 编译一致性共 **206 条命令全部退出码 0**。
- 既有隔离清单 4 项均单独执行：DecisionRuntime 的已登记 error、WriteBoundaryAudit 的已登记 failed 各 1 项，另外 2 项 passed，均符合原登记条件，没有新增或变型失败。完整摘要：`/Users/ryan/.yxdp2/logs/tests/library-search-identity-round3-20261111/summary.json`。
- `git diff --check` 已通过。前端、预览脚本、PG 测试文件的哈希无本轮变化；不提交、不写业务库、不调用模型、不重启服务、不碰两机。回退本轮只撤销 v7 的公式表示、残留检查及相应单测/记录，不恢复已撤掉的开头词拒绝规则。

FIX_READY

## 第四轮（closure-only，2026-11-11）

上一轮 verdict 原句：“FIX_READY”。v7 已清除公式命令，但图片路径和拆散数字的上下标回退表示仍可能被当成规格存值。本轮仅在还原后的规格污染检查增加两项整段拒绝条件：`lateximages/` 或 `images/` 后跟至少 8 位十六进制哈希（兼容截断、无扩展名、紧贴化学式），以及括号内只有数字和空格的 `_(…)` / `^(…)`。不删除残渣后截取规格，不猜测合并数字；合法的 Unicode 上下标、`_(max)`、`^(1.5)` 保持原行为。沿用 `invalid_specifications`，版本保留 `document_identity/v7`，原文及引用偏移不变。

路径写法已 grep 核实：`backend/tests/fixtures/source_qa_scope_real.json:503` 为紧贴化学式的 `lateximages/<64位哈希>.jpg`，`backend/tests/fixtures/text_supplement/round5-real/M24-ir.json:988` 为 `images/<64位哈希>.jpg`；`patient_record_pages.py:167/424` 也已有 `images/` 残渣清理。仅作来源核对，没有修改这些文件。

| 样例 | 输入展示（≤40 字，完整原文已冻结在单测） | 本轮前 v7 | 本轮后 v7 |
|---|---|---|---|
| 76f9ad1d | `2 0 0 \mathrm{mg}…lateximages/82db…` | 误收拆散数字及图片路径 | 整段拒绝，规格为空并报 `invalid_specifications` |

- 在本轮前 v7 上先运行新增测试：2 个测试方法、9 个样例全部复现误收；包含用户提供的完整原文、独立图片路径、独立上下标残渣，以及多条规格中一条污染时全部拒绝。
- 改后 identity extractor/stage3/API **38 项通过**，前三轮的样例、负例及原文锚点测试全部保留并通过。
- 首次 4-worker 全量遇到 PostgreSQL `too many clients already`，只读连接元数据核实上限为 100，另有一组隔离全量并行。已通过原测试会话中断并验证其自建测试库全部清理；不调整服务或数据库配置。中断记录保留在 `/Users/ryan/.yxdp2/logs/tests/library-search-identity-round4-20261111/summary.json`，不作通过依据。
- `scripts/dev/test-affected.sh --workers 2 --report-dir /Users/ryan/.yxdp2/logs/tests/library-search-identity-round4-retry-20261111` 重跑同一完整门禁：**PASS，退出码 0，耗时 1539.125 秒**。整批未提交文件包含第一轮的 `frontend/package.json`，因此依现有规则全量，未改选测规则。后端 1284 模块，有效项 **16,203 passed / 154 skipped**，未登记失败 0、检查问题 0、隔离库清理错误 0。前端 204 条测试命令及 tsc、agent-runtime 编译一致性共 **206 条命令全部退出码 0**；tsc 0 错误。首次报连接数错误的技能创建 PG 测试在完整重跑中通过。最终摘要为该重跑目录的 `summary.json`。
- 既有隔离清单 4 项均单独执行：DecisionRuntime 的已登记 error、WriteBoundaryAudit 的已登记 failed 各 1 项，另外 2 项 passed，均符合原登记条件，无新增或变型失败；未修改隔离清单或测试范围。
- 本轮只改 extractor、其单测和本节报告。前端、预览脚本、PG 测试文件均已核对哈希无变化；未提交、未读写业务库、未重启服务、未调用模型、未触碰两机。回退本轮仅撤销新增拒绝条件及相应单测/本节，不回退前三轮改动。中间机只读复测由 Claude 继续执行。

FIX_READY
