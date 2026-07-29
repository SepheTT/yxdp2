# Chat 临时 PDF 与资料库精确解析收敛计划

**日期：** 2026-07-30
**状态：** READY — Claude 闭环复审通过，可按本文开发
**基线：** `main` / `b2292474`
**目标：** 把同一份 PDF 的两个真实使用目的明确分开：Chat 附件优先即时问答；资料库文档优先可审计、可检索、表格结构完整的事实来源。

## 1. 决策与完成条件

### 1.1 已确认的产品决策

| 场景 | 解析契约 | 是否进入长期知识库 | 回答中的来源语义 |
|---|---|---|---|
| Chat 临时附件 PDF | PyMuPDF 文字层快速提取；不做 OCR 等待 | 否 | `临时附件 · 快速文本提取`，不是已验证资料库证据 |
| 资料库 PDF（含由资料库文件建立文档知识） | `mineru_table_first`，全页、结构化内容与表格覆盖验证 | 是 | 只有激活后的当前解析版本可用于检索和文献依据 |
| 病例/沙箱上传 | 保持既有路径 | 本计划不改变 | 本计划不改变 |

这里的“所有资料库文件”对 PDF 指 MinerU；DOCX、MD、TXT 继续由现有本地非 PDF 解析器处理，不能错误地承诺 MinerU 能解析非 PDF。

### 1.2 观察到的根因

1. Chat 的 `upload_origin=chat` 先以 `text_layer_only` 生成 PyMuPDF 临时文本，随后却创建 `kb_documents` 并强制 `force_vlm_ocr` 后台入库（`backend/app/api/v1/library.py`）。这与“临时附件不让用户等待”矛盾。
2. 资料库的 `create_pending_kb_document()` 从全局 `get_kb_default_pdf_parse_strategy()` 取得策略；该设置也被病例审查、沙箱等路径调用。直接把全局默认改为 MinerU 会越过本计划范围。
3. Canonical ingest 在 `DOCUMENT_IR_UNIFIED_INGEST_MODE=shadow`（缺省值）或 OCR policy 未显式保存时，将已验证解析停在 staged，并返回 `shadow_mode_no_activation` / `ocr_policy_not_configured`。现有状态投影仍显示“解析中”，造成无限等待假象。
4. 本地刚上传的《颅内曲霉菌病诊治中国专家共识》已成功产生 Document IR 与 31 条 staged chunks，却因 `shadow_mode_no_activation` 未激活。它不能作为成功案例，也不能手工改 DB 指针来绕过激活门。
5. 首次 canonical ingest 在 shadow/policy gate 后会清除当前请求指针，却保留 `parse_status=running` / `availability_state=processing`；资料库 presenter 又没有最近终态 request 的原因码，因而无法把“已验证、等待启用”与真正运行中的任务区分开。

### 1.3 完成条件

1. Chat 上传的 PDF 在一次请求内只保存会话附件与 PyMuPDF 临时文本；不会创建 `kb_documents`、`document_ingest_requests`、Document IR 或后台 OCR 任务。
2. Chat 的 PDF 有可用文字层时可立即发送；消息/附件快照能辨识它是临时快速文本，而不是资料库已验证证据。无文字层或提取为空时不伪造“正在解析”，而是明确提示无法快速读取并引导用户上传资料库。
3. 新资料库 PDF 的每个线上首次入库入口——`library_upload`、`system_kb_upload`、`kb_upload`、`kb_submission`（直入和审批后）及“由资料库文件建立文档知识”——都明确请求 `mineru_table_first`，不读取或改写现有全局病例 PDF 默认策略。
4. 在部署已配置 `DOCUMENT_IR_UNIFIED_INGEST_MODE=active`、`knowledge_document_ocr_policy=local_trusted` 且 MinerU adapter ready 的条件下，资料库 PDF 只有在结构化 payload、页覆盖与三方投影校验通过后才激活为 `is_searchable=true` / `availability_state=ready`。
5. 上述激活前置条件缺失时，首次入库文档持久化为既有 `availability_state=deferred`（保留 `index_status`，绝不写专供 paused-mode 自动恢复的 `ingest_deferred`），API 同时给出最新终态 request 的阻断原因；UI 显示“已验证，等待启用”与具体原因，绝不继续显示“正在自动解析”。已激活的旧版本继续可检索。
6. 已有 PyMuPDF/泛 OCR 版本不会被静默当成 MinerU 版本；仅当操作者在资料库详情显式选择“使用 MinerU 精确重建”时，才以 `mineru_table_first` 产生新的 parse run 后切换。

