# 文档蒸馏 Source-Coverage + Table IR 计划评审

- 评审日期：2026-07-15
- 被评审计划：`tasks/document-distillation-source-coverage-table-ir-plan-2026-07-15.md`
- 基线：`origin/main@34197451`
- 执行前提：用户已授权本次真实 PDF 发往外网 mineru.net；用户拟由 Codex 目标模式**一口气**执行，本人只评审、不写生产代码。
- 评审方法：5 路只读子代理对计划依赖的"现有系统当前行为"逐条核对真实代码/DB，**不采信计划自述**（血泪教训：load-bearing 判断必须查 live 代码/DB，见 Task A round-1 踩坑）。

## 结论：需修后合（交 Codex 前必须先改计划）

战略方向正确、针对的问题真实且代码可证，**不是 no-go**。但当前文本存在 4 个 P0：其中 P0-1 使计划头号交付（T11 表 1-7 结构化）在计划未提及的 ocr-adapter 边界被物理阻断，P0-2 让 T9 打向不存在的靶子，P0-3 严重低估范围并掩盖 4 个会静默失效的隐藏消费者，P0-4 是检索侧的静默泄漏地雷。以当前状态一口气执行 = 高概率昂贵失败。**必须先按下列 P0/P1 修订计划，再交 Codex。**

---

## P0 findings

### P0-1【致命·决定成败】Table IR 的原材料在 ocr-adapter 边界就被拍平，计划全程零 ocr-adapter 工作项

- 计划 T3 假设后端能收到 MinerU 的 content_list / HTML table / bbox 来做归一化。
- 真实链路：MinerU 云端确实做了表格识别（`enable_table/enable_formula=true` 真发给 MinerU，`ocr-adapter/app/backends/mineru_api.py:114-116`），返回 zip 里确有 `content_list.json` + `table_html`（`ocr-adapter/app/backends/mineru_common.py:85-86,128-129`）。**但 ocr-adapter 的 `_normalize_zip_output`（`mineru_api.py:299-335`）+ `_html_to_text`（`mineru_common.py:181-215`）在返回后端之前就把表格拍平成纯文本，彻底丢弃 rowspan/colspan/cell 边界/caption 关联/bbox。** 对外响应 schema（`ocr-adapter/app/models/schemas.py:34-41`）只有 `md_results/layout_details/data_info/usage/request_id`，**根本没有 table/bbox/cell 字段的位置**。
- 后果：即便用户已授权、真跑 MinerU，后端拿到的仍是纯文本 → T3 无结构可归一化 → `table_structure_proven` 依旧 false → **T11 真实验收（§8 最小完成定义）不可能达成**。用户的 MinerU 授权是必要但**不充分**条件；今天照 T11 跑一遍，只会复现"调用成功但表结构仍缺失"的现有症状。
- 计划必须补：**新增一条 ocr-adapter 微服务改造工作线**——扩展响应保留 content_list/table_html/bbox，或新增 table-first 模式/端点；这是跨服务、跨部署改动，需重新出 release 包。当前计划对 ocr-adapter 零提及，是最大盲区。

### P0-2【方向错靶】T9"靠标题匹配"论断不成立，会把 Codex 引向不存在的改造目标

- 计划 §0.1/§1.2/Hard Stop 断言"发布靠标题匹配、缺硬绑定"。
- 真实：`document_distillation_publish_service.py` / `document_distillation_skill_projection_service.py` **全程用确定性哈希 ID**（`version_id → distilled_kb_doc_id`，`document_distillation_lifecycle_service.py:20-21`）+ DB 唯一约束（`run_id`/`collection_id` 唯一，`database_pg.py:1179-1180`）+ content-hash drift 双向校验（发布时与读时都验）。**没有任何标题匹配逻辑可改。** 若 T9 照"改标题匹配"做，直接打空。
- 真正的缺口（T9 应改写为这四项）：
  - (a) `kb_documents` 无回指列（version_id/collection_id/run_id），`source_file_id` 硬编码 NULL（`document_distillation_skill_projection_service.py:126-152`）→ 反查只能"已知 version_id 反算哈希"，不可查询/审计。
  - (b) `coverage_hash` 从未落 DB；`parse_run` 与 `distillation_run` 共用同一 `run_id`，无分层身份。
  - (c) 标题风险真实存在但在 **intake UI**（`frontend/src/components/document-distillation/DocumentDistillationIntakeDialog.tsx:97-98` 只显示 title，`distilled_documents.title` 无唯一约束，`database_pg.py:1150`）。
  - (d) **无跨版本覆盖回归门禁**：覆盖更差的新版本只要自身 ledger 自报 OK 即可顶掉更完整的旧版本成为 current；`compare_versions`（`document_distillation_lifecycle_service.py:302-310`）存在但只读、从未接入门禁。**这才是"3 条心血管顶掉孕期条目"事故的直接成因**（叠加 fast parse + structure_map 欠切分导致本 run 根本没抽出孕期内容）。
- 计划必须补：把 T9 目标从"改标题匹配"改写为 (a)-(d)，并把"跨版本覆盖回归门禁"列为发布硬门。

### P0-3【范围严重低估 + 隐藏耦合】T6"改 pipeline.py"实为改 scope.py 整模块 + 4 个直读 run 产物的隐藏消费者；T12"保持兼容"是空头支票

