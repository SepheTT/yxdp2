# 正文补录实现报告

日期：2026-11-04。工作区 `yxdp2-wt-textsupp`，分支 `feat/text-supplement`，基线 `f58754e072512c7bfa171d846b3cb06f126128ee`。实施依据为 design.md §11、alignment.md 最终决定和八张界面稿；没有修改这些设计文件。

## 完成条件与修复位置

因果链是“原 PDF 有字 → 解析正文缺字/错字/标题断开 → IR 不完整 → 正常投影及读取拿不到正确内容”。本实现把经过逐条确认的精确操作作为 `text_supplement` 修复输入，沿现有 structure repair → 新 IR → 章节 annotation → 单文档投影 → 三方验证 → 激活流水线处理。草稿、确认和排队均不提前改变活动正文；没有改 PDF、增加补录索引或全库重向量。

已实现：

- 追加式草稿修订、确认凭据、人工逐条确认、24 小时服务端代核授权及撤销、不可变原页 PNG 与图哈希绑定；普通 JSON 不能声明确认身份。
- 服务端统一八态、动作能力、完整八态计数、所有者待确认角标、按可读文档分组的全库筛选及分页。
- 补缺行/段内插句、精确更正、单段标题恢复和相邻两片合成标题；Unicode 码点范围、双侧锚点哈希、同隙顺序及重排后确认失效。
- 80/256 字、6/20 处、3%/10% 区域并集、20% 页并集限额；确认与应用都按累计有效范围检查；反向撤销不占新增名额。
- 单条反向 pending 草稿、明确的撤销意图确认、精确旧来源恢复、依赖冲突拒绝；正文版本、累计变更、表格/流程图修复及锁内回退影响预览、必填原因。
- 所有实际替换正文的重解析路径在请求创建及激活前强制校验 preflight/ack_hash；保留 IR 的重投影不被误拦。
- 普通内容发布在依赖闭包、预检、实际构建及缓存包下载处阻止有效补录，返回指定 409 和全部阻塞资料。
- 资料库专用痕迹开关、文字标记、详情、确认快照、PDF 旁栏、切片诊断、版本界面；共享预览组件默认不请求痕迹。
- 普通正文公开/模型白名单投影、统一中性提示，保留实际 OCR/表格/图中文字风险；旧回答继续按旧快照契约回放。
- 通用“资料”文案；未给授权药品说明书数据包加入口。另验证了指南编号标题的合成及章节终止边界。
- `scripts/text_supplement_batch.py` 提供 import / review-package / confirm-proxy / apply，默认不执行；用法见 [batch-script.md](batch-script.md)。本次仅检查帮助入口，未导入、代核或应用任何资料。

## 文件与数据变更

| 部位 | 文件及用途 |
| --- | --- |
| 新核心 | `backend/app/services/text_supplement_contract.py`：精确编辑、锚点/限额、分段来源、有效范围与逆操作；`text_supplement_service.py`：权限、账本、图片、状态、确认/代核、队列、版本及各门禁 |
| 新 HTTP | `backend/app/api/v1/text_supplements.py`；`library.py` 挂载路由并提供资料库显式详情计数；`kb.py` 扩展重解析输入 |
| 数据定义 | `backend/app/core/database_pg.py`：新增 `text_supplement_drafts`（draft_id + revision）、`text_supplement_events`、`text_supplement_page_images`；三表禁止 UPDATE/DELETE；扩展既有 repair_kind CHECK，允许 text_supplement |
| IR 与流水线 | `document_structure_repair_service.py`、`document_distillation_ir_service.py`、`document_mineru_ir_service.py`、`document_retrieval_projection_service.py`、`canonical_ingest_service.py`：复用修复链、累计 manifest、来源证明、激活前复查及 served 审计 |
| 共用门禁 | `document_ingest_request_service.py`、`kb_service.py`、`library_file_service.py`：重解析确认传递/强制；`content_release_service.py`：发布闭包和缓存包门禁 |
| 证据/模型/公开展示 | 新 `document_source_public_view.py`；修改 `document_evidence_status_service.py`、`document_source_reading_service.py`、`document_source_limited_explanation_service.py`、`agent_controlled_excerpt_tool_service.py`、`source_qa_model_view.py`、`source_qa_contract.py`、`chat_message_adapter.py` |
| 新前端 | `frontend/src/components/library/text-supplement/`：Editor、Shared、Queue、LibrarySupplements、BodyVersionsDialog、ReparseGuardDialog、DiagnosticSupplementTrace、positions 及两个测试文件 |
| 前端接线 | 资料库 `page.tsx`/`LibraryManagementMenu.tsx`、知识库 `kb/page.tsx`、`DocumentParsedContentDrawer.tsx`、`FileDetailPanel.tsx`、`FileMaintenanceDrawer.tsx`、`LibraryFilePreviewDialog.tsx`、`KbPreviewDrawer.tsx` |
| 前端契约/文案 | `frontend/src/lib/api.ts`、`evidence-recognition.ts`/其测试、`document-availability.ts` |
| 测试与夹具 | 新 `test_text_supplement.py`、`test_text_supplement_service.py`、`test_text_supplement_pg.py`；更新 recognition/model/figure/source-admission 相关七个单测、`test_source_qa_figure_text_pg.py` 和公开 figure publication 夹具 |
| 脚本/交付 | `scripts/text_supplement_batch.py`、本报告、`batch-script.md`、`verification-results.json` |

既有 `document_structure_repairs` 保存冻结操作和确认凭据，既有 `document_ingest_requests` 负责执行状态。PNG 字节以 base64 保存在专用不可变资产表；没有另建身份、队列或索引服务。

## 接口

`D=/api/v1/library/documents/{doc_id}`，`S=D/text-supplements`。读动作沿既有文件读权限；写动作重新查数据库身份并要求文档所有者为当前管理员。代理确认没有公共 HTTP 路由。

| 方法 | 路径 |
| --- | --- |
| GET | `/api/v1/library/text-supplements`；S；S/{draft_id}；S/editor；S/page-image；S/trace；D/body-versions |
| POST | `/api/v1/library/text-supplements/import`；`/proxy-authorizations`；`/proxy-authorizations/{id}/revoke`；S；S/apply；S/reorder；S/{draft_id}/confirm、reject、retry、revert-draft |
| PATCH | S/{draft_id}，带 expected_revision |
| POST | D/body-versions/rollback-preview；D/body-versions/rollback；D/reparse-preflight |
| 扩展既有请求 | `/api/v1/library/files/{file_id}/reprocess` 与 `/api/v1/kb/documents/{doc_id}/reparse` 增加 text_supplement_ack / expected_active_pair |

主要冲突：基础身份或修订变化 409；无所有者管理员权限 403；导入权威字段 422；超硬限 422 `text_supplement_limit_exceeded`；重解析缺少/过期确认 409 `text_supplement_reparse_confirmation_required`；发布 409 `content_release_text_supplement_unsupported`，含 blocking_documents 与 next_action。

## 与设计的偏差和限制

1. 文件详情也是附件/试跑的共用入口。为满足隔离约束，只有 `GET /library/files/{id}?include_text_supplement_summary=true` 才加 summary，资料库显式请求；默认详情不返回补录计数。资料库专用清单始终返回统一 summary。
2. 新增 `POST S/reorder` 原子修改整个空隙内的顺序，并使全部相关确认失效；逐条 PATCH 无法安全交换序号，因此需要此窄接口。
3. 当前 PDF 预览是浏览器原生 iframe，不能可靠取得 PDF 内部缩放/滚动坐标。本实现采用设计允许的“共享 PDF + 资料库专用旁栏”，详情展示冻结原页的框选局部；编辑器本身可叠框、旋转、缩放。**未在原生 PDF iframe 内直接叠框或精确滚到 bbox**，只跳页。未引入新的 PDF 渲染器。
4. 旧解析框没有可信旋转转换元数据时，按 §11.3 返回 unknown/null，不猜框；用户在整页图上新框选。新框严格绑定整页 PNG 坐标。
5. 标题结构撤销要求涉及块仍与冻结结构吻合；同块后续改动可能触发保守冲突，须先撤相关操作或整版回退。普通文字逆操作支持同块互不相交的后续修改。
6. 历史 publication 的旧提示仅保留在其不可变回放/验证分支；新展示和新模型视图统一中性提示，未重写旧回答。历史修复缺少可靠账号/时间时明确显示记录未提供。
7. apply 请求最多可带 40 个操作，以容纳“撤销 20 处旧项 + 20 处替换项”；生效后的有效条目硬限仍为 20，不把逆操作误当新增配额。仅做请求 schema 验证，没有提交实际请求。

## 验证结果

所有后端命令从仓库根执行，使用项目测试隔离入口：`pharmacy_review_test`、测试专用 Redis/临时存储。未启动正式应用、未写正式资料库、未执行 58 份处理、未调用代核模型；未读取 .env 或令牌文件，未执行远程操作。

主要复跑命令（基线模块清单及日志路径另见 verification-results.json）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_text_supplement backend.tests.unit.test_text_supplement_service backend.tests.unit.test_text_supplement_pg -v
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_text_supplement backend.tests.unit.test_text_supplement_service backend.tests.unit.test_source_qa_figure_text -v
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_text_supplement backend.tests.unit.test_text_supplement_service backend.tests.unit.test_text_supplement_pg backend.tests.unit.test_source_qa_figure_text -v
cd frontend
npx tsc --noEmit
npx tsx src/components/library/text-supplement/positions.test.ts
npx tsx src/components/library/text-supplement/TextSupplementEditor.dom.test.tsx
npx tsx src/lib/evidence-recognition.test.ts
npm run build
```

下列结果来自实际日志，完整路径、失败项及源码哈希见 `verification-results.json`：

| 检查 | 实际结果 |
| --- | --- |
| 收尾全量后端 | **15,267 tests，1483.773s，failures=4，errors=0，skipped=106**。其中三个失败在 main 复现；另一个是已修正的旧提示断言，见下文。不能描述为全量通过 |
| 最终源码相关模块 | 三份补录模块加 `test_source_qa_figure_text`：**73 tests，1.318s，OK**；其中补录 56、图文证据 17。包括真实 PostgreSQL 临时表和临时 PDF；队列投递替换，不代表真实 worker 已完成应用 |
| 指南编号标题专项 | 已含在最终 73 个测试中；另一次单独运行 1 test，0.020s，OK。证明合成、章节和投影，不代替浏览器实测 |
| apply 输入边界 | 直接构造 ApplyBody 验证 40 个撤销/替换条目可进入业务校验，exit 0；有效数 20 的硬限由现有累计限额单测验证；未投递请求 |
| main 失败模块对比 | f58754e07 的隔离完整源码副本，在其根目录执行本轮曾失败的 16 个模块：139 tests，15.981s，failures=3，errors=0；补跑 `test_source_qa_figure_text`：17 tests，0.889s，OK |
| 前端 | `cd frontend && npx tsc --noEmit`：exit 0；positions：13 个断言；Editor DOM：确认门禁、改动失效、只读控件、共享预览不取 trace；recognition：版本/回放/文案/分组检查；`npm run build`：exit 0，完成静态/动态路由构建 |
| 差异 | `git diff --check` 通过 |

main 实证复现的三个失败：

- `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` 的两个 subtest：expected label_catalog_identity_incomplete，actual label_unconfirmed。
- `unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：冻结的 kb_scope 带 file_ids。此项也列于 `~/.yxdp2/ops/known-failures.txt`。