## 2. 范围

### Now

1. Chat 临时 PDF 快速路径、附件语义和前端状态。
2. 资料库 PDF 的 MinerU table-first 选择、Canonical activation 前置检查及真实状态投影。
3. 管理员可见的“资料库精确解析已就绪”状态：MinerU provider、OCR trust policy、unified ingest mode 与是否允许激活。
4. 针对上述路径的单元、API、DOM 与一次本地真实文档验收。

### Later

1. 用户将 Chat 临时附件显式“保存到资料库”的产品入口。若以后增加，它必须以原 PDF 新建 MinerU parse run，不能复用 PyMuPDF 文本。
2. 对历史资料库全部批量 MinerU 重解析、影响面统计和迁移队列治理。
3. Chat 对扫描件/复杂表格的按页 OCR 交互；当前只给出明确升级路径，不在 Chat 中隐式发起 OCR。
4. 对 tri-graph 的质量评估、召回准确率 benchmark 与表格治理平台。

### Not needed

1. 改变病例审查、技能运行或沙箱上传的 PDF 默认解析策略。
2. 修改按目标整理审核工作台、发布/审核并发逻辑或模型路由。
3. 为临时 Chat 文件建立 Document IR、向量索引或长期知识版本。
4. 手工 SQL 激活、覆盖或删除既有 parse run / chunk / Qdrant 数据。
5. 改动只由离线 seed 脚本调用的同步 `create_kb_document()`；它不是任何上传 API 的生产入口。

## 3. 目标架构与不变量

### 3.1 Chat 临时附件：快速但不冒充证据

```text
Chat 上传 PDF
  -> files（source_channel=chat_upload，session 仍做权限约束）
  -> PyMuPDF text_layer_only -> inline_context
  -> attachment snapshot: source_kind=temporary_chat_pdf, parse_quality=text_layer_fast
  -> 本轮 / 后续会话附件上下文

不创建 kb_documents / document_ingest_requests / Document IR / retrieval chunks
```

- 保持现有文件大小、扩展名、`files.owner_user_id`、`chat_messages.attachment_ids_json` 会话归属、会话继承和附件上限约束。`inline_context` 继续持久化在 `files`，因为同一会话的后续轮次需要再次读取它；Chat 路径不得沿用“正式索引完成后清除 inline_context”的清理逻辑。
- 只有 `inline_context` 非空的临时 PDF 才是 ready；空文本、解析异常或扫描件进入 `fast_text_unavailable`，发送前提示“快速读取不足，请上传资料库进行 MinerU 精确解析”。
- 注入 LLM 的附件块保留实际文本，并附最小的机器可读来源标记。展示层将它标成“临时附件 · 快速文本提取”；它不能被 `is_searchable`、资料库检索或资料库引用 UI 伪装为已验证来源。
- 这不是对临时内容做新的医疗结论拦截。本计划只确保来源语义真实；既有运行时 evidence gate 的行为不扩展也不削弱。

### 3.2 资料库 PDF：唯一的精确事实来源路径

```text
资料库 PDF
  -> kb_documents(parse_strategy=mineru_table_first)
  -> canonical ingest: MinerU -> Document IR -> staged PG/Qdrant projections
  -> structured payload / coverage / exact-run verification
  -> 单事务 activation
  -> active_parse_run_id + is_searchable=true + availability=ready
```

- 不改 `get_kb_default_pdf_parse_strategy()` 的全局语义，因为 review service、sandbox service 等仍使用它。
- 新增资料库专用策略解析函数/常量（名称在实现时以最小改动确定）。它只接受 `library_upload`、`system_kb_upload`、`kb_upload`、`kb_submission` 等资料库 source channel，供 `create_pending_kb_document()`、`kb_service.create_kb_document_async()`、资料库首次建立 Document Knowledge 和 canonical fallback 共用；PDF 固定为 `mineru_table_first`，非 PDF 保持现有 native path。
- `mineru_table_first` 使用现有 `resolve_parse_policy()`、`parse_pdf_routed()`、Document IR 与结构化表格覆盖校验；不可把 `force_vlm_ocr` 标签改名为 MinerU，也不可在 adapter 不可用时降级为 PyMuPDF 后仍激活。
- OCR policy 继续由既有 `knowledge_document_ocr_policy` 管理。生产环境必须由管理员显式保存 `local_trusted`；这记录“院内 MinerU 可处理文档”的授权事实，而非依赖环境变量猜测。
- Unified ingest mode 继续是部署开关。生产清单必须设为 `active`；代码不得把未配置的开发/旧部署静默升级为 active。缺省 shadow 仍可用于迁移验证，但其状态必须对用户诚实。