- 真实靶心是 `document_distillation_scope.py` 整套（`build_structure_artifacts` / `build_scope_contract` / `build_structure_units` / `build_coverage_ledger` / `verify_evidence_span` / `build_evidence_fragments`），不是 pipeline.py 一个文件。
- 5 处会因 IR 落盘格式改动而静默失效、且计划未列为任务：
  - `document_distillation_repair_service.py:157-182`——人工补证据合法性校验，绑死 `structural_block_ids`。
  - `document_distillation_followup_service.py:150-244`——关联重蒸馏节点交集匹配，绑死 `structure_node_id`/`structural_block_ids`。
  - **`document_grounded_chat_service.py:322-386,547-569,572+`——文档问答"原文兜底 + 证据回溯"，直接 json.loads run 目录三文件，不在 pipeline import 图里，最隐蔽、无测试覆盖，改格式会悄悄退化成"永远返回空原文匹配"。**
  - `document_semantic_retrieval_spike.py:68-70`——同样直读三文件。
  - legacy `multi_unit_v1` 分支与 scope 分支共享 `redacted_status`/`human_decision_progress` 等函数（pipeline.py 内），改 unit 结构易误伤"只读旧 run"路径。
- 补充事实（纠计划一处低估）：**文本块的证据锁定契约今天已存在**——block_id + NFKC 精确子串校验 + 句级 `evidence_span_id`（`document_distillation_pipeline.py:1215-1316`、`document_distillation_scope.py:413-476`）。真正缺口窄化到"表格没有等价物"。T6 若当成从零建证据契约，会重复造轮子。
- 计划必须补：把上述 5 处列为显式任务；明确新 DB IR 表与现有 JSON artifact（structure_map.json/coverage_ledger.json）是**替代还是并存**、`block_id`/`structure_node_id` 是否保持与现有哈希（`_structural_block_id[:24]`/`_node_id[:24]`）**兼容**（否则消费者对不上号）。

### P0-4【检索侧静默地雷】新投影若不精确复用现有 supersede + `source_channel='distillation'`，版本时效与证据回填会静默失效

- 好消息：superseded 现在已被过滤（`activate_version` 翻 `is_searchable` + 多层核验，`document_distillation_lifecycle_service.py:200-220`；`resolve_readable_doc_ids` 硬过滤 `is_searchable=TRUE`，`library_access_service.py:109`；蒸馏严格语义路径 PG 二次核验，`vector_qdrant.py:634-637,744-751`）。计划 Hard Stop "superseded 可检索" **现状已满足**。
- 地雷：`search_kb_hybrid` **只把 `source_channel='distillation'` 分流到严格路径**（`pg_qdrant_stack.py:212-223`）。计划里 default_agent allowlist 写的 `'document_distillation'`/`'manual_distillation'` 这两个 channel 值，**当前后端没有任何写入路径真正产出过**（仅存在于白名单）。若新投影写了 ≠ `'distillation'` 的 channel、或不走 `activate_version` 的 supersede-then-flip，文档会掉进**不做 is_searchable 过滤、直接暴露 Qdrant payload 文本**的通用弱路径（`vector_qdrant.py:496-598`，注释自证不过滤 `:538-541`），superseded 泄漏 + 直接暴露原始输出，且**没有第二道防线**（default_agent_kb_scope 不查版本、LinearRAG 也不查）。
- 计划必须补：T9/T10 明确"新投影必须复用 `activate_version` 的 supersede 流程 + `source_channel` 严格等于 `'distillation'`（或同步扩 `search_kb_hybrid` 严格路径的渠道判断）"，并加回归测试钉死。

---

## P1 findings（欠明确，一口气执行必猜错）

- **T1 约定不统一，必须在计划里钉死**（否则 Codex 发明第 4 套变体或误接更"正规"的存储体系）：
  - 建表机制：`Table()`（`database_pg.py`）+ `init_pg_tables()` 的 `_migrations` 幂等 DDL，**禁 Alembic**（`docs/DEPLOYMENT.md:270-272` 明文禁止 Alembic 参与生产升级）。照 `distilled_documents` 三表模式（`database_pg.py:1139-1200`）。
  - ID：仓库有 3 套（`_id(...)[:32]`、`_node_id[:24]`、`build_item_ids` 全串 `sha256:` 前缀）。指定：新表主键用 `document_distillation_lifecycle_service.py:11` 的 `_id` 家族；与旧产物对齐的 block/node id 保持 `[:24]` 兼容。
  - hash 列格式：裸 hex（`file_sha256`）vs `sha256:` 前缀（`scope_hash`）并存。指定统一用 `canonical_hash`（`sha256:` 前缀，`document_distillation_pipeline.py:59-69`），并抽成共享 util 而非再复制第 4 份。
  - workbench root：复用 `document_distillation_pipeline.py:32` 的 `WORKBENCH_ROOT`（**故意在 git 工作树内、gitignored、local_only、绕过 `STORAGE_ROOT` 安全检查**）。**严禁**误接 `settings.storage_root`/`external_artifact_root`（语义相反，会破坏"许可未清源文档不出仓库"属性）。
  - 业务读写走 `app.core.database` 的 `execute/fetch_one/fetch_all`（`%s` 占位），非 ORM 风格 —— 蒸馏垂直 8 个 service 全这么写。
  - `run_id` 现为随机（`secrets.token_hex`，`document_distillation.py:316-318`）；若要求 `document_parse_runs.run_id` deterministic，需明确这是有意新规则及新老 run 概念如何对应。