第四个失败为 `unit.test_source_qa_figure_text.FigureTextSafetyTests.test_model_view_never_includes_visual_order_paths`：仍断言旧“程序识别、未人工核对”，与 Q2 最终决定冲突。已更新为中性图中文字提示，并继续断言不含路径/视觉顺序。当前源码的该模块 17 个用例包含在最终 73 个通过结果中。

**测试快照边界：** 收尾全量开始后，只增加了本功能的单 bbox 输入规范化、apply 请求容纳逆操作的条数边界及对应兼容检查，并修正上述旧提示断言；共用 source_qa/content_release/检索投影生产代码未再修改。最后的 73 个测试在全部修改后执行。没有把增量复测冒充又一次完整全量通过。

早期两套全量测试并行导致连接耗尽，其结果已弃用；之后改为串行。启动 DDL 的重复触发器锁争用、公开白名单遗漏病历既有字段、旧夹具提示版本和 worktree 缺少 agent-runtime 依赖的问题均已定位并修正，不能把早期失败算成基线失败。最终结果以交付日志为准。

浏览器验证受环境阻塞：Playwright Chrome 在当前沙箱启动失败，Computer Use 返回 browser host unavailable。未获得运行界面的截图，也没有进行八张图的像素/交互视觉验收。DOM 检查证明控件与请求边界，不证明真实视觉效果、原 PDF 页框或四个原件的实际应用成功。

## 分阶段提交与未完成项