### 3.3 激活与失败语义

| 条件 | 文档状态 | 用户可见动作 | 检索行为 |
|---|---|---|---|
| MinerU + policy + active 全部通过 | `ready` | 原文可问答 / 可按目标整理 | 只读 newly active parse run |
| `shadow` 已完成验证 | `deferred` + `latest_ingest_failure_code=shadow_mode_no_activation` | 提示管理员启用 unified ingest | 不可检索；旧 active 版本不变 |
| OCR policy 未保存或非 trusted | `deferred` + `latest_ingest_failure_code=ocr_policy_not_configured` | 提示保存院内 MinerU OCR 授权 | 不可检索；旧 active 版本不变 |
| MinerU、结构 payload、覆盖或投影验证失败 | `failed` / `partial`（保留现有具体错误码） | 显示失败原因与重试入口 | 不可检索；旧 active 版本不变 |

不新增 `activation_blocked` 数据库或 availability enum。真实请求继续保留 `partial + failure_code`；资料库 API 通过一次按 `doc_id` 批量查询最近 request 的方式补充 `latest_ingest_request_status` / `latest_ingest_failure_code`，不依赖已经被终态清空的 `current_ingest_request_id`，也不新增每行 N+1 查询。前端以 `deferred + 上述两类 failure_code` 派生“已验证，等待启用”。

## 4. 实施步骤

### A. 冻结附件与资料库 API 契约

1. 在 `backend/app/api/v1/library.py` 将 `upload_origin=chat` 从“上传后共同入库循环”中分出：保留 `save_uploaded_files()` 与 `text_layer_only` inline extraction，跳过 placeholder `kb_documents`、`enqueue_library_ingest()` 与 `force_vlm_ocr` override。
2. 在 `backend/app/api/v1/chat.py` 的 `_get_file_parse_status()`、`_fetch_upload_rows()`、`_load_attachment_contents()` 和 `_materialize_snapshots()` 中，根据 `source_channel=chat_upload` 区分临时 PDF：有 `inline_context` 即 ready，并在 `_materialize_snapshots()` 的 PDF `not is_searchable` 分支之前优先注入该持久化文本；不可读取时返回明确的快速解析不可用码。不得让“未创建 kb_documents 所以 is_searchable=false”回退为“PDF 正在后台解析中”。
3. 在 `frontend/src/lib/api.ts` 扩展 Chat 附件状态的最小显式字段（例如 `source_kind` / `parse_quality` / `readiness_reason`），保持旧字段兼容。
4. 在 `frontend/src/components/chat/ChatView.tsx` 与 `frontend/src/components/chat/NewTaskComposer.tsx` 停止为临时 PDF 无限轮询索引，展示“快速文本提取”或升级提示；不改变一般文件和资料库引用的 loading 行为。

### B. 把资料库 PDF 策略固定到 MinerU table-first

1. 在 `backend/app/services/upload_service.py` 把 `library_upload` 与 `system_kb_upload` PDF 的默认策略收敛到专用 `mineru_table_first` 选择，不读取全局 review/case 默认策略；保留显式 override 仅供受控重解析入口使用。
2. 在 `backend/app/services/kb_service.py` 让 `create_kb_document_async()` 使用同一选择器；这覆盖 `POST /kb/documents` 的 `kb_upload` 以及 `POST /kb/submissions` 的直入、审批后 `kb_submission`。同步解析的 `create_kb_document()` 仅被离线脚本调用，保持不动并在测试中证明其不属于线上资料库入口。
3. 在 `backend/app/api/v1/document_distillation.py` 的“由已有资料库文件建立文档知识”路径中，使首次创建 `kb_documents` 走同一资料库 MinerU 策略，避免它绕回全局 `force_vlm_ocr` / `fast`。
4. 在 `backend/app/services/canonical_ingest_service.py` 仅当历史行缺失 `parse_strategy` 时使用同一资料库默认，保证新建、retry 和 recovery 的选择一致；已有明确 `fast` / `force_vlm_ocr` 行不被静默改写。
5. 扩展既有 `POST /library/files/{file_id}/reprocess` 的受控请求参数：仅资料库 PDF 可显式请求 `target_parse_strategy=mineru_table_first`。服务层在同一 enqueue 事务中更新该文档策略，queue 冲突/失败时恢复旧策略；默认 reprocess 和 `/kb/documents/{doc_id}/reparse` 继续保留行内既有策略。资料库详情只对有权限的用户显示“使用 MinerU 精确重建”，不得把该选择伪装成自动升级。
6. 更新必要的 TypeScript label、资料库详情 presenter 与管理端说明，使 `mineru_table_first` 显示为“MinerU 精确解析（表格优先）”。不要把全局“病例 PDF 引擎”卡片误称为资料库默认。