- **授权语义需重新设计**：`ocr_transmission_authorized` 是粗粒度"是否调 OCR adapter"开关（`document_distillation_pipeline.py:271-273`），只能建 run 时设一次、无 PATCH、背后走哪个 backend 由 ops 的 `OCR_BACKEND` 决定（调用方无选择权）。计划"MinerU 专属授权 / table-first 授权"语义无法直接复用现状。
- **T11 必须用 `force_vlm_ocr` 而非 `vlm_ocr`**：目标共识 PDF 10 页文本层良好，`vlm_ocr` 的选择性 OCR（`vlm_ocr_parser.py:82-83`，阈值 50 字符）会判定"文本充足"而一页都不送 OCR，等于白授权。且无法在已有 run 上翻转授权，必须新建 run。

---

## 计划中正确、无需改的部分（保持平衡）

- 战略方向正确：source coverage first、table first-class、IR 作为解析/蒸馏唯一中间层、强模型不绕 IR、覆盖门禁、版本强绑定 —— 均正确；针对的问题（表 1-7 丢失、页 1-2 误判 metadata、`needs_structure_review` 从未触发、3 条心血管顶掉孕期）**都是真实且代码可证**的。
- superseded 不可检索的 Hard Stop 现状已满足（见 P0-4 上半）。
- §1.1/§1.2 现场事实（run/doc/table 计数）与代码行为吻合，非臆测。

---

## 交 Codex 前必须补的计划修订清单（最小集）

1. 新增 **ocr-adapter 工作线**（P0-1）：响应保留 content_list/table_html/bbox 或新增 table-first 模式；标注需重出 release 包。
2. 改写 **T9 目标**（P0-2）：删"改标题匹配"，改为 kb_documents 回指列 + coverage_hash 落库 + parse_run 分层身份 + intake UI 消歧 + **跨版本覆盖回归门禁**。
3. 扩 **T6/T12 范围**（P0-3）：显式列出 scope.py 整模块 + repair/followup/grounded_chat/spike/legacy 5 处耦合；明确 IR 表与 JSON artifact 的替代/并存关系及 id 兼容规则；T6 改为"复用现有文本证据契约，仅补表格等价物"。
4. 加 **T9/T10 投影约束 + 回归测试**（P0-4）：强制复用 activate_version supersede + `source_channel='distillation'`。
5. 在 **T1** 钉死 ID/hash/workbench/DDL/查询层五项约定（P1）。
6. 修 **T11 授权口径**：`force_vlm_ocr` + 新建 run；并说明"授权+跑通 MinerU"在 P0-1 未修前仍拿不到表结构。

## 对"Codex 一口气执行"的风险提示

以当前计划一口气跑，高概率结果：(1) T11 因 ocr-adapter 拍平失败，头号交付拿不到；(2) T9 打空靶；(3) 4 个隐藏消费者静默退化、无测试报警；(4) 6 张新表 ID/hash 与既有 workbench 产物对不上。建议：先完成上述修订清单再交 Codex；若坚持一口气，至少把本评审的"必须遵守/必须避免"清单作为 Codex goal 的硬约束附入。更稳的路径是拆两段独立可验收 goal（先 ocr-adapter+IR+coverage 地基，可用合成 fixture 验、不依赖真实 MinerU；再发布/投影/检索绑定 + T11 真实验收）——但这是调度决定，由用户拍板。

---

## Round-2 评审（对 Codex 修订版）

日期：2026-07-15（同日）。对象：Codex 依 round-1 修订后的同一计划文件。方法：逐条比对 round-1 P0/P1 是否真改，再对**修订后新内容**做对抗性 review + 可行性/合理性/UI-UX 完备度分析，另做 3 处 live 核实（ocr-adapter backends 目录、bbox 是否被读取、前端蒸馏 UI 全量测绘）。

### R2-A. round-1 的 P0/P1 是否真改：全部真改（非敷衍）

- P0-1 ocr-adapter 拍平：新增 §1.3 缺口证据 + §0.3.3 地基决策 + §2.2A structured response contract + **T2A 独立工作线**（改 schemas.py/mineru_api.py/mineru_selfhost.py/mineru_common.py + fixtures + "未发布新 adapter 前 Table IR 验收不得完成"）+ 开发顺序升到第 2 + Hard Stop + §8.2 DoD。**已核实 mineru_selfhost.py 真实存在**，T2A 靶点全部真实。
- P0-2 T9 打空靶：§0.3.8 明确"当前不是 title matching"；T9 改题为"发布编排、版本绑定与覆盖回归门"，补 DB 回指列（T1.10）+ coverage_hash 落库 + parse/distillation 身份分层 + **跨版本覆盖回归门**；Hard Stop 同步改写。
- P0-3 T6 范围 + 隐藏消费者：T6 点名 scope.py 整模块 6 函数 + "复用现有文本证据契约、只补表格等价物" + artifact mirror 兼容 adapter；**T12.5 显式列出 repair/followup/grounded_chat/spike/legacy 五消费者** + 测试 4.2 + Hard Stop。
- P0-4 检索地雷：T9 硬要求复用 activate_version supersede + source_channel 严格 'distillation'；T10.3/T10.6 + 测试 4.1 + Hard Stop 钉死。
- P1 约定：T1.1-1.5 全部锁定（Table()+_migrations 禁 Alembic、_id 家族 + [:24] 兼容、canonical_hash sha256: 前缀、WORKBENCH_ROOT 不误接 storage_root、%s 占位不用 ORM）；T11 改 force_vlm_ocr + 新建 run。