本次提交已获授权，但共享 git 目录不在可写根中。执行 git add 时系统拒绝创建 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-textsupp/index.lock`（Operation not permitted）。未绕过权限，HEAD 保持 f58754e07；**未产生阶段提交**。

可按以下依赖阶段审核和提交：

1. `feat: 实现正文补录后端与证据门禁`：数据表、contract/service/API、IR/修复流水线、公开/模型隔离、共用门禁及全部后端测试/夹具。它们互相依赖，应作为一个可验证阶段。
2. `feat: 接入正文补录编辑器与版本管理`：全部前端接线、界面与测试。
3. `feat: 提供补录服务端批次入口与交付说明`：脚本、使用说明、报告和结果。

以上是待提交分组，**不是已经存在的 commit**。前端和脚本依赖后端接口，回退应按逆序进行；只撤代码不会删除已经存在的不可变审计。

剩余必需验收：实际浏览器与 M32/M36/M25/M24 验收、阶段提交。未做 Claude 独立审核；未执行任何真实批次导入或部署。Later/Not needed 未实施。

## 给 Claude 的审核重点

1. 独立追 exact ranges → 分段来源 → IR hash → annotation → projection → 三方验证 → active pair；尤其零序号、表格续页、同隙多插入、相邻标题剩余正文、部分覆盖后仍 active。不要以排队成功代替生效证明。
2. 代理授权及人工确认不互相冒充：数据库角色/所有权、冻结修订、过期/撤销、原页图字节哈希、旧复核包拒绝新修订、confirm_revert、幂等回放及 worker/activation 再校验。
3. 逆操作继承旧来源而非伪造人工核验；新增块不得吞掉后续内容；结构冲突与依赖必须拒绝。回退预览不能漏掉表格或流程图，preview_hash 锁内重算。
4. 重解析门禁覆盖共用请求创建与激活；发布检查完整依赖闭包和缓存包；同文档并发、失败保留旧活动版。
5. 逐入口检查模型、出处、附件、试跑及普通文件 DTO；不只看 Badge。病历既有读取限制和表格/图中文字具体风险不能被白名单剥掉。
6. 检查启动 DDL 幂等与锁策略、追加式资产存储、资料库 read-only 交互；将实际缺陷、环境阻塞、尚未执行的原件验收分开报告。

## 四样本本机验收步骤（待执行）

以下在单独批准的本机验收库或一次性测试库执行。当前任务禁止写正式库，所以本次未执行这些步骤。不要把生产库切换/部署夹带进验收。

1. 准备四份原 PDF 的副本及可回收的知识文档，使用所有者管理员登录，记录每份原文件 SHA、当前 parse/projection；先验证管理员非所有者和普通可读账号无任何写按钮、写接口 403，但可读痕迹。
2. **M32（三栏）**：资料详情 → 查看系统识别的内容 → 原文内容 → 对照原图补录这一页；按真实阅读序列在 A/B 间补一行，检查 after A + next B；再段内插句。框只作原件定位，不猜栏间顺序。保存后 pending，逐条确认后 confirmed，应用后先 applying，再检查 active pair、检索正文与后文顺序；原 PDF SHA 不变。
3. **M36（旋转，第 5 页）**：核对服务端整页图保持 PDF 自身方向；显示转 90°后框选，缩放/平移，切页再返回；提交框应逆变换回整页 PNG。未知旧框应不画。确认后从痕迹详情打开同一冻结图，比较框与原字是否一致。
4. **M25（拆标题）**：选前段标题后缀，再选紧邻后段标题前缀，预览合成；核对两个精确 region、剩余正文和一处计数。应用后检查标题和后文归属，在下一标题处停止。尝试跨表格合成应被拒绝。另以一份非说明书指南合成编号标题，复核相同章节边界；自动专项仅为代码证据。
5. **M24（错字）**：选择原错字最小范围，按原图改数字/单位或“不/禁/慎”，检查差异、勾选、确认、应用；再次编辑后旧勾选和旧确认不可复用。输入超过 80/256 字及大框，分别验证软提示和硬拦截；同页拆条仍受 20% 并集限制。
6. 每份应用后检查资料库文字标记、开关、详情、拟稿/确认/代核/生效记录；原 PDF 旁栏只对本页给痕迹。另开资料问答、技能出处、附件和试跑对照，检查网络没有 trace 请求，响应/模型输入没有 draft、receipt、确认人、授权人、图哈希或“代核”；普通正文均为中性提示。
7. M24 先新增不相交改动再“撤销这处”，确认反向草稿应写“将恢复旧识别内容，可能包含原错字”，必须重新确认应用；原项 superseded、旧 OCR 风险恢复。重叠修改或后续附入内容应返回依赖冲突，不误删。
8. 版本列表检查每版 delta/累计补录及表格/流程图修复。先补录再修表格，原补录仍 active；回退预览必须列全部 removed/restored。理由空白或 preview_hash 过期不能执行。回退后新查询读旧版、历史回答保持原冻结版。
9. 对三种重解析入口验证缺 ack、旧 ack、错 intent 均 409；有效 ack 排队后再改变当前版，激活应拒绝。普通内容发布预检、实际构建和既有缓存包下载均列出所有含有效补录的依赖文档并 409。
10. 仅对一次性样本验证脚本：未加 --execute 不访问库；API 导入 pending；已有会话授权后生成服务器复核包，外部复核逐项产出 decision，再调用 confirm-proxy；伪造授权/图哈希/修订均失败。按文档 apply，未确认不带入。该步骤不等于授权处理 58 份。

NOT READY：代码与自动检查已交付；阶段提交受 git 权限阻塞，真实浏览器和四份原件验收未完成，原生 PDF iframe 内精确叠框未实现。

## 第二轮返工

范围：处理 `review-round1.md` 的 A1–A14、B1–B3、C1–C8、D。完成条件是修复单对应行为可复现验证，相关及受影响测试、后端全量与 main 对比、前端类型检查/相关测试/构建有真实结果。没有导入或应用真实草稿，没有提交、推送、部署或访问正式库写数据。

### D：先整理，再改行为

先保存 `/tmp/textsupp-round2/before-d/`，格式与拆分完成后保存 `after-d/`，再处理 A/B/C。新增 Python 文件、脚本和三个补录测试按 Black 120 列整理；既有 Python 改动位置按邻近风格整理。34 个 Python 文件在两个 D 快照间 AST 完全相同。新增前端按 Prettier 100 列整理，编辑器拆出 `TextSupplementForm.tsx` 和原图生命周期/哈希校验 hook；既有接线位置整理格式。

D 前后各跑补录三个模块及 `source_qa_figure_text`：**73/73 通过**（1.468s / 1.849s）；前端 positions 13 个断言、原有 Editor DOM 场景及 `tsc --noEmit` 均通过。最终生产构建另发现并移除了拆分遗留的重复 `use client` 表达式；最终构建结果见下表。D 的测试与 AST 证据不冒充真实浏览器验收。

### A / B：行为修复与测试

下表的 `contract`、`service` 分别指 `backend/app/services/text_supplement_contract.py`、`text_supplement_service.py`；补录测试分别在 `backend/tests/unit/test_text_supplement.py`、`test_text_supplement_service.py`、`test_text_supplement_pg.py`。

| 项 | 处理和文件 | 实际验证 |
| --- | --- | --- |
| A1 | `api/v1/text_supplements.py` 的 preflight 改为读权限；有效补录的重解析仍由 `guard_reparse` 检查确认和所有者管理员身份 | `test_non_owner_admin_preflight_uses_read_permission_without_supplements`：真实 HTTP 200、write=False，无补录 guard 不查写入身份 |
| A2 | contract 重排只收本页新增块；跨页表格不再把其他页的插入块重新编号 | `test_cross_page_table_does_not_reassign_inserted_block_page_order`：before/after 两种锚点、第 1 页多个块、两页序号和 order_index |
| A3 | `document_source_public_view.py` 白名单补回 `figure_text` | `test_compact_payload_retains_figure_window_capability`：经 `compact_payload` 保留 complete_node/window/window_count |
| A4 | `source_qa_contract.py` 从共用 `recognition_view` 推导混合块原 OCR issue_codes | `test_mixed_source_notice_matches_public_recognition_and_neutral_note`：v3 source_proof 没有顶层 issue_codes，原 PDF 风险仍在两个出口 |
| A5 | `tool_runtime/kb_delivery.py` 使用同一个中性 `FIGURE_NOTICE`，保留连线/路径能力边界 | `test_tool_figure_notice_is_the_same_neutral_boundary`；图文证据 17 个测试及 `test_skill_figure_text` 通过（该模块旧提示断言已按 A5 更新） |
| A6 | `DiagnosticSupplementTrace.tsx` 变为纯渲染，provider 按文档/版本一次取数；`KbPreviewDrawer.tsx` 接 provider；service.trace 的 page_no=0 返回全文痕迹，未触及补录的资料不加载 IR；失败显示提示 | 后端 `test_trace_for_untouched_document_does_not_read_ir`；DOM 20 条诊断的徽章+正文共用 1 次 trace，另测错误提示 |
| A7 | service 统一隔离无 active run / IR 产物不可读，返回 unavailable 摘要；全库组保留不可用提示；`api/v1/library.py` 共用该结果；Queue 显示不可用资料 | `test_unreadable_ir_is_isolated_for_document_and_library`：三种读取异常及一坏一好文档；正常文档和计数保留 |
| A8 | contract/service 撤销前检查目标分段之间的后续操作；不能再仅凭两半拼接等于原文字通过 | `test_inverse_rejects_later_insert_enclosed_by_original_segments`：中间插 B 后撤 A 返回 409 并列出 B；原不相交撤销测试保留 |
| A9 | `document_ingest_request_service.py` 在创建 ensure/migration/reparse 请求及写指针前门禁；保留 IR 的 projection_repair 不拦。`kb_service.py` 自动恢复先跳过有效补录，显式重解析竞争异常恢复此前状态；`scripts/ops/refresh_stale_documents.py` 按份返回 skipped 并继续。`content_deployment_service.py` 已有 ensure 共用此创建门禁，既有捕获会报告失败，不会启动 OCR，不新增旁路 | 新增请求写入前门禁、恢复无状态修改、竞争恢复、批处理继续四项测试；既有 projection_repair 与 affected 模块测试通过。重复恢复只会跳过，不创建新解析或反复 OCR |
| A10 | service.retry 检查 active 模式并返回 409；can_retry 同时受 apply_enabled 限制 | `test_retry_disabled_mode_returns_conflict_without_enqueue` |
| A11 | contract 的单条硬限校验在 save_draft 写账本前执行；软限可存草稿，累计数/页并集仍在确认及应用检查；删除 check_limits 的 pending 参数，仅检查实际有效操作，逆操作不计新增项 | PG `test_draft_save_rejects_single_hard_limits_before_insert`：257 字/25% 框均拒绝且 0 行入账，81 字仍可保存；既有累计/逆操作测试通过 |
| A12 | service.list_document 按稳定 draft_id 排序，游标与排序一致 | PG `test_draft_pagination_is_stable_after_editing_earlier_item`：编辑前页后，后页不漏不重 |
| A13 | contract 的 inside 锚点绑定前后各 12 码点的 SHA-256；`positions.ts` 与 Editor 用 Unicode 码点换算并生成相同哈希 | `test_inside_context_hash_binds_codepoint_offset` 拒绝偏移/上下文变化；DOM 在“原文😀”后选 UTF-16=4，发送码点 offset=3，核对真实哈希；positions 非 BMP 往返断言 |
| A14 | service.confirm_proxy 对已有 human 凭据的 reject/pending 返回 409，confirm 幂等返回原人工凭据 | PG `test_proxy_reject_cannot_replace_human_confirmation`：人工确认仍为 confirmed，0 条 reject 事件 |
| B1 | contract 接受同页完整 IR 序列中相邻的两片任意顺序；片段须触及块边界，标题放在 IR 较早片的位置，后接其剩余正文，另一块只删选中残片；Editor 支持按标题先后选择两片，IR 前后不限 | `test_m25_reversed_real_heading_fragments_preserve_both_remaining_bodies` 使用真实草稿 ranges 与完整 IR，核对原哈希、标题位置、两块剩余正文；旧跨表格拒绝及最大两片输入 schema 保留 |
| B2 | contract 支持 before 任一正文单元并校验 prev 单元/哈希；同隙 before/after 两套表示不能混用。Editor 两侧＋都可选，新增【】标题提示章节归属 | `test_m32_real_before_anchor_section_contains_only_new_line`：真实 M32 草稿改锚到 before 注意事项，实际 annotation 的禁忌章节只含新行；双侧哈希/同隙冲突单测及 DOM before 锚点测试 |
| B3 | 保持表格标题/表格内容 Later，不开放正文编辑；contract 对该目标显式 422 `supplement_table_repair_required`；编辑器只读单元显示“表格标题和表格内容请用表格修复” | `test_table_caption_is_explicitly_rejected`，DOM 核对明确提示 |

B1/B2 读取的是主仓只读草稿及其 `source_artifact` 指向的 `tasks/kb-chunking-direction-2026-11-04/verify-manual-list/artifacts/<doc_id>.json` 中的 `document_ir.json`。没有在正文补录任务目录发现另一套 artifact，因此沿草稿中的真实指针取数。可复跑的完整 IR/原草稿副本在 `backend/tests/fixtures/text_supplement/`，来源路径和 SHA-256 见 `provenance.json`；没有改动主仓原件，也没有把离线截图当确认凭据。

### C：界面修复与核实

| 项 | 处理和文件 | 实际验证 |
| --- | --- | --- |
| C1 | `LibrarySupplements.tsx` 菜单传 correct/gap 两种意图；Editor 前者预选段落并打开改字表单，后者突出本段前后空隙。菜单采用相邻 FileDetailPanel 同样的 modal=false，避免菜单和编辑抽屉同时争抢焦点 | DOM 实际点击两个菜单，分别检查改字表单及空隙高亮；另测直接带 intent 打开 |
| C2 | `TextSupplementAttention` 与 `FileDetailPanel.tsx` 共用一个“需要注意”区域，逐页显示“第 N 页 · 正文补录 N 处待确认”，点击定位；取全分页后计算页计数 | DOM 点击页条目并核对编辑器页码；资料库相关测试全部通过 |
| C3 | Editor 读取既有 document identity 显示被替代警告和去新版链接；显示正在生效 N 处及等待说明；原件缺失专用文案；HTTP 403 使用指定红框文案 | DOM 验证替代链接、applying 提示、原件缺失、保存 403；应用按钮仍受 applying 门禁 |
| C4 | `TextSupplementShared.tsx` 按 reason_code=replace_file 额外显示“应换文件”及换文件帮助，状态仍为 rejected；清单/卡片复用 | DOM 核对拒绝状态、应换文件和帮助按钮 |
| C5 | service 批量解析拟稿账号的人名/用户名，list/history/trace 输出显示名；Shared/Editor/Queue 不再回退到 user_id；确认行继续使用已有冻结账号快照 | PG `test_drafter_names_are_available_on_list_and_history`；DOM 显示王药师且页面不含 opaque user_id |
| C6 | Editor 的 applying 轮询只拉清单/摘要，活动 pair 改变才重载编辑数据；原图 hook 按 render_id/hash 保持稳定；真正改稿/确认仍使勾选失效 | DOM 手动触发轮询，勾选保留，image/editor 请求次数均不增加；原确认和改稿失效测试通过 |
| C7 | `LibraryPageSupplementPanel` 重置旧页状态并捕获清单/trace 错误，区分 403 和一般失败 | DOM 分别模拟 403/500，均显示明确提示；诊断 provider 失败也有提示 |
| C8 | **审核判断有误，不按“没有改动”改写事实，也未为 C8 新增生产行为。** 本轮开始前的快照相对 HEAD，`FileMaintenanceDrawer.tsx` 已删除旧两套局部 AlertDialog，改为 onReprocess/onMineruRebuild 按钮回调；`FileDetailPanel.tsx` 的 handleReprocess/handleMineruRebuild 做 preflight，统一 ReparseGuardDialog 再调用实际接口。因此上轮“前端接线”文件清单有事实依据；精确说法是“维护抽屉委派给父组件统一门禁”，不是抽屉内另写门禁 | 初始快照 `/tmp/textsupp-round2/before-d/frontend/src/components/library/FileMaintenanceDrawer.tsx` 与 HEAD 的 diff；当前两个按钮和父回调/guard 均可逐行核对。该文件本轮 D 只整理格式；资料库相关 DOM 测试通过 |

### 本轮实际验证结果

日志目录：`/tmp/textsupp-round2/`。后端全部使用项目 test_env：只允许回环 `*_test` 库，独立 Redis、临时存储；本轮保留隔离报告。没有读取 `.env`、`backend/.env` 或密钥，没有 SSH/SCP。所有数据库测试串行，未同时跑两套后端测试。

| 检查 | 真实结果 |
| --- | --- |
| D 前/后 | 后端各 73 tests OK；34 份 Python AST 一致；前端原有两个补录测试及 tsc 通过 |
| 补录三个模块 + source_qa_figure_text | 早期 **95 tests，1.361s，OK**；最终补录三模块 78 + source_qa_figure_text 17 + skill_figure_text 1 = **96 tests 全部通过**，包含在下行 233 tests 中 |
| 受影响模块 | 早期 17 modules / 221 tests 通过；最终 **19 modules，233 tests，6.477s，OK，skipped=2**，包含启动 DDL 和旧提示断言修复；详见 `round2-verification-results.json` |
| 后端全量 | **15,290 tests，1517.386s，failures=6，errors=1，skipped=106**。不能宣称全量通过；分类及闭环证据见下文 |
| main 基线 | main=`18d12675c8523ad98c7532b1c78ab5719702a576`；本分支 HEAD=`f58754e072512c7bfa171d846b3cb06f126128ee`；独立库串行对照 **18 modules，185 tests，10.540s，failures=3，errors=0，skipped=2**，精确复现两条标签 subtest 和一条 chat reference 失败 |
| 前端类型/补录测试 | tsc exit 0；positions 13 个断言；Editor DOM 15 组交互场景；evidence-recognition 通过；最终日志以本轮 JSON 为准 |
| 前端受影响测试 | `npm run test:library-document-knowledge` **15 个脚本入口全部执行，exit 0**，完整日志保留 |
| 前端构建 | 最终源码 `npm run build` exit 0；静态/动态路由完成。曾出现的重复 client directive 编译错误已修正并复跑 |
| 差异检查 | `git diff --check` 通过；没有尝试 git add/commit，也没有绕过共享 .git 权限 |

全量失败分类：

1. **三条 main 已复现失败**：`CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` 的两个 subtest（expected label_catalog_identity_incomplete，actual label_unconfirmed），以及 `TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`（kb_scope 多 file_ids）。后者也在 known-failures.txt；本轮不改这些无关行为。
2. **一条旧提示断言**：`SkillFigureTextTests.test_skill_search_opts_in_and_marks_only_figure_text` 仍期待旧 FIGURE_TEXT_NOTICE。按 A5 改用中性 FIGURE_NOTICE，并继续检查无“未人工核对”、有“不包含图中连线或路径”、提示不进入可引用正文。最终模块通过。
3. **共享测试库的 DDL 干扰：2 failures + 1 error**。全量中为 busy_owner advisory-lock timeout、repeat_startup catalog 变化、target_schema 锁告警；同一个共享库 main 单跑也有 2 failures + 1 error。catalog 差异涉及其他 `m12_*` schema，说明该全库快照受其他测试对象变化影响。随后改用唯一临时库 `pharmacy_review_textsupp_round2_test`，当前分支 DDL 单跑 **11/11 通过**（1.319s）；main 最终 185 tests 中 DDL **11/11 通过**；当前最终 233 tests 中又通过 **11/11**。没有为此修改共用 DDL 或删除共享库数据。

main 来自只读 `git archive` 副本，没有 .git；基线为内容发布测试显式配置 `YXDP2_GIT_COMMIT=18d12675...`（与归档 SHA 一致）。首次未配置时的 4 个 target_git_commit_required 基线准备错误单独保留在 JSON，不计为产品回归。全部后端运行串行。

**快照边界：** 全量启动后没有再改后端生产代码，只增强了真实草稿的公共输入/跨页/最多两片断言，并修正技能图文的旧提示测试。最终 233 tests 覆盖最终测试文件；没有把它冒充第二次全量通过。46 个改动生产文件的收尾 SHA-256、逐模块真实数量、失败列表、命令和所有日志路径见 [round2-verification-results.json](round2-verification-results.json)。

### 未处理与边界

- C8 按证据保留上轮文件清单，补充准确职责说明；没有为错误审核结论制造无用改动。
- 表格标题编辑仍为 B3 已定 Later，仅明确拒绝并分流。没有新增表格编辑能力或改变全局模型/部署策略。
- 本轮没有执行正式资料的导入/确认/应用、真实 worker 和四原件浏览器验收；真实 M25/M32 证据证明的是离线契约及 annotation，不冒充真实应用成功。上轮原生 PDF iframe 不能精确叠框的限制仍在。
- 交由 Claude 审核及代提交；共享 .git 没有写入。本轮修复单及要求的自动验证已完成，未尝试提交。

READY

## 第三轮返工

2026-11-05，`feat/text-supplement`，HEAD 仍为 `f58754e072512c7bfa171d846b3cb06f126128ee`，未提交。依据 `acceptance-local.md` 的 D1–D6、§4 和 §5 修复。已阅读验收截图，M36 原件及隔离验收库只读取证；没有启动或停止主栈，没有调用模型、SSH/SCP，没有向任何数据库写入本轮数据。

### D1：Python / Node 复算一致

选择**共享规则文件**，没有取消 Node 复算，也没有复制两份提示常量。新增 `backend/app/contracts/agent-runtime/v1/recognition-view.json`，Python `document_source_public_view.py` 与 Node `joined-reading-view.ts` 同读字段白名单、中性正文/图文提示、病历识别字段和原 OCR 风险规则。两端仅解释规则；共享夹具约束解释器行为，避免规则各自维护。Node 仍拒绝丢字、篡改识别提示、节点信息或组织边界的视图。

`backend/tests/fixtures/text_supplement/review-view.json` 同时由 Python 测试和 Node 测试读取，覆盖**普通块、整段补录、混合块、图中文字**。Python 用实际 `model_evidence_unit_view()` 重算夹具；Node 用实际 `validateJoinedReadingUnits()` 验证并拒绝篡改。旧图文夹具同步为 Python 当前输出。`agent-runtime/dist/` 已由 `npm run build` 重编译，包含源码和新增测试对应的 JS、声明、source map。

验证：共享夹具 4 案、图文及章节复算合计 9 tests 通过；最终包含在 Node 非数据库测试 **230/230** 中。Python 对共享夹具的核对包含在下文 **221 tests** 中。

### §5：凭据出库边界

修改 `text_supplement_contract.py`、`text_supplement_service.py`、`document_evidence_status_service.py`、`document_retrieval_projection_service.py`：

- 新段落的 `text_supplement_segments` 只保存 `receipt_hash`；完整确认、拟稿、账号、授权、原图 render 和草稿记录留在补录账本及其冻结 manifest。资料库 trace / 版本记录从该账本取详情。
- 检索 `source_boundary_receipt` 采用白名单：正文/范围与原件绑定、原 OCR 风险、不可逆的 `receipt_hash` / `repair_ref`。不携带 `draft_id`、`render_id`、确认人、显示名、账号或授权详情。原 OCR 来源也只投影核验需要的哈希、状态、quality issues，避免嵌套旧块带出私有信息。
- Host `block_snapshot()` 对旧式完整凭据也做同一投影，再生成运行时 evidence；新检索投影验证比较同一最小证明。新旧原始来源及账本确认仍须通过原有验证，不靠丢掉校验换隐私。
- 已签名历史 publication 仍按原证明只读验证；没有重写旧 IR / publication 的签名。模型与公开出处继续使用白名单视图，保留图文、表格和原 OCR 的具体风险。

测试：`test_text_supplement_round3.py` 真实构建并验证 projection，核对段落分段、投影、Host evidence、模型视图均不带私有凭据；篡改引用哈希被拒绝。另直接经过聊天 `_public_units`、Source QA `compact_source`、技能 `search_skill_kb` 三个出口检查私有字段缺席，覆盖旧凭据读时投影。相关识别、技能、资料问答测试均通过。

**历史数据尚未迁移：** 只读查询确认，现有 `pharmacy_review_textsupp_accept` 仍有 **10 条 retrieval_chunks** 含旧完整确认凭据，**1 条 agent_runtime.agent_entries** 含旧补录确认凭据。新代码不会自动改写历史投影和会话；本轮未直接修改这些记录。已有投影需按正式重建/激活链路替换，旧会话需执行符合会话存储契约的脱敏或清理；不能将此处记为历史隐私数据已经清除。

### D3：编号框坐标

`text_supplement_contract.page_image_bbox()` 与 `units_for_page()` 校验 PDF 字节身份、整页 PNG 尺寸、render spec 和旋转。已知页图坐标保持恒等；MinerU 的零旋转页在上述证据一致时映射到页图。真实 `/Rotate=90/180/270` 的页面，在源坐标尺寸明确且与未旋转页尺寸一致时，按四角旋转后取包围矩形；缺少源框架证明或尺寸/文件哈希不一致时仍返回 unknown。

`text_supplement_service.render_page()` 冻结未旋转尺寸及文件哈希，editor 据此生成可画的框。**M36 第 5 页原件是 842×595、PDF rotation=0，文字本身侧转**，所以框应恒等映射，前端显示旋转另算，不能再套一次 PDF 旋转。真实 M36 原始 IR 已作为回归夹具保存，附来源哈希记录。

测试覆盖竖页、M36 横向侧字页、三个真实 PDF rotation 变换、缺元数据、错尺寸、错 PDF 哈希。非零旋转且无可证明源框架的旧数据继续 unknown，这是安全拒绝，不画猜测框。

### D2：嵌套焦点陷阱

`frontend/package.json` 增加固定 `@radix-ui/react-focus-scope=1.1.7` 及 override，lockfile 去掉 dialog/menu/popover/select 下的多份 focus-scope。`npm ls` 确认这些入口均复用唯一实例。没有加入阻止正常外部交互的事件补丁。

初始 `frontend/node_modules` 是指向主仓的软链接；为避免改主仓依赖，仅移除本工作区链接，在本工作区 `npm ci` 安装独立依赖。没有修改主仓 node_modules。

DOM 回归实际嵌套 Sheet → 菜单 / 详情 Popover，调用菜单项及详情按钮的 `focus()`，等待焦点事件处理后检查浮层仍存在、`activeElement` 仍是浮层内元素。两条均通过；不将 DOM 测试冒充真人鼠标复验。

### D4 / D5

| 项 | 修改 | 回归 |
| --- | --- | --- |
| D4 before 顺序 | `TextSupplementForm.tsx` 分别计算 before 的 prev 末尾、新内容、锚点开头，显示为三行 | DOM 直接核对三行文本；另以已有 before-B 草稿验证表单落在 A/B 的实际空隙，预览不颠倒 |
| D5 段内标题 | `text_supplement_contract.py` 在插入内容以【】标题起头时建立独立正文单元，保留前后原文；结构拆分使用可恢复原块的逆操作 | 真实 M36 第 5 页 IR，在“雌性和雌性(1)”处插入“【贮藏】密闭保存。【包装】”，实际 annotation 同时包含贮藏、包装；全文字符顺序核对通过，撤销恢复原块及原文字 |

### D6：九项逐条

| 项 | 文件 / 行为 | 测试 |
| --- | --- | --- |
| 1 时间 | `local-time.ts` 新增 `shortLocalTime`，复用原本地时间工具；Shared、Queue、Editor、Versions 统一 `11-05 10:12` | DOM 检查详情、确认、版本短时间，页面不含原 ISO 时间 |
| 2 显示名 / 撤销摘要 | service `actor_name()` 从账号表取显示名；版本、修复与退回记录不回退到 user_id；撤销摘要读取 inverse_preview 的原内容 | Python 显示名和缺账号测试；既有版本测试改为核对显示名；DOM 检查确认人标题与撤销内容 |
| 3 拟稿来源 | `DraftSource`、详情分别显示真实显示名；按 import_key 区分手工 / 批量导入；draft_source_note 不再充当人名 | DOM 分别验证手工、导入、反向草稿说明不出现在人名位置 |
| 4 应用确认框 | `supplementSummary()` 统一“原 → 新”；撤销显示被撤销内容，版本记录同用该摘要 | DOM 打开真实应用确认框，同时核对更正与撤销两行 |
| 5 两片标题引导 | Editor 用中性两步提示，合成成功清空；不再写入 error / 刷新条 | DOM 两次选区合成，检查中性提示出现并消失 |
| 6 抽屉刷新 | 激活轮询发现 active pair 变化后通知 LibrarySupplements，父抽屉刷新原文与章节 | DOM 模拟 pair 变化，核对 onChanged 触发；同版轮询保留勾选、不重载原图的旧测试仍通过 |
| 7 图形 / 编号 | 图形仅显示“图形”；左右统一按完整单元列表的稳定序号显示，隐藏页眉时不重编号 | DOM 加入同 page_order_index 的表格、图形，检查显示为不同序号，且不出现 images 路径 |
| 8 整段预选 | 预选仅定位。前后端按 Unicode 字符的实际编辑距离计数，计数在硬上限外封顶；保存收窄未变化的前后文，未改文字保留原来源 | 301 字仅改 1 字计为 1，远隔两处修改计为 2；无修改不触发软限；Python 保存范围与应用结果、前端计数均核对 |
| 9 重新提交 | 保留 operation_kind、有效 anchor/ranges/位置；哈希不再匹配时保留内容与类型，明确要求重选；选新空隙不丢已填内容 | DOM 分别验证有效位置保留、失效提示、类型和保存 payload；旧 before-B 草稿仍能在新段间空隙编辑 |

### §4：设计差异

- Editor：表单内嵌在所选段间空隙 / 段内位置；每个物理空隙一个“＋”，打开后选“在这里补一段”，页首 before、其他空隙 after；兼容既有 before-B 草稿映射到同一空隙。三行预览为灰 / 绿 / 灰。DOM 检查实际父子位置及前后文。
- `DocumentParsedContentDrawer.tsx`、`LibrarySupplements.tsx`：原文“⋯”移至正文右侧；黄框“部分内容需核对”逐页列出待确认数，清单取完分页后计数。DOM 覆盖提示及菜单；既有解析抽屉回归通过。
- `LibraryManagementMenu.tsx`：数字为橙色角标，补充“仅管理员可见；数字=你有权确认的条数”。DOM 打开菜单核对角标和说明。
- Queue：`sm:max-w-[840px]` 覆盖原组件的 sm 默认宽度；页码 / 类型 / 内容 / 状态分列；“只看我的”默认不勾；“打开核对”在组标题右侧。DOM 检查这些结构与请求参数。
- Shared：整段补录徽章改为“已补录”；段内仍为“含补录”，更正为“含更正”。嵌套 Popover DOM 场景使用整段徽章验证。
- Versions：每行直接显示可用的“退回到这个版本”；标题使用“11-05 10:40 补录 N 处（显示名确认）”；退回框补“表格修复：无/有”，退回按钮为红色。DOM 验证无需展开、标题、表格行、按钮样式及空理由门禁。
- 草稿卡片：显示段落前 / 后 / 段内位置；旧字红删、新字绿增，撤销保留前后对照。Editor DOM 与应用确认框场景覆盖。

### 实际验证与上轮对比

详见 [round3-verification-results.json](round3-verification-results.json)。完整日志在 `/tmp/textsupp-round3/`。

| 检查 | 实际结果 |
| --- | --- |
| 补录及受影响后端离线模块 | **15 modules / 221 tests，0.727s，OK**；其中本轮回归文件 9 tests。包含补录 contract/service、模型视图、识别状态、结构修复、真实 IR、Source QA、技能、canonical 激活/投影、投影构建器 |
| Python → Node 共享复算 | 4 类共享夹具，连同图文和章节复算 9 tests 通过，包含在下行 |
| agent-runtime | dist 重新构建成功；**23 个非数据库测试入口 / 230 tests / 230 pass / 0 fail**。另有 15 个入口依赖测试 DSN 或 PostgreSQL，未执行；没有把这一行称为完整 npm test 通过 |
| 前端类型 | `tsc --noEmit` exit 0 |
| 补录前端 | positions **13 + 4 = 17 个断言**；Editor DOM 原有交互 + **11 组本轮回归**通过；evidence-recognition 通过 |
| 前端受影响模块 | library **15 个入口**、document-grounded-chat **6 个入口**、chat-pi-runtime **5 个入口**，均 exit 0 |
| 前端构建 | 最终 `npm run build` exit 0，37.902s；没有启动服务器 |
| 差异检查 | `git diff --check` 通过；未 git add / commit / push |

离线执行使用 [round3-offline-tests.py](round3-offline-tests.py)：复用仓库测试隔离默认值，但跳过数据库初始化，并对 **所有 psycopg 连接强制拒绝**。这不是 PostgreSQL 测试替代品。Node 的 JSON review 桥接测试首次因先导入生产模块再初始化 test_env，缓存了正式库默认配置；测试门禁在连接前拒绝 `pharmacy_review`，未执行正式库 SQL。其后使用同样禁止数据库的 Python 子进程入口，23 个 Node 测试入口全部通过。首次环境门禁失败日志保留为 `runtime-offline.log`。

**所要求的后端全量尚未执行。** 用户限制“不要碰隔离验收库以外的数据库写数据”，而 `backend/tests/support/test_env.py` 和 `agent-runtime/src/test/postgres-test-utils.ts` 强制要求 `*_test` 数据库；已保留的 `pharmacy_review_textsupp_accept` 名称不符合测试门禁。本轮已提出使用唯一 `pharmacy_review_textsupp_round3_test` 的授权请求，尚未收到答复。没有绕过门禁把测试写入验收库或正式库。

与第二轮全量分类的对比边界：

| 第二轮类别 | 本轮已证明 / 未证明 |
| --- | --- |
| 3 条 main 已复现失败（标签两个 subtest、chat reference 一条） | 全量及对应 PG 基线未跑，不能声称本轮仍只有这 3 条或已消失 |
| 技能图文旧提示断言 | `test_skill_figure_text` 当前通过，包含在 221 tests 中 |
| DDL 干扰 2 failures + 1 error | 本轮未跑数据库及 DDL 测试，未重新归类 |
| 本轮新增回归 | 221 个离线后端及 230 个非数据库 Node 测试没有失败；不能外推为后端全量无新增失败 |

### 未处理项与收尾状态

**Now，仍需完成：** 获得专用测试库授权后，串行执行补录 PG / 受影响集成模块、后端全量并对照上轮失败分类，再执行完整 agent-runtime 测试；现有验收库 10 条旧凭据切片和 1 条历史会话的迁移 / 脱敏也未执行。不能凭新代码通过夹具测试声称历史存储已变干净。

真实浏览器的四样本问答、出处网络及真人鼠标复验未在本轮重跑；本轮证据是实际源码、真实 M36 IR / 原件元数据、只读库计数、DOM、离线模块及构建。非零 PDF 旋转但缺源框架证明的旧框仍安全返回 unknown。没有加入新服务、全局模型/部署策略或新补录能力；没有提交。

NOT READY

## 第四轮（收口）

2026-11-05，`feat/text-supplement`，未提交。以 alignment 最后一条用户决定和本轮硬要求为准：补录来源证明只留在内部 IR / 补录账本，新切片、运行时 / Host evidence 和模型视图不再携带补录字段、专属枚举或替代账本编号。没有处理验收库历史数据。

### 处理与文件

- `text_supplement_contract.py`、`document_retrieval_projection_service.py`：普通 source-bound OCR 正文与补录正文共用位置 / 文字凭据白名单，均输出普通 `mineru_source_bound/v1` 结构；解析器 item 身份和补录分段证明留在 IR。检索不再带 `segments`、`receipt_hash`、`repair_ref`、确认 / 拟稿 / 原图 / 人员信息。补录新块使用普通 `dblock_` 块身份，由文字及位置生成，既不是补录编号，也不替代账本凭据。bbox 统一数值类型，locator 使用普通定位形式。混合块原 OCR 的 quality issues 和原生定位不确定原因进入普通 `issue_codes`，不丢风险，也不输出补录标记。
- `document_evidence_status_service.py`、`document_source_reading_service.py`：新 Host 快照统一普通正文 v2；不再生产补录 v3 / `source_proof`。新模型视图由同一普通快照生成。历史签名 publication 的只读验证没有改写旧记录。
- `document_retrieval_gateway.py`、`text_supplement_service.py`：服务端按文档账本发现受影响资料，不能靠切片自报是否补录。对确切 parse / projection 加载数据库固定、文件哈希验证的 IR 与投影，逐块核对内部来源分段，再对照草稿修订和确认事件；按 block / 字符范围 / 原文 / 内容哈希核对实际交付片段。证明不挂回 candidate。既有 ACL、活动版本、交付引用核对、tokens、Host 冻结和投影三方比较继续生效。
- `canonical_ingest_service.py`、投影构建器：现有 chunk policy 增加通用 `body_source_policy=position_bound_body/v1` 并参与投影身份计算，防止字段变化在同一 IR 重建时撞上旧产物身份；它不进入 source_ref、evidence 或模型视图。`chat_evidence_display_service.py` 按对应投影策略核对原件定位，旧普通投影仍按原形状验证。
- `test_text_supplement_round4.py` 新增本轮回归；更新 `test_text_supplement_round3.py`、`test_text_supplement.py`、`test_document_rag_vnext_builders.py` 的旧形状 / 编号 / 身份断言。共享 `review-view.json` 和 Node `text-supplement-review-view.test.ts` 同步为普通正文快照，Node 增加三类正文结构一致断言。

### 验证边界

同一文档同时构建普通正文、整段补录和混合块，逐层比较 source_ref、Host 快照和模型视图的键集合 / 结构 / 值类型，并检查补录字段缺席。PG 回归使用真实 SQL、固定 IR / 投影 artifact 及实际 Gateway 核对入口；篡改正文及其哈希、字符范围、版本、删除 receipt、伪造 unit kind 均拒绝；账本确认变化也拒绝。真实 Host registry、kb_citation_audit 和 evidence tokens 继续接受已交付正文、拒绝假页码 / 假引文。资料库 trace 从 IR / 账本仍返回两处补录的块及字符范围，切片不提供补录标记。

资料库原文 / 切片诊断 / 结构痕迹仍沿既有资料库 trace 接口按精确版本和位置查账本。本轮不重跑真实浏览器四样本，不宣称验收库历史切片 / 会话已清理；用户已明确由 Claude 新建验收库复测。

### 实际测试结果与全量分类

唯一数据库为 `pharmacy_review_textsupp_round4_test`。后端全量 → main 对照 → agent-runtime 完整测试依次执行，没有两套数据库测试并行。Python 隔离连接日志的数据库集合均只有这个库；Node 显式绑定同库并通过 `*_test` 门禁。未读取本机 `.env` / 正式 secrets，未 SSH/SCP，未启停本机主栈，未写 `pharmacy_review` 或 `pharmacy_review_textsupp_accept`，未提交。

完整结果、命令、失败名称、源码 SHA-256 和日志路径见 [round4-verification-results.json](round4-verification-results.json)，日志目录 `/tmp/textsupp-round4/`。

| 检查 | 真实结果 |
| --- | --- |
| 最终相关后端集 | **15 modules / 327 tests，2.125s，全部通过**；包含补录 PG、Gateway、citation audit、Host 识别、Source QA / 技能图文、投影构建 / 三方比较及 canonical ingest |
| 第四轮新增回归 | **9 tests，全部通过**，也在最终全量中逐条通过；其中 5 个 PG 测试入口使用真实 SQL 和哈希固定的 IR / 投影产物 |
| 后端标准全量 | **15,308 tests，971.780s，failures=3，errors=0，skipped=106**；这是完整标准 `python -m unittest discover -s backend/tests -p 'test_*.py' -v` 结果，不能称全量零失败 |
| 当前 main 独立对照 | 固定 `8a9a0b57dd15a175b899b81723a5692380f7803b` 的只读 archive，在同一专用库串行执行；**13 tests，failures=3，errors=0，skipped=0**，精确复现相同三条；DDL **11/11 通过** |
| 本分支启动 DDL | 在完整全量中 **11/11 通过**，第二轮的 2 failures + 1 error 未重现 |
| agent-runtime | `npm run build` exit 0，dist 已重编；DSN 门禁通过后 `node --test --test-concurrency=1` 执行所有 **38 个入口 / 322 tests / 322 pass / 0 fail / 0 skipped**，Node 汇总 42.129s，含全部 PG 模块 |
| 前端类型 / 补录 | `tsc --noEmit` exit 0；positions **17 个断言**通过；Editor DOM 原有交互及第三轮 **11 组回归**通过；evidence-recognition 通过 |
| 前端相关模块 | library **15 个入口**、document-grounded-chat **6 个入口**、chat-pi-runtime **5 个入口**全部 exit 0 |
| 前端构建 | `npm run build` exit 0，40.204s；未启动服务器 |
| 差异与快照 | `git diff --check` 通过。最终后端全量开始后，后端 / 前端 / Node 源码和夹具 SHA-256 均未变化；Node 随后按要求更新 dist 生成物 |

与第二轮全量逐类比较：

| 第二轮类别 | 第四轮结论 |
| --- | --- |
| 标签目录两个 subtest：expected `label_catalog_identity_incomplete`，actual `label_unconfirmed` | 本分支完整全量仍为这 2 条；当前 main 独立复现同样 2 条，归为既有基线 |
| chat reference：`kb_scope` 多出 `file_ids` | 本分支完整全量仍为这 1 条；当前 main 独立复现，归为既有基线 |
| 技能图文旧提示断言 1 failure | 本轮相关集和完整全量均通过，没有重现 |
| 共享库 DDL 干扰 2 failures + 1 error | 新专用库、本分支全量及 main 对照的启动 DDL 均 **11/11 通过**；没有修改共用 DDL 来掩盖干扰 |
| 本轮新增回归 / 其他失败 | **0 新增失败**；第四轮 9 tests、完整 Node 322 tests、前端检查均通过 |

**废弃运行不计作全量证据：** 两次前置全量分别在补齐投影身份及原 OCR 风险保留前中止；随后用于输出 JSON 的临时 wrapper 缺少多进程入口保护，子进程重复发现测试，该结果作废。已确认该库无残留连接后，仅删除 / 重建授权的 `pharmacy_review_textsupp_round4_test`，再用上述标准 unittest 命令完整重跑。废弃日志单列在 JSON 中，没有把重复计数、准备错误或中止结果归为产品回归。

本轮 Now 范围已完成。Claude 后续在新建验收库做真实资料 / 浏览器复测；验收库旧切片和旧会话的迁移 / 脱敏不在本轮处理范围。没有扩展到三个 main 既有失败的修复，没有提交、推送或部署。

READY

## 第四轮补：删旧 v3 读取

2026-11-05，`feat/text-supplement`，全部未提交。本节修正上节的历史兼容说明：本功能从未提交、合并或部署，不存在需要保留读取能力的历史签名 v3 publication；本机开发期旧数据将弃用。本轮仅删除旧补录证据形状的读取和校验，不修改内部 IR 证明机制。

### 删除与改写

- `document_evidence_status_service.py`：删除 `SEGMENT_SCHEMA`、`validate_snapshot` 的整个 v3 分支（含 `confirmation_receipt`、`receipt_hash` / `repair_ref` 段校验）和通知生成中的 v3 判断。
- `block_snapshot` 的 `text-supplement-source/v1` 转换分支删除。已核对唯一生产调用点 `document_source_reading_service.py:1546`：`_raw_candidate_from_row` 从切片 `source_ref` 取 receipt，普通正文按 `mineru_source_bound/v1` 进入；binary Word 按独立识别标记进入。当前投影在 `document_retrieval_projection_service.py:1782` 已调用 `retrieval_source_boundary(block)`，IR 补录证明不会传到这里。测试也改为先把当前 IR 转成普通切片凭据再生成快照；旧“historical signed v3 publications”注释随分支删除。
- `document_source_public_view.py` 和 `joined-reading-view.ts`：同步删除读取 `source_proof.segments` 的循环；风险仍从普通 `issue_codes` 读取并按相同规则排序。共享 `recognition-view.json` 删除已无消费者的 `original_risks` 及其三个子字段；其余规则仍有用途，保留。Node 注释改为准确的 Python model evidence view。
- `test_text_supplement_service.py` 的三处旧形状输入改为普通 v2 / `issue_codes`；`test_text_supplement_round3.py` 删除旧嵌套凭据输入断言，工具输出测试改用当前 IR → 普通凭据链。`review-view.json` 四类共享夹具已经全是普通正文 v2 / 图文字快照，无旧字段可删，原样保留并重新完成 Python / Node 双边重放。
- 现有 Host 严格校验测试补充拒绝 v3 schema 和额外 `source_proof` 字段；Node 共享夹具测试补充拒绝丢失已有 `issue_codes`。第四轮原有 9 个回归保持不变。两个内部错误码改名为 `supplement_source_boundary_missing` / `supplement_source_boundary_invalid`，避免保留旧字段名，校验条件与拒绝语义不变。

### 保留分支及逐处理由

| 位置 | 保留理由 |
| --- | --- |
| `text_supplement_contract.py:924`，`evidence_boundary` | 唯一生产调用者为 `validate_segmented_source`，用于内部 IR 凭据与当前分段证明的比较，不读取切片或 Host v3 快照；说明已改为内部 IR 用途。 |
| `text_supplement_contract.py:959`，`bind_segmented_source` | `apply_operations` 当前仍在 IR 中生成 `text-supplement-source/v1` 证明，供后续构建与核对，不能删除。 |
| `text_supplement_contract.py:971`，`validate_segmented_source` | 当前投影构建、投影复算及服务端交付仍调用它，核对内部原文分段与账本确认；内部 `confirmation_receipt` / 摘要校验仍有实际用途。 |
| `text_supplement_contract.py:1019`，`retrieval_source_boundary` | 输入是当前 IR block，必须接受其内部补录证明并输出普通 `mineru_source_bound/v1`；原 OCR 风险也在这里汇入普通 `quality_issues`。已加注释。 |
| `document_retrieval_projection_service.py:1769`，省略 `source_item_id` 的判断 | 此处处理尚未输出的 IR block；普通 OCR 与补录 IR 都要省略解析器 item 身份，保证普通 / 整段补录 / 混合块切片形状一致。它不接受旧补录切片，已加注释。 |

### 真实验证结果

命令、逐项结果、源码及生成物 SHA-256 见 [round4-v3-removal-verification-results.json](round4-v3-removal-verification-results.json)；原始日志在 `/tmp/textsupp-round4-cleanup/`。

| 检查 | 本轮实际结果 |
| --- | --- |
| 第四轮最终相关后端集，同一组 15 个模块 | **327 tests，2.434s，0 failures / 0 errors / 0 skipped，全部通过**；完整进程含初始化为 5.751s。 |
| 第四轮原有回归 | **9/9 通过**，包含在上述 327 tests；三类正文从切片、Host 到模型视图结构一致；原 OCR 风险保留；正文、范围、版本、内部证明及账本确认篡改拒绝；Host 引用核对和 evidence tokens 仍严格。 |
| Python / Node 共享夹具 | **4 类全部通过**，Node 对 notice 篡改和风险码丢失均拒绝；三类正文结构一致断言通过，计入下行。 |
| agent-runtime | `npm run build` exit 0，**dist 已重建**；DSN 门禁 exit 0；`node --test --test-concurrency=1 dist/test/*.test.js` 展开全部 **38 个入口 / 322 tests / 322 pass / 0 fail / 0 skipped**，Node 汇总 46.516s。 |
| 前端类型 | `tsc --noEmit` **exit 0**，1.917s。 |
| 差异 | `git diff --check` 通过；未暂存、提交、推送或部署。 |

数据库测试按后端 → Node 顺序串行执行，只使用授权专用库 `pharmacy_review_textsupp_round4_test`，无需删库重建。两次 Python 连接审计的数据库集合都仅包含该库；Node 在干净进程环境显式绑定同库。不读写 `pharmacy_review` / `pharmacy_review_textsupp_accept`，不读取 `.env` 或 secrets 文件，不 SSH/SCP，不启停本机主栈。测试隔离设施只使用其自己的临时目录和私有测试 Redis。

没有重跑后端全量：本轮改动限于指定证据 / 投影模块、共享规则和对应测试，未修改共享 DDL 或其他公共模块；指定 15 个模块、全部 Node 测试和前端类型检查已覆盖本次删除。

### grep 结果

实际执行（排除测试目录及测试文件）：

```bash
grep -RInE --exclude-dir=test --exclude-dir=tests --exclude='*.test.*' --exclude='*.spec.*' 'document-evidence-recognition/v3|source_proof' backend/app agent-runtime/src frontend/src
```

**0 命中，stdout / stderr 均为空，exit 1（grep 表示未找到匹配）**。另外复查 `SEGMENT_SCHEMA`、`original_risks`、`Python v3 view` 和旧历史签名注释，非测试代码同为 **0 命中**。旧字段名只在测试中的拒绝 / 缺席断言出现。

READY

## 第五轮

2026-11-05。范围是第二次真实验收的 N1–N8；只修改本工作区，不提交、不启停主栈、不迁移验收库历史数据。后端测试仅写新建的 `pharmacy_review_textsupp_round5_test`；四份说明书的 IR、真实操作与 PDF 文字层几何只读取自 `~/.yxdp2/textsupp-accept2/storage`，没有连接或写入三个禁止写库。配置不从 `.env` / secrets 读取：Python 走现有 test_env 隔离；Next 构建使用本轮 preload 隐藏这些文件。

### 根因、修法和回归

| 缺陷 | 根因与修法 | 回归 |
| --- | --- | --- |
| N1 上传建索引失败 | main `8a9a0b57d` 按【】拆段后仍携带原 IR 块 receipt；第四轮对结构子块重算 parser_text_hash，校验却按原块重算，构建与校验分歧。现在明确 receipt 属于原 IR 块，子块只有指向原块的字符范围；构建/校验共用 `retrieval_source_boundary(original)`。 | `test_all_four_original_uploads_build_and_validate_with_split_headings`；四份同输入 main 独立实跑也全部通过，见 `round5/main-upload-result.json`。 |
| N2 应用三方比较失败 | 框选携带全精度浮点，向量库 JSON 往返后 source_ref 的精确哈希不稳定。真实原始 IR 的 bbox 都是整数值 float。服务端保存入口一次向外取整到相同的 normalized-1000 整数网格，保留小框面积；不放松三方精确比较。 | `test_round5_save_normalizes_browser_precision_before_persisting`、`test_integer_grid_survives_vector_float_and_json_roundtrips`，以及四份真实 PG/向量往返用例。 |
| N3 问答交付核验失败 | 权威是固定 IR 字符范围重建的投影正文及其哈希。PG 写入/读取擅自 strip、写入截断，却保留全量哈希，使副本不再等于权威字符串。现在 canonical PG evidence/search text 原样保存，读取 evidence 也原样返回；只保留展示预览的截断。交付核验仍逐字严格比较，没有增加 trim 或浮点容差。 | 四个 `test_m32/m25/m24/m36_real_ir_pg_vector_parity_and_qa_delivery`：覆盖实际 PG writer/lexical reader、尾随换行、真实三方 gate、Gateway、Host 引用核对及 Source QA 引用解析；正文连同伪造哈希、范围、页码、版本、账本确认被改仍拒绝。 |
| N6 质量值暴露来源 | 整段补录没有原 OCR segment，旧代码因此输出空 quality_issues；新块还自造 `paragraph`，真实 MinerU 正文则为 `text_segment`。现在正文使用共享 PDF 文字层比较规则生成质量码（含不可映射分支），保留原 OCR 风险；新块沿用文档现有正文类型。 | `test_real_body_key_sets_and_value_distributions_match_in_chunks_host_and_model`、`test_text_layer_quality_uses_same_ocr_rule_with_and_without_native_text`。 |
| N6 坐标空间错误 | 原先将页图框选坐标直接标成 MinerU source space。现在用确认页图的实际 render_spec / PDF rotation 做逆变换，再生成 source bbox；worker 重放并核对坐标和 source_page_size。未旋转页为恒等变换；用户预览旋转仍先由现有前端还原到页图坐标。 | `test_real_page_transform_inverse_including_non_square_pdf_rotations`（0/90/180/270°、非正方形页面）；四份真实资料往返。 |
| N4/N5 点击穿透和关闭后锁页 | focus-scope 去重不能统一其他 Radix 包各自维护的图层上下文。添加所有共享内部包 overrides，npm install 后再 dedupe，统一事件层、Portal、焦点与 presence。未加手动清理 body 的补丁。 | `RadixLayers.dom.test.tsx`：Sheet 内菜单项 computed pointer-events=auto 且点击触发；浮层链接可点；Esc 只关当前菜单/浮层；菜单打开 Dialog 再关闭后 body 无 pointer-events 残留。 |

真实夹具在 `backend/tests/fixtures/text_supplement/round5-real/`，`provenance.json` 固定源路径及 SHA-256；保留完整原始 IR，不裁成造数子集。四样本分别走投影构建和完整校验，再走实际 local/PG writer、PG 读回、向量 payload 序列化、三方核对及交付门禁。向量 HTTP/embedding provider 被替代，使用生产 payload writer 做 JSON 往返；另用 float32 往返断言整数网格稳定，没有连接现有 Qdrant 集合或调用真实模型。该回归证明数据边界及交付核验，不冒充又一次真实浏览器/模型验收。

字段分布扩展结果见 `round5/field-compare.json`，可由 `round5/field-compare.py` 重跑。459 条正文切片中，447 条普通正文、12 条含补录/更正；按同文档核对 source_ref 键结构、正文类型、role、receipt 的全部状态枚举、质量码、bbox 空间/数值形状及 Host/模型识别值，补录侧均为普通侧取值范围的子集。模型 issue_codes 与问答风险句按相同规则生成；没有专用补录字段或枚举出库。

### N7 / N8 界面收尾

- 选中字词位于段首时，前文从阅读顺序的上一单元补齐；合标题先按实际阅读顺序求上下文，不再误报“（页首）”。改错字预览用同一个段落内的“原 → 新”加上下文；草稿摘要、应用/撤销确认也带上下文。
- “第 1 步”只在已进入合标题操作时出现，普通改字没有这条引导。Esc 的图层行为由统一 Radix 上下文修复，DOM 用例确认抽屉保留。
- 草稿卡片和编辑表单位于对应段落/空隙。移除整张草稿卡片点击时触发的 scrollIntoView，保留右侧列表滚动位置并关闭浏览器自动滚动锚定，避免确认/刷新跳动；只读用户仍能在原位置看草稿。
- 合标题显示“含更正”；版本记录不再显示“历史记录未提供”占位词，缺失元数据直接省略；退回按钮局部设置红底白字，不改变全站按钮样式。
- `TextSupplementEditor.dom.test.tsx` 保留原交互及 11 组第三轮回归，新增 7 组断言：草稿就地、滚动保留、普通改字无标题引导、红底白字、段首上下文、单行预览、带上下文摘要。
- 中性提示继续放在“核验详情”，这是 main 的现有位置，本轮未改。

### Radix 单份证明

执行过 `npm ls --all --json`、`npm install --ignore-scripts`、`npm dedupe --ignore-scripts`，再执行全部 45 个 Radix 包的 `npm ls … --all --json`，筛选树 exit 0。初次 install 后同版本仍存在物理多份，所以保留 overrides 并完成 dedupe；没有把“版本号相同”当作“单份”。

| 共享包 | 之前物理份数 | 之后 |
| --- | --- | --- |
| react-dismissable-layer / react-portal | 各 5 | 各 1 |
| react-popper / react-arrow | 各 4 | 各 1 |
| react-primitive / react-slot | 各 17 | 各 1 |
| react-context | 16 | 1 |
| react-visually-hidden | 2 | 1 |
| focus-scope、presence、primitive、其余 hooks / 内部包 | 检查全部共享包 | 各 1 |

证据：`radix-before.json`、`radix-after.json`、`round5/radix-npm-ls.json`、`round5/radix-installed.json`。新增 `frontend/scripts/check-radix-singletons.mjs` 用 npm ls 的实际安装路径断言 45 包各一份，已通过。初始全树 npm ls 的 Zod peer invalid 是非 Radix 的既有依赖告警，本轮不修；没有声称全依赖树零告警。

### 最终验证

最终结果汇总：[round5-verification-results.json](round5-verification-results.json)；命令、完整日志和源码 SHA-256 在 `round5/`。

| 检查 | 真实结果 |
| --- | --- |
| 标准后端全量 | **15,318 tests，935.105s，failures=3，errors=0，skipped=106**。完整执行 `backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v`，含初始化进程总耗时 945.400s；不能描述为全量零失败。 |
| main 独立对照 | **13 tests，2.644s，failures=3，errors=0，skipped=0**；固定 `8a9a0b57dd15a175b899b81723a5692380f7803b` 只读归档，同库串行执行。 |
| 本轮新增 | **10/10 通过**：真实产物回归 9 项、PG 保存入口精度回归 1 项，均在完整全量中通过。最终相关 7 模块 **135 tests，2.410s，全部通过**。 |
| 启动 DDL | 本分支全量和 main 对照均 **11/11 通过**。 |
| agent-runtime | `npm run build` exit 0（2.386s），随后 `node --test --test-concurrency=1` 跑全部 **38 入口 / 322 tests / 322 pass / 0 fail / 0 skipped**，Node 汇总 41.272s。 |
| 前端 | **10 项检查 exit 0**：Radix 45 包物理单例、tsc、positions 17 个断言、Editor DOM、Radix DOM 5 组、evidence-recognition、library 15 入口、document-grounded-chat 6 入口、chat-pi-runtime 5 入口，以及生产 build（44.210s）。Editor DOM 保留原交互及 11 组旧回归，新增 7 组第五轮断言。 |
| 源码 / 隔离 | 最终全量开始后的源码和夹具 SHA-256 无变化；Node 随后按要求重编 dist。Python 测试连接日志的数据库集合只有 `pharmacy_review_textsupp_round5_test`。`git diff --check` 通过。 |

与第四轮的三条 main 失败逐条对照：

1. `CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` 的两个 subtest：expected `label_catalog_identity_incomplete`，actual `label_unconfirmed`，本分支与固定 main 相同。
2. `TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：`kb_scope` 多出 `file_ids`，本分支与固定 main 相同。
3. **新增失败 0**。全量测试从第四轮 15,308 增至 15,318；不是跳过失败用例后的结果。

两趟前置全量不计入上述数字：一趟在补齐文字层不可映射规则前中止；另一趟因干净测试环境漏传原有 HOME 导致无关工具链夹具准备错误而中止。补回原值后该用例单跑通过，确认没有残留连接，仅删除/重建授权的 round5 测试库，再用标准命令从头完成最终全量。废弃日志单列在结果 JSON；没有改产品代码去迎合环境错误。

Now：N1–N8 修复及指定自动化检查完成。Later：在获授权的新浏览器验收环境重新上传四样本，验证交互与真实模型答案；本轮未启动服务或冒充浏览器 PASS。Not needed：不修三个 main 既有失败、非 Radix 的 Zod peer 告警，不改全局模型策略，不迁移三个禁止写库中的历史切片/会话。

未提交、未推送、未发布。中性提示继续位于“核验详情”。

READY

## 第六轮：canonical 正文保真与第三次验收收尾（2026-11-05）

目标：四份 round5-real 真实资料的 canonical 正文从向量/PG 读取、混合融合、gateway 到交付核验始终保持投影正文；篡改继续拒绝，模型和工具失败码不暴露补录身份；完成本次列明的界面修复。没有放宽 `verify_served_body_sources` 的逐字、位置、版本、确认账本核验。

### R3-1 根因与完整读回链审计

真实验收的因果链为：Qdrant 已存尾随换行 → `search_semantic_remote` 无条件 `.strip()` → 带原哈希、但少一个换行的候选进入混合检索 → gateway 逐字来源核验拒绝 → 整轮失败。第五轮只测向量写入 JSON 往返，交付候选直接来自 PG，因此没有覆盖真实的向量读取转换。

本轮还发现通用向量 writer 的 `[:1200]` 会造成同一种“哈希与正文不再描述同一切片”的错误。现在带 `projection_id` 的正文在写入和读回都原样保留；只读打分、去重键、显示摘要、明确标记边界的交付窗口各自保留，均不写回 canonical `evidence_text`。

| 链路位置 | 本轮改没改 | 核对结论 / 原因 |
| --- | --- | --- |
| `vector_qdrant._upsert_qdrant_points`（约 280–360 行） | **改** | canonical payload `text` 不再截到 1,200 字；对应 evidence hash 仍指向同一完整切片。legacy 预览维持原上限。 |
| `vector_qdrant.search_semantic_remote`（约 722–1013 行） | **改** | 带 `projection_id` 的 payload 正文不 `.strip()`，`text` / `evidence_text` 同时保留原字节。legacy 的处理不变。 |
| `vector_qdrant._local_search` / `_search_qdrant` / `search_semantic` | 不改 | 本地打分在副本上加分；兼容远端路径用命中 ID 取回原始输入候选，未把预览 payload 正文写回。 |
| `vector_qdrant._distilled_point_payload` / `search_distilled_semantic_remote` | 不改 | 该 payload 的 1,200 字是无 canonical projection_id 的蒸馏搜索预览；读取只用 ID/分数，再从 PG 取正文，不是本轮 canonical 读回路径。 |
| `vector_qdrant._document_source_point_payload` / `search_document_source_semantic_remote` | 不改 | run-scoped document_source 搜索预览，不携 canonical projection_id；canonical KB 按 exact triple 走 `search_semantic_remote`。未把两种来源协议混改。 |
| `pg_fts.upsert_retrieval_chunks`（约 494、572–616 行） | 不改 | 第五轮已按 projection_id 保留完整 evidence/search 文本；`chunk_text[:6000]` 和 lexical analyzer 的 12,000 字上限仅用于兼容展示/检索计算。 |
| `pg_fts.search_retrieval_chunks_fts`（约 674、1833 行） | 不改 | canonical 首选完整 `evidence_text`，不会 trim；legacy 分支才 strip。实际 SQL 读回已纳入四样本测试。 |
| `pg_qdrant_stack.index_case_chunks:353` | 不改 | 这是 case 上传写入路径，不是读回；输出不带 canonical projection_id/投影身份。`backend/app` 中也没有现行调用点；本次 canonical KB 不经过它，不能仅因存在 `.strip()` 就改变另一运行路径。 |
| `_grouped_lexical_candidates` / `_grouped_semantic_candidates` / `_dedupe_by_chunk_id` | 不改 | 只按精确版本分批、合并列表、按 chunk_id 去重和排序；没有正文赋值或规范化。 |
| `_merge_hybrid_hits`（约 43 行，含普通加权 / rank-only RRF） | 不改 | 以 `dict(item)` 拷贝候选，只合并缺失字段和分数。重复命中不拼接、strip 或截断正文。回归同时覆盖重复命中和只由语义召回的切片。 |
| `linearrag.passage_retrieval.retrieve_passages` / `_dedupe_merge_graph_hybrid` | 不改 | 图召回用 PG 的 `COALESCE(evidence_text,chunk_text)` 原样组装；图/混合去重只挑选已有候选并调整分数。 |
| `pg_qdrant_stack.enrich_kb_search_hits` | 不改 | 追加来源身份/标题等元数据，不更改 text/evidence_text。 |
| `query_priority_terms` 的候选优先级、gateway 的候选预算/排序 | 不改 | 规范化仅用于匹配信号和排序键，返回原候选；未写回正文。 |
| `reranker.rerank` / `rerank_before_deadline` / remote scorer | 不改 | `.strip()` 仅产生 query/document 打分对；输出拷贝原文档并添加分数。测试明确断言 scorer 收到规范化副本，而返回候选仍带首尾空白。 |
| `document_dual_layer_rag_service._normalize_hit` / `_dedupe_candidates` / `_rerank_text` | 不改 | `_normalize_hit` 原样复制正文；去重的去空白字符串只作为键；标题+正文的 `_rerank_text` 是独立打分字段。输出未用打分文本替换 canonical 文本。 |
| gateway `_validated_candidates` / `_validated_document_source_candidates` | 不改 | `evidence_text` 原样复制到候选；只规范化标题、section path、身份键。 |
| gateway literal/find/open/traverse / `_expand_parent_contexts` | 不改 | 原始子切片直接从 PG 复制；父上下文的拼接/预算字段与 evidence_text 分开，未覆盖子切片。 |
| gateway `_hydrate_structural_refs` | **改失败出口，核验不改** | 对内部来源证明失败统一抛现有 `DocumentSourceReadingError("reading_source_identity_invalid")`；内部 warning 保留详细原因。所有 gateway 调用方共用该出口，不在不同工具重复映射补录异常。 |
| `document_source_reading_service._raw_candidate_from_row` | 不改 | 从 PG 完整正文计算哈希并组装不可变身份；不 trim / 截断。 |
| `document_source_reading_service._search_copy_as_canonical` | **改** | 带 projection_id 的候选不再接受“trim 后相同就补回”的兼容修复；必须通过后续严格重读比较。legacy 预览兼容留在无 projection_id 分支。 |
| 普通对话 `agent_controlled_excerpt_tool_service` 的 failure_kind | 不改本轮逻辑 | 接收共享边界的 `DocumentSourceReadingError.code`，公开码为 `reading_source_identity_invalid`。无需再知道内部补录类名。 |
| `document_source_quote_publication_service.build_controlled_excerpt_answer` | **改** | 直接摘录入口的 retrieval catch 也消费现有通用读取错误码及 source_invalid 状态，避免把异常类名替代码交付。Query/Find/Open 后续已有 typed catch 可复用。 |
| `source_view` / `source_qa_model_view` / publication 原文、交付前 list/dict/deepcopy | 不改 | 只做 allowlist/元数据压缩；正文原样复制。publication fence 保留换行；commit 重读继续逐字比较。 |
| `tool_runtime.kb_delivery` / search/read 工具的 served 副本 | 不改 | 4,000 字预览和分页显式保留 delivered_start/end，`content` / `text` 是单独的交付窗口；原候选 evidence_text 没被覆盖。标记/出处回执不当作完整 canonical 切片。 |
| `HostReceiptRegistry.mint` | 不改 | 无 delivery_window 的 excerpt 是既有长度受限显示摘要，会规范化空白；精确 window 保留原文。它没有改写候选 evidence_text，也不代替 gateway/交付前对权威正文的严格核验。 |

### 回归覆盖

- 增强 `test_text_supplement_round5.py` 原有四样本管线，保留真实 IR、operations、投影构建/校验、PG writer/read、向量 writer 及 JSON HTTP payload。新增的 search HTTP 桩由生产 writer 输出的 payload 构成，**真正调用 `search_semantic_remote`，而非伪造转换后的候选**。
- 从真实 gateway `search` 进入实际混合检索。权限 scope 在测试中冻结；来源资格、FTS SQL、语义读取、合并、RRF、gateway 候选组装、逐字/位置/版本/确认账本核验都实际执行。测试库中先完成 active/searchable 状态，避免拿 staging 状态冒充生产检索。
- 每个尾随空白切片走两种查询：① PG 真正未命中、仅语义召回，确保不能被 PG 副本掩盖；② PG+向量同时命中，覆盖融合和去重。M32/M25/M36 使用原夹具自然存在的尾随空白切片；**M24 原夹具没有这类切片**，使用其真实正文作为无尾空白对照，没有篡改真实夹具来造阳性。四份均经过 gateway、规范候选复制、完整单元 publication 构建、`validate_controlled_excerpt_result_for_commit`、精确窗口原文回执及 Host citation gate。
- 保留伪造正文（包括只改换行且伪造匹配哈希）、页码、projection、source_ref 字符范围、确认账本的拒绝用例；第六轮另覆盖 >1,200 字、前导空格/Tab、结尾换行/Tab、普通和 rank-only RRF、图混合去重、reranker 只读打分副本、canonical trim 副本不再被偷偷修复。
- 对 position / confirmation / version 三类内部证明错误，实际通过共享 gateway 边界，再分别验证普通对话工具和直接摘录入口：公开 `source_invalid` + `reading_source_identity_invalid`，序列化结果不含 supplement。

### 界面根因与修复

- M25 合标题会替换原段落 ID；原卡片只用草稿旧 ID 定位，所以落到列表末。现在后端提供 UI-only 的当前 `location_unit_ids`，由实际 effective ranges 定位。撤销草稿没有 anchor/ranges，按被撤销操作仍在当前正文中的片段定位。两类卡片都在对应段落旁；不修改签名 payload 或生效语义。
- 清单、含更正浮层、草稿/生效卡片、确认摘要、版本累计项共用 `display_change`。上下文来自操作冻结的改动前文本/逆操作快照，元数据只在管理 UI DTO 上返回，不进入检索/模型证据。
- “【贮 躹 → 【贮藏”不是 CSS 或固定字数截断：旧摘要把修订前 range.end 用到了改字后已缩短的正文上，跳过了 `】`。使用冻结的改动前上下文后，“【贮 躹】 → 【贮藏】”两侧括号保留。
- M25 原 ranges 按标题逻辑顺序是“【禁”→“忌】”，OCR 阅读顺序相反。旧预览按阅读顺序最后一片取后文，结果取到扫描水印。现在前文仍按实际阅读顺序，后文取逻辑最后一片剩余的正文，显示“1、对本品过敏者禁用。…”；上下文上限 80 字，超出明确显示省略号。
- `restored_changes` 为空时隐藏“将恢复：”；撤销草稿卡片直接显示“将恢复旧识别内容，可能包含原错字”。
- Editor DOM 保留此前全部用例，新增 8 组断言覆盖位置、提示、完整括号、清单、浮层、真实 M25 预览、版本累计项、空恢复预览。

### 最终验证

结果汇总：[round6-verification-results.json](round6-verification-results.json)。完整命令、日志、隔离连接记录、全量前/最终 SHA-256 位于 `round6/`；测试数据只使用新建的 `pharmacy_review_textsupp_round6_test`。

| 检查 | 真实结果 |
| --- | --- |
| 标准后端全量 | **15,324 tests，930.595s，failures=3，errors=0，skipped=106**；含初始化和退出的进程耗时 942.140s，exit 1。按第五轮标准命令完整执行，不能描述为全量零失败。 |
| main 独立对照 | 固定 main **`8a9a0b57dd15a175b899b81723a5692380f7803b`** 的只读 archive；同库串行执行，**13 tests，2.694s，failures=3，errors=0，skipped=0**。三条失败名称和差异与本分支完全一致。 |
| 最终相关模块 | 第五轮 7 个模块 + 第六轮模块，共 **141 tests，3.447s，failures=0，errors=0，skipped=0**；含四份真实 gateway/向量/混合/交付回归和全部严格拒绝用例。第五轮模块没有跳过。 |
| 启动 DDL | 全量与 main 对照均 **11/11 通过**。 |
| 前端 | **10 项检查 exit 0**：tsc、positions、Editor DOM、Radix DOM、evidence-recognition、library（15 入口）、document-grounded-chat、chat-pi-runtime、Radix 45 包单例及 `npm run build`（43.066s）。Editor DOM 新增 8 组第六轮断言全部通过。 |
| agent-runtime | 本轮未改动，不要求重新 build/test；没有拿第五轮数字当作第六轮重跑结果。 |
| 隔离 / 文件完整性 | 测试连接审计日志唯一数据库为 `pharmacy_review_textsupp_round6_test`；最终全量启动后生产源码与夹具没有变化；`git diff --check` 通过，`frontend/tsconfig.json` 没有改动。 |

三条 main 失败逐条对照：

1. `CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`，产品“缺货药注射液 / OTHER”：期望 `label_catalog_identity_incomplete`，实际 `label_unconfirmed`；本分支与 main 相同。
2. 同一方法，产品“无关药片 / REQUEST”：同一预期/实际差异；本分支与 main 相同。
3. `TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：`kb_scope` 多出 `file_ids: ['ref-1']`；本分支与 main 相同。

**新增失败 0。** 全量从第五轮 15,318 增到 15,324 tests，新增 6 项第六轮回归；真实样本的四个既有测试同时加强实际读取覆盖。

验证时间边界：最终全量启动后，只有 `test_text_supplement_round5.py` 追加了完整单元 publication、commit gate 和精确窗口原文回执的断言，生产代码没有再变。这些迟加断言随后在上述最终 **141 tests** 中实际执行并全部通过；不把它们说成已经在较早启动的全量进程中执行。`source-sha256-before-full.json` 与 `source-sha256-final.json`、结果 JSON 明确记录这一个测试文件差异。

一趟前置全量在共享来源失败边界修复前主动中断，日志为 `round6/backend-full-superseded.log`，不计入上述完整结果；之后仅重建授权 round6 测试库，再从头完成最终标准全量。

Now：本次明确列出的正文保真、通用失败码及界面修复。Later：有授权后，在独立验收环境重新跑真实浏览器/模型交互；本轮自动化不冒充新一轮真实模型验收。Not needed：不修三条 main 既有失败、不改全局模型/基础设施策略、不迁移/重建现有验收库和向量集合。

范围：只改当前工作区；没有读取本地 `.env` 或 secrets，没有 ssh/scp，没有启停主栈，没有提交。四个禁止写库与验收 storage 未连接/未修改。仅删除并重建获授权的 `pharmacy_review_textsupp_round6_test`；测试隔离自带的私有 Redis 随套件运行，未使用主 Redis/Qdrant。agent-runtime 本轮无修改，按用户要求不重跑 build/test。

READY