### C. 让 activation 配置可操作、阻塞状态可诊断

1. 复用 `GET/PUT /settings/knowledge-ocr-policy`，在现有管理员设置页增加最小卡片：显示 `local_trusted` 是否已保存、当前 OCR provider、以及这个策略是资料库 activation 的前置条件。保存仍需要管理员权限和已有审计字段。
2. 在现有 OCR health / runtime diagnostics presenter 上增加“资料库 MinerU readiness”判断：要求 router enabled、adapter reachable、provider 为受支持的 MinerU provider、policy configured 且 `local_trusted`、unified ingest mode 为 `active`。不把“generic VLM adapter ready”误报为资料库 MinerU ready。
3. 在 `canonical_ingest_service._restore_document_state_after_shadow()` 对无 active 版本的 verified request 写现有 `parse_status=success` / `availability_state=deferred`，但**不写** `index_status=ingest_deferred`，因为后者会被 `resume_deferred_ingest()` 自动重新排队；保留终态 request 的具体 failure code。有 active 版本时保留其 `ready` served state。资料库列表和详情从一次批量的最近 request lookup 获得 `latest_ingest_*` 字段，前端 `document-availability.ts` 仅将两种阻断码渲染为“已验证，等待启用”，而不是 processing。不得自动重跑、不得手动翻转 pointer。
4. 对上述 `deferred + activation reason` 的资料库 PDF，在 MinerU readiness 已满足后提供显式“使用 MinerU 精确重建”操作；通用 deferred 文档仍沿用既有不可重处理规则，避免绕过暂停 gate。
5. 在部署文档/本地启动诊断中写明正式环境所需的两项配置：`DOCUMENT_IR_UNIFIED_INGEST_MODE=active` 与一次管理员保存的 `knowledge_document_ocr_policy=local_trusted`。配置只在目标环境显式写入；不提交密钥或环境私密值。

### D. 重建样本并验证真实端到端

1. 在配置满足前置条件后，使用资料库的显式 `target_parse_strategy=mineru_table_first` reprocess 为《颅内曲霉菌病诊治中国专家共识》产生新的 MinerU parse run；不改旧 run、不直写状态。
2. 验证新 run 的 `parse_strategy`、parser/provider receipt、Document IR hash、structured table payload/coverage、active pointer、PG chunk projection、Qdrant exact-run projection 与 `is_searchable=true`。
3. 只把这份样本文档当作本次验收；不在本计划中批量改造历史资料库。

## 5. 测试与验收

### 5.1 后端自动化

1. Chat 上传 PDF：断言保存 inline text、`source_channel=chat_upload`、无 `kb_documents`、无 ingest request、无队列任务；text layer 为空时返回 `fast_text_unavailable`，不伪造 pending。
2. Chat 会话注入：覆盖当前轮和重新进入同一会话后的 `_materialize_snapshots()`；临时 PDF 均注入 `files.inline_context` 与临时来源标记，绝不进入 `not is_searchable -> PDF 正在后台解析中` 分支。普通资料库引用仍走 active version retrieval；所有权、attachment id 继承和同 source_channel 去重断言保持成立。
3. 资料库新 PDF：即使全局 `get_kb_default_pdf_parse_strategy()` 被 mock 为 `fast` 或 `force_vlm_ocr`，来自 `library_upload`、`system_kb_upload`、`kb_upload`、`kb_submission` 直入、`kb_submission` 审批和 document-knowledge intake 的新 `kb_documents.parse_strategy` 都是 `mineru_table_first`；病例/沙箱调用全局 getter 的既有测试保持不变。
4. Canonical activation：用固定 structured MinerU fixture 验证 active 模式 + local trusted policy 会激活；provider/structured payload/page coverage/三方验证任一失败都 fail closed，旧 active version 保留。
5. Blocked semantics：用首次入库 fixture 分别覆盖 `shadow_mode_no_activation`、`ocr_policy_not_configured`。断言 request 为 `partial + failure_code`、文档为 `parse_status=success + availability_state=deferred`，但 `index_status` 不是 `ingest_deferred`、不存在仍在运行的 current request；`list_library_files` 和单文件详情均返回 `latest_ingest_failure_code`，启动 repair/resume 也不产生新队列任务。
6. Display semantics：在 `frontend/src/lib/document-availability.test.ts` 增加两种 reason 的 state/badge/action 断言——显示“已验证，等待启用”、可进入配置、只有资料库 PDF 在 readiness 满足时可触发显式 MinerU 重建；其他 deferred 不可重处理。
7. 解析策略与管理端 health：测试 MinerU readiness 不接受 generic provider、不接受 `force_vlm_ocr` 的假阳性，并覆盖 `local_trusted` 与 `active` 缺失的 reason。