结论：**round-1 四个 P0 + P1 全部实质闭环，方向与靶点现在都对**。以下是修订后仍存在、round-1 未触及的新问题。

### R2-N1【可行性·致命】T11 是"运维/集成 + 未验证外部依赖"任务，不是 Codex 一口气能自主收口的

- (a) **bbox 可得性未验证**：已核实 ocr-adapter 现在读 content_list 只取 `table_body/table_html`（`mineru_common.py:86,129`），**全程不读 bbox**；仓库无任何真实 MinerU 云端 content_list 样例（仅 `ocr-adapter/tests/test_mineru_selfhost.py`、`test_adapter_contract.py` 两桩）。计划 §2.4 要求"每个 cell 必须有 page/bbox，否则 needs_human_review"，而 §2.5/T5/T9 又规定"表格 needs_human_review → 阻断发布"。**若云端 MinerU 对这份 PDF 不返回 bbox，链式后果是"每个 cell needs_human_review → 永远发布不了"**，把"优雅降级"变成"死锁"。
- (b) **T11 非代码任务**：T2A 自己写"验收需确认本地 stack 实际运行的是新 adapter"——这要求重建/重发 ocr-adapter 容器并核对在跑的是新版；T11 还要拉起全栈 + 真实授权外部 MinerU 调用 + 驱动全管线 + 发布 + 检索。一次 goal-mode 代码 agent 通常无法重建 Docker 微服务并验证运行实例。**DoD 的基石 T11 无法由 Codex 自主闭环，需人工执行真实验收**。
- 建议：T2A 内**前置一次真实 MinerU 云端 response 探针**（用已授权的真实 PDF 发一次，抓原始 content_list，确认 bbox/table_html 是否真到）。这一步 ~30 分钟，决定整个 Table IR 在这份文档上"云端路径是否可行"，避免把全部 IR 建在假设上。

### R2-N2【合理性】跨版本覆盖回归门（T9.6）没有合法基线——恰恰在事故场景下不触发

- T9.6 要"新 current 的 source unit 覆盖率不得明显低于旧 current"。但旧 current 版本由**旧管线**产出，**根本没有 DB coverage units**（T12.2 自己标 `legacy_coverage_unproven`）。旧侧没有可比的 coverage 指标。
- 后果二选一：(a) 前驱是 legacy 时 gate 无法计算 → **在"3 条心血管顶掉孕期"这个它本要防的场景里恰好是 no-op**；(b) 强行要求 → 每个首个 IR 版本发布都被挡。
- 这道门本是为防头号事故设的，但按现写法**防不住那个事故**（那次旧版本正是 legacy 式）。计划必须定义：前驱为 legacy 时回归门比什么（建议用两代都有的**已批准知识条目数 + 实体/特殊人群覆盖**做公共分母），且"首个 IR 版本无回归基线"是显式规则。
- 附带两个合理性小洞：**"高价值表格"全程未定义**（§2.5 发布门 + T9.6 都用它）——Codex 会猜（全部表格=高价值 → fast 路径永远发不了含表文档；或人工打标 → 又要 T8 没规格的 UI）；**fast 路径误报表格陷阱**——pymupdf `find_tables()` 有假阳性，新门禁下一个假表格 → placeholder → parse_failed/needs_human_review → **原本能发布的 fast 文档被卡死**，需要一条人工"这不是表/排除"的通路（T8 覆盖审核部分提供，但计划没把两者接起来）。

### R2-N3【UI/UX 完备度·严重不足】T8 相对真实复杂度严重欠规格，且数据契约尚不存在

已全量测绘现有蒸馏前端（8 组件 + 2 页 + 状态机 + api.ts 该域 ~900 行，合计 ~2750 行，最大 `DocumentRepairWorkspace.tsx` 458 行三栏双人复核——**这是"完成"的复杂度基准线**）：

- **表格查看器 = 零基础全新**：全仓库无 rowspan/colspan 渲染、无 table viewer、无交互模式；api.ts 里 `DocumentDistillationCoverage` 粒度只到 `structure_node`（章节级），证据 ref 只有 `page_no + quote_text` 纯文本，**没有任何 table/row/cell/bbox 字段**。计划要的"矩阵渲染 + 逐 cell 高亮 + pending/uncovered 标注 + spot-check 标记"是全系统最难 UI，只给了 5 条 bullet（~20 行）。
- **覆盖审核 = 仅章节级雏形**：现有 `DocumentDistillationOverview.tsx:97` 只有"覆盖阻断"区块（按 structure_node 列出、单个 3 选 1 下拉、非常驻 tab、无筛选、无表格维度），T8 要的"page/block/table 三级 + 状态筛选 + 跳转 + 三种标注"几乎要重写。
- **T8 数据契约还不存在**（依赖 T1/T7 先落库），计划从未写明 T8 要消费的确切 JSON 形状。
- 计划未交代但实现必撞的 UI/UX 问题：① 大量未覆盖 block/cell 的**批量处理**——现有"逐节点下拉框"对 10 页密集 PDF 的几十 block/上百 cell 直接失效，无批量选择/排序/优先级；② 表格矩阵**渲染交互模型**未定（原生 `<table>` rowspan/colspan vs 自建 grid，宽表横滚+固定表头）；③ **重跑 MinerU/table-first 的入口无处安放**——授权是"建 run 时设一次、无 PATCH"，而"fast 发现表缺失→改用 MinerU 重解析"正是**当前这份文档的处境**，没有一个 bullet 说这个动作挂哪、调哪个 API、要不要新建 run；④ spot-check 从现有一次性 `window.confirm` 跃迁到"逐 cell 持久标记"无设计；⑤ 表格候选 vs 段落候选在"内容审核"tab 的混排/摘要/筛选未定。
- 结论：**T8 规格严重不足**，参照同域最复杂组件的真实工程量，表格查看器 ≥ 458 行级复杂度却只得 ~20 行描述。执行前必须补一份独立 **T8 UI 细化设计**（表格数据契约 + viewer 交互模型 + 批量标注 + 重跑入口）。

### R2 判断与建议

**判断：方向与后端架构 = go 级（round-1 问题全闭环）；但整份计划仍不宜交 Codex 一口气跑**——三个残留：N1（基石 T11 非自主可执行 + bbox 未验证）、N2（回归门无合法基线、防不住目标事故）、N3（T8 UI 严重欠规格且数据契约未定）。

**建议（按优先级）：**
1. **先打一次 MinerU 云端探针**（用已授权真实 PDF，抓原始 content_list 看 bbox/table_html 是否真到）。~30 分钟，决定 Table IR 在这份文档上是否可行，去掉 N1(a) 这个 load-bearing 假设。
2. **拆 goal，不要一口气**。断层线：
   - Goal A（后端地基，不依赖真实 MinerU，可合成 fixture 全自主验）：T1 + T2A（含探针）+ T2 + T3 + T4 + T5 + T6 + T7 + T12。
   - Goal B（发布/检索绑定 + 回归门）：T9 + T10。
   - Goal C（UI）：先出 T8 细化设计，再实现 T8。
   - T11 真实验收：人工跑，在 A/B/C 落地且新 ocr-adapter 实际部署后。不是 Codex 代码任务。
3. **计划再补两处**：N2 回归门 legacy 基线口径 + "高价值表格"定义 + fast 假表格人工排除通路；N3 的 T8 独立 UI 设计。

### R2 探针实测（2026-07-15，用户授权后跑真实 mineru.net）

脚本 `scripts/dev/mineru_bbox_probe.py` 对真实共识 PDF 打 mineru.net（vlm，enable_table/formula=true），结果：

- **N1(a) 解除**：Table IR 原料全在。7 张表全部识别为 `type=table`（pymupdf 仅 1）；每表 `item.content` 为 dict，含 `html`（完整 HTML 表格，7 表共 80 `<tr>`/387 `<td>`→rowspan/colspan 可解析）、`table_caption`、`table_footnote`、`image_source`（表格截图）、`table_type`；item 级 `bbox`；表 1-7 caption 全命中。bbox 充沛（content_list 161 / model.json 633 / layout.json 1168）。
- **暴露精度问题（已回写计划 §1.4 + T2A/T3/§2.4）**：真实结构是 **`content_list_v2.json` 的 `item.content.html`**，非计划泛指的 legacy content_list / item 顶层 `table_html`。现有 adapter `mineru_common._first_str(item,"table_body","table_html","html")` 取 item 顶层，v2 下取不到→必拍空，反证 P0-1。Codex 必须对准 v2 + content.html，否则抽空表。
- **对 T8 的输入**：`content.image_source` 表格截图可直接用于表格查看器的人工比对/spot-check；表格数据契约 = HTML 矩阵 + caption + footnote + bbox + 截图。据此可定稿 T8 设计（原 deferred 项 b 现可动）。
- **N1(b) 仍在**：真实 T11 仍需重建/重发 ocr-adapter + 全栈 + 真实调用，非 Codex 单趟 goal 可闭环（但已确认真实调用会产出好表，值得做）。N2/N3 仍按上文处理。

探针产物（原始 zip 含版权原文）仅存 session scratchpad、不入 repo。

---

## Round-3 Codex 复审（2026-07-15）

对象：Claude round-2 后的主计划、T8 UI 设计、评审档与 `scripts/dev/mineru_bbox_probe.py`。方法：重新读文件，并对照现有 `ocr-adapter`、`document_distillation.py` API、`frontend/src/lib/api.ts` 与 `artifact-export.ts`。

### R3-A. 已确认仍成立

- 主计划 §1.4 对 MinerU-vlm 输出形态的方向判断合理：现有 adapter 的 v2 table 路径确实没有读取 nested `item.content.html`，所以 T2A/T3 必须对准 `content_list_v2 + content.html/table_caption/table_footnote/image_source`。
- T8 默认“不把原始 HTML 作为主渲染、从结构化 cells 渲染”是正确方向；这比直接注入 MinerU HTML 安全，也更利于逐 cell 覆盖叠加。
- N2 修订后的 legacy 基线口径比 round-2 之前更可执行，至少能覆盖“3 条心血管顶掉孕期条目”这种旧管线前驱场景。

### R3-F1【P1】探针脚本不能复现评审档声称的 v2 HTML/tr/td 结论