### 5.2 前端自动化与人工检查

1. `ChatView` 与 `NewTaskComposer` DOM：有文字层的临时 PDF 不轮询、不禁用发送，显示快速来源；空文字层显示升级资料库提示。
2. 资料库详情/Document Knowledge：MinerU 策略和“已验证，等待启用”派生展示正确呈现；不把两种 activation 阻断码当作 processing。
3. 管理设置页：非管理员不可保存 policy；管理员可见 provider、policy、mode 与准确的阻塞原因。
4. `npm run build`、相关 DOM tests、相关后端 unittest 均通过；既有失败必须单列为基线证据，不能归为本次通过。

### 5.3 真正完成的验收证据

| 场景 | 必须看到的证据 |
|---|---|
| Chat 文字型 PDF | 上传后可立即发送；DB 无 KB/ingest 行；消息快照/界面标明临时快速来源 |
| Chat 扫描 PDF | 无永久 worker；明确“不足以快速读取，上传资料库精确解析” |
| 资料库 PDF | MinerU table-first receipt、Document IR、结构表格/coverage、active pointer、PG/Qdrant 同 run、可检索 |
| 配置缺失 | 明确 activation blocked，不是无限 parsing；旧 active 仍可问答 |
| 当前颅内曲霉菌病样本 | 新 MinerU run 取代其 staged PyMuPDF run 后才变 ready；验证表格/页面证据 |

## 6. 上线、回滚与观测

1. 发布前执行 MinerU readiness live probe（使用无敏感 synthetic PDF）并记录 provider、policy、mode、时间与结果；没有这些证据不得把环境切 active。
2. 先在本地/预发布以一份新资料库 PDF 验收，再在生产按同一 preflight 执行。`active` 前不得批量重试现有文档。
3. 新资料库 parse 失败时保持 fail closed；不回退为 PyMuPDF 后激活。旧 active parse run 保持服务。
4. 紧急情况下可把 unified ingest 切回 `shadow` 阻止新的 activation；UI 必须显示“等待启用”，不能误报失败或解析中。Chat 临时快速路径不依赖该开关。
5. 日志/指标至少记录：upload origin、requested/effective parse strategy、OCR provider、policy mode/configured、unified ingest mode、request terminal code、active parse run、chunk/table/coverage counts。日志不得记录原始医疗正文或 OCR token。

## 7. 风险与明确不做的推断

1. `mineru_table_first` 的结构语义需要 adapter 返回完整 structured payload；“adapter 是 MinerU”本身不足以证明表格正确。因此 activation 依赖现有完整性检查，验收需要检查具体表格证据。
2. 临时 PyMuPDF 文本可能遗漏扫描页、表格或多栏顺序；其价值是速度，不是资料库级准确度。标识来源是必要安全边界。
3. 这份计划不假定当前本地/生产的 MinerU provider 名称、policy 或 environment 值已经正确；实现后的 live preflight 以实际状态为准。
4. 不新增模型路由、不改变 MiniMax 禁令，也不把 OCR adapter 与 LLM 模型设置混为一项配置。

## 8. Claude 审查问题

1. Chat 快速路径是否真的不会再通过任一后门创建 KB/ingest/Document IR？
2. 资料库 MinerU 默认是否可能误伤病例、沙箱、技能运行或历史明确策略？
3. activation blocked 是否在数据库、API、UI 与恢复路径上完整闭环，且保持旧 active 版本？
4. MinerU readiness 是否足以验证“表格结构可用”，而非只验证服务端口存活？
5. 测试是否证明了两条路径的隔离、证据语义和 PG/Qdrant active-run 一致性？

## 9. 评审记录

- 2026-07-30：Claude 初审为 `NOT READY`，发现 Chat 历史附件的 `_materialize_snapshots()` 回归点、`kb_service.create_kb_document_async()` 的资料库入口遗漏，以及 activation 阻断原因未进入资料库 presenter 的缺口。
- 2026-07-30：修订后 Claude 闭环复审为 `READY`。确认 `index_status=ingest_deferred` 不可用于这类阻断态，避免启动时 `resume_deferred_ingest()` 自动重新排队。