- 问题：评审档写“7 表、80 `<tr>`、387 `<td>`、`item.content.html` 可解析”，但当前 `scripts/dev/mineru_bbox_probe.py` 原实现只检查 table item 顶层 `table_body/table_html/html`，不读 nested `item.content.html`，也不统计 `tr/td/th`。
- 影响：后续执行者若按脚本复跑，会得到“bbox 可得”但拿不到文档声称的 HTML 细节；评审结论不可复现，容易把人工看 raw zip 的印象当成自动化证据。
- 修订：已修改脚本，优先选择 `content_list_v2.json`，读取 nested `content.html/table_caption/image_source`，输出 `tables_with_nested_content`、`table_html_tag_totals`、`tables_with_image_source` 等字段；主计划 §1.4 增加 sanitized report/hash 固化要求。

### R3-F2【P1】T8 原建议复用导出 sanitizer 做浏览器 HTML 回退，不适合 untrusted MinerU HTML

- 问题：`frontend/src/lib/artifact-export.ts` 的 sanitizer 是导出用途的正则清洗，不是浏览器内 untrusted HTML viewer；即便 admin-only，OCR 返回内容仍应视为不可信输入。
- 影响：如果实现者把 `table_html_sanitized` 用 `dangerouslySetInnerHTML` 渲染，XSS 风险会落到管理员审核页。
- 修订：T8 §7 改为默认不渲染原始 HTML，只以 escaped `<pre>` 展示；如必须 HTML 回退，需专用严格 sanitizer，只允许 table 相关标签且 `rowspan/colspan` 解析为安全整数。

### R3-F3【P1】T8 只有读 shape，没有冻结写 API 与并发保护

- 问题：T8 设计定义了 `CoverageUnit/DocTable/PublishReadiness` 形状，但没有明确批量标注、spot-check、重跑、publish-readiness 的端点，也没有并发保护。
- 影响：前端和后端会在联调时分叉；多人/多 tab 批量覆盖审核可能互相覆盖人工结论。
- 修订：T8 新增 §2.1 API 合同；所有 coverage 写接口要求 `expected_coverage_hash`，hash 不匹配返回 409。

### R3-F4【P2】表格截图端点需要更细的安全边界

- 问题：T8 建议 `GET /runs/{run_id}/tables/{table_id}/image` 是对的，但原文只写 RBAC + `_resolve_run_dir`，未钉死路径来源和 MIME 限制。
- 影响：实现者可能把前端传入路径作为文件源，带来路径逃逸或错误暴露 workbench 文件的风险。
- 修订：T8 §7.3 改为服务端从 DB/IR 的 `table_id -> image artifact` 映射取路径，校验 resolved path 在 run_dir 内、非 symlink、扩展名/MIME 只允许 jpg/png/webp。

### R3 结论

结论：**需修后可交实现**。Claude round-2 的大方向成立，但“探针证据可复现性”和“T8 写接口/安全边界”仍有实际风险。上述四点已回写主计划、T8 设计和探针脚本；后续执行前仍必须重新跑一次更新后的 `mineru_bbox_probe.py`，保留 sanitized report 的 hash/path，不能只引用本评审的口头结论。

---

## Round-3 独立复审（Claude，对 Codex R3 修订对抗性 review）

方法：读 4 个当前文件 + `py_compile` 探针 + 合成 content_list_v2 fixture 实测 `_inspect_content_list`（不外呼 MinerU）+ 逐条比对真实代码/行号。不采信 Codex R3 结论。

### 总体判断：**go（可交实现）** —— 0 P0，Codex R3 四点真实闭环，剩余均为 P2「落到对应任务前钉一下」，不阻塞开工

### A. 探针可复现性 —— verified（2 个 P2）

- v2 优先：`scripts/dev/mineru_bbox_probe.py:389-395` 先选任一 `content_list_v2.json`，否则回退首个；候选全集写入 report `content_list_candidates`（:408）。**verified**。
- nested 读取：`_table_html`(:116-121) 先读 `content.html/table_html/table_body` 再回退顶层；`_table_captions`(:124-130) 读 content+顶层；image_source `:324` 读 `content`。**verified**。
- tr/td/th 统计：合成 fixture 实测 `tr=4/td=5/th=2` 精确，legacy 顶层 fallback、pages 包裹拍平均正确（`table_number_tokens` 命中表1/2/3/4）。正则只数开标签、不误吞 thead/tbody。**verified，足以支撑 report 级 sanity 结论**。
- 隐私：默认 `--out /tmp/...json`(:451) 不入 repo；report 仅结构（keys/counts/长度/bbox 计数/表号 token），无原文。`--dump-raw` 才落原始 zip 且标注勿提交。**verified**。`py_compile` 通过。
- 【P2-A1】§1.4 prose「80 `<tr>`/387 `<td>`」来源是 full.md（我 round-2 用 inspect_raw 手数），而探针复现的 `table_html_tag_totals` 来源是 `content.html`，二者可能不完全相等。重跑探针的数字若与 §1.4 prose 对不上，易被误判「证据不复现」。应把 §1.4 数字标注来源，或改引探针字段。
- 【P2-A2】多 `content_list_v2.json` 时选字母序首个（单 PDF 只有一个，低风险）；已由 `content_list_candidates` 暴露，但未断言唯一。

### B. 主计划修订 —— verified（1 个 P2）

- §1.4 证据固化（`:145`）：要求 report 记录 content_list_member/tables_with_nested_content/table_html_tag_totals/tables_with_image_source/tables_with_bbox/table_number_tokens + 保存 report hash/path。字段名与探针输出一致。**verified**。
- T5.7（`:513`）+ T8.6（`:619-624`）+ Hard Stops（`:846` 探针可复现 / `:847` 禁注入原始 HTML / `:848` 批量写必须 coverage hash 乐观锁）：乐观锁三处都补上了。**verified**。
- 冲突检查：T2A/T3/§1.4 对准 content_list_v2+content.html，一致；T9/T10 strict `source_channel='distillation'` 与 T11 发布/检索一致，无冲突。**无硬冲突**。
- 【P2-B1】T11（`:703,799`）写「`force_vlm_ocr` 或 `mineru_table_first`」不精确：`force_vlm_ocr` 走的是**旧** `vlm_ocr_parser` 路径，只有当 T2A item5 把该后端读取逻辑也改成读 structured payload 时才产 Table IR；否则回落拍平。T11 应**要求 `mineru_table_first`**（新 IR 路径），`force_vlm_ocr` 仅作旧策略备注。
- 【P2-B2】§4 测试门无「批量 coverage 写 + stale hash → 409」用例，乐观锁本身缺回归测试。

### C. T8 UI 设计 —— verified（写接口/安全对；4 个 P2 待钉）

- §2.1 API 合同（`:104-123`）：coverage-units 查询/批量写、tables list/detail/image、spot-check、publish-readiness、rerun-parse 全覆盖；批量写 + spot-check 均要求 `expected_coverage_hash`，不匹配 409。**verified，足以让前后端不分叉**。
- §7.1 安全：默认从 `cells[]` 渲染、原始 HTML 仅 escaped `<pre>`、**明确不复用 artifact-export 导出 sanitizer 做浏览器 viewer**。**verified，方向正确**。
- §7.3 图片端点：服务端从 DB/IR `table_id→artifact` 取路径（不接收前端 path）+ run_dir 内 + 非 symlink + MIME 仅 jpg/png/webp + RBAC。**verified，足够防逃逸**。
- 【P2-C1｜偏 P1 语义】**coverage_hash 契约未钉死**：乐观锁依赖「每次覆盖写都改变 hash」，但计划复用既有名字 `coverage_hash`（现有 `build_coverage_ledger` 的 ledger 内容 hash）——若该 hash 不纳入 per-unit 的 status/reason/reviewed_by，则写后 hash 不变→409 永不触发→乐观锁形同虚设。且 T9.3 的「version.coverage_hash（发布快照）」与 T5.7 的「乐观锁 live hash」是否同一物、各自何时算，未区分。**必须在 T5 前明确：乐观锁 hash 必须覆盖所有可变 coverage 字段**。
- 【P2-C2】图片端点无审计日志、无 `Cache-Control: private/no-store`（版权表图经端点流出，应禁缓存 + 记访问）。
- 【P2-C3】大表/宽表：§2.1 提「可分页/懒加载 cells」，但 viewer §4.1 从 cells[] 全量渲染，未设虚拟化/行数阈值。共识表通常小，但缺 fail-safe 边界。
- 【P2-C4】rerun-parse 新端点（§2.1 `:119`）与现有 `intake`（带 parse_strategy+ocr 授权+source_file）/`redistill` 语义重叠，可能造重复端点。应先确认是复用 intake 还是新建。

### D. Codex R3 findings 是否有代码事实支撑 —— 全部成立，无夸大，无漏判为可选

- R3-F1（探针不可复现，P1）：属实——原提交版探针只查 item 顶层、不读 content.html、不统计 tr/td，「80/387」实来自我手工 inspect_raw。修复经合成 fixture 实测正确。**成立，P1 合理**。
- R3-F2（复用导出 sanitizer 做浏览器 viewer 不安全，P1）：属实，且**纠正的是我 round-2 的弱建议**——artifact-export 是导出用正则清洗，当浏览器 untrusted-HTML sanitizer 用有 XSS 面。改 escaped `<pre>`+专用 sanitizer 正确。**成立，非过度**（默认从 cells 渲染后此风险本已收敛，属纵深防御）。
- R3-F3（只有读 shape、无写接口/并发保护，P1）：属实——我 round-2 的 T8 §2 只给读 shape。补 §2.1 + 乐观锁正确。**成立**。
- R3-F4（图片端点安全边界，P2）：属实——我原 §7.3 只写 RBAC+`_resolve_run_dir`，未钉 path 来源/MIME/symlink。**成立，P2 合理**。
- R3-A 代码论断「现有 adapter v2 table 路径没读 nested content.html」：与 round-1 recon 一致（`mineru_common` 的 legacy+v2 handler 都 `_first_str(item,"table_body","table_html","html")` 取顶层，真实 v2 nests 在 content.html）。**一致**。
- 判断：Codex R3 没有把可选优化写成阻断项；两条（F2/F3）如实修了我方 round-2 的真实弱点。

### E. 额外遗漏（继续找，全 P2，不阻塞开工但应在对应任务前钉）

- 【E1=C1】coverage_hash 组成/时机（见上，最要紧，T5 前钉）。
- 【E2】「sanitized report hash/path 落哪」：Hard Stop `:846` 要求可复现，但探针不自算 report hash、计划未指定验收产物落点。应约定：结构-only report **可提交**到 T11 验收目录（如 `tasks/.../t11-acceptance/`）并记 sha256——否则该 Hard Stop 不可核。
- 【E3】§1.4 形态是 `model_version=vlm` 特有；若 ops 把 `MINERU_MODEL_VERSION` 设 `pipeline`，content_list 表结构可能不同。应注明「形态随 model_version」，T2A/T3 防御性处理或钉死 vlm。
- 【E4】rerun in-progress UI 状态：§4.3 说新 run 独立、发布才 supersede，但**新 MinerU run 解析/蒸馏进行中**时，文档详情页/版本页如何区分「当前 published current」vs「正在审的 run」vs「新 rerun 进行中」未定，易误导审阅者审/发错 run。
- 【E5】HTML sanitizer 前后端归属：`DocTable.table_html_sanitized` 字段名暗示**后端已消毒**，但 §7.1 措辞落在「前端专用 sanitizer」。若将来要 HTML 预览，应钉在**后端**产 sanitized（与字段语义一致），前端只渲染预清洗字段。

### 必须修改项（落到对应任务前，非再开一轮全量修订）

1. **T5 前**：钉死乐观锁 `coverage_hash` 必须覆盖每个可变 coverage 字段（status/reason/reviewed_by），并与发布快照 `version.coverage_hash` 区分口径。【防乐观锁形同虚设】
2. **T8/T2 前**：reconcile `rerun-parse` 与既有 `intake`/`redistill`（复用还是新端点），避免造重复端点。
3. **T11 前**：明确用 `mineru_table_first`（IR 路径）而非 `force_vlm_ocr`；指定结构-only 探针 report 的提交产物路径 + sha256，使 §1.4/Hard Stop `:846` 可核。

### 可后续跟进项（P2，不阻塞）

- §4 补「stale hash→409」乐观锁回归测试；大表虚拟化阈值；图片端点审计+`Cache-Control: private`；§1.4「80/387」标注来源（full.md vs content.html）；注明形态随 model_version。

### 明确结论

**这批 Round-3 修订可以交实现。** 0 P0；Codex R3 四点真实闭环且如实修了我方 round-2 两处弱点；剩余为 P2「落到对应任务前钉」，不构成再开一轮全量修订的理由。**前提不变**：沿用 round-2 的执行模型——拆 goal（后端地基 / 发布检索绑定 / UI）+ T11 真实验收人工跑（重建 adapter+全栈+真实调用非 codegen 单趟可闭环）；上「必须修改项」3 条在对应任务边界钉死即可。

---

## Round-4 Codex 收口修订（2026-07-15）

对象：Claude 独立复审给出的 P2 必须钉项。范围只改方案文档，不进入实现代码。

### 已吸收的 P2

- `coverage_hash` 口径：主计划 T5 增加 `coverage_state_hash`（live 乐观锁）与 `version.coverage_hash`（发布快照）分离；`coverage_state_hash` 必须覆盖 `coverage_status/reason/reviewed_by/reviewed_at/candidate_item_ids_json/spot-check/value-tier override` 等可变字段。
- 乐观锁测试：主计划 §4.1 增加 stale `expected_coverage_hash -> 409` 与 fresh hash 成功写入并 hash 变化的测试门。
- T11 入口：主计划 §4.4 改为正式验收默认使用 `mineru_table_first`；`force_vlm_ocr` 仅在 T2A 已接 structured payload 时作为兼容入口。
- 探针证据落点：主计划 §1.4 指定结构-only report 可提交到 `tasks/document-distillation-source-coverage-table-ir-acceptance/`，同目录保存 `SHA256SUMS`；raw zip 仍不得提交。
- model_version 边界：主计划 §1.4 标明实测形态来自 `model_version=vlm`，若使用 `pipeline` 或其它版本必须重跑探针并加兼容分支。
- T8 rerun 端点：T8 §2.1 要求实现前先与既有 intake/redistill 对齐，优先复用既有能力，避免重复入口。
- rerun UI 状态：T8 §4.3 要求区分 current published version、当前审核 run、rerun in-progress run，防止用户误以为未发布 run 已替代 current。
- 图片端点：T8 §7.3 增加访问审计与 `Cache-Control: private, no-store`。
- 大表 fail-safe：T8 §7 增加 200 行或 2,000 cells 阈值，超过阈值启用分页/懒加载。

### 收口判断

截至本轮，计划可交实现。剩余事项不再作为计划阻断；执行时仍按拆分 goal 推进：后端地基、发布/检索绑定、UI，最后 T11 由人工完成真实验收。

---

## Round-5 Codex 终审后微调（2026-07-15）

对象：Claude Round-4 独立终审中的两个 P2 follow-up。仍只改方案文档，不进入实现。

### 已吸收

- coverage API 字段名消歧：T8 读接口从 `{ coverage_hash, units }` 改为 `{ coverage_state_hash, units }`；批量 coverage 写入和 spot-check 写入从 `expected_coverage_hash` 改为 `expected_coverage_state_hash`。主计划 T5 与测试门同步改名，避免实现者把发布快照 `version.coverage_hash` 当成 live 乐观锁。
- HTML 预览 sanitizer 归属：T8 §7 明确如果未来启用 HTML 回退预览，必须由后端 strict sanitizer 产出 `DocTable.table_html_sanitized`，前端只渲染该后端字段；默认仍是 escaped `<pre>`，不由前端清洗 untrusted HTML。

### 最终判断

方案文档级收口完成，可以进入实现阶段。继续按四段推进：Goal A 后端地基、Goal B 发布/检索绑定、Goal C UI、T11 人工真实验收。
