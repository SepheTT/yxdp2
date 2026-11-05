# 第 1 轮 B 批修复交付（2026-11-06）

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-exbatchb`；分支：`fix/explore-batch-b`。
基线：`7411de09e`。解释器已核实 `app.__file__` 指向本 worktree/backend/app。
目标：关闭本批已提供复现中的通用平台错误；不修改业务技能、不部署、不改中间机数据。

## 逐项状态

所有“通过”均指本机自动测试；不冒充中间机新版本验收或真实模型试跑。

| EX | 根因 | 改动文件（相对仓库根） | 测试证据 | 状态 |
|---|---|---|---|---|
| EX-010 P0 | 问答继承检查展示/提示词；结果整理只认内部引用标记，丢掉引文核验器已接受的文件/页码/原文位置 | backend/app/services/author_result_service.py、authoring_assist_service.py、authoring_form_assembler.py、evidence_floor_service.py；backend/tests/unit/test_ex010_qa_delivery.py、test_author_result_service.py | QA 回答的 source_text 核验、旧材料原文摘录仍有效、无检查壳、已核验可定位出处保留、伪造标记不生成出处；作者结果/表单/展示相关 63 项曾通过，最终相关组合 87 项通过 | 代码修复；问答分段仍缺真实来源时保留待核提示；中间机旧技能未修改 |
| EX-007 P1 | 汇总阶段未读限制只保存给页面，模型生成 Word 时不受该限制约束 | backend/app/services/batch_report_service.py；frontend/src/components/skill-run/BatchReportCard.tsx、frontend/src/lib/api.ts；backend/tests/unit/test_batch_report_service.py | 22 项批次报告测试通过；真实读回生成 Word 与 Excel，均包含页面同一条“16335 字未完成”；前端报告卡片测试通过 | 代码修复；检查、汇总、引用核验分开保存并共同导出 |
| EX-004 P1 | 整理检查项时只有检查文字，没有绑定原文的来源信息，模型凭“说明书”增加 read_drug_label 依赖 | backend/app/services/general_authoring_session_service.py、authoring_form_compile_service.py；backend/tests/unit/test_ex004_reference_dependency.py | 15 项表单/依赖测试通过；绑定 PDF 不生成结构化包依赖，明确要求结构化来源时保留 | 代码修复；不静默改旧版本，需重新整理并试跑 |
| EX-006 P1 | 服务端原文问答资格已失败，展示函数又按旧索引成功状态标成“可以问答” | frontend/src/lib/library-document-knowledge-column.ts；frontend/src/components/library/FileDetailPanel.tsx、FileTable.documentKnowledgeColumn.dom.test.tsx；frontend/src/lib/library-qa-eligibility.test.ts | 18 项后端原文问答资格测试通过；失败资格覆盖 ready/success 的回归通过；列表、详情、恢复入口 DOM 通过 | 标签/原因/恢复指引修复；具体文件需资料负责人重新处理 |
| EX-028 P1 | 原始 OCR HTML 已将两个编号、主体和条件各自粘进同一行，现有行视图仍把它作为一个确定目标行交给模型 | backend/app/services/document_retrieval_projection_service.py、source_qa_model_view.py；backend/tests/unit/test_ex028_fused_table_row.py | 连续序号粘连/正常序号对照及原始内容不泄入模型的回归；表格续表、表组、模型视图共 25 项通过；本机加载中间机只读原始 IR，真实目标行识别为 row_key_conflict，模型视图不含混合支付条件 | 部分关闭：通用安全保护完成；资料正确分行待 Claude 执行；未自动猜拆 OCR |
| EX-027 P1 | 资料入库后没有在列表对比文件名主体与当前正文显式主体 | backend/app/services/file_subject_conflict_service.py、library_file_service.py；frontend/src/components/library/FileTable.tsx、FileDetailPanel.tsx、FileDetailPanel.documentKnowledge.dom.test.tsx、frontend/src/lib/api.ts；backend/tests/unit/test_ex027_filename_subject.py、test_document_retrieval_boundary.py | 药品与非药品正反例、当前解析/投影限定；详情实际呈现主体冲突 DOM 通过；精确只读元数据 owner 及当前身份/范围上限已登记在检索边界检查 | 提示修复；不自动重命名、不删除；无显式可识别主体时不声称身份一致 |
| EX-008 P2 | 每个输出字段各自拼一次完整出处，再拼入同一 Excel 单元格 | backend/app/services/skill_result_view_service.py；backend/tests/unit/test_ex008_export_sources.py | 同出处多字段/别名合并、结论对应标签保留、不同嵌套位置不合并；初始 8 项相关测试通过，最终相关组合 87 项通过 | 代码修复 |
| EX-009 P2 | 对象内部键和运行枚举直接进入普通展示，Excel 位置字段与正文混在一起 | backend/app/services/result_display.py、check_items_contract.py、author_result_service.py、batch_export_presentation.py、table_review_export_service.py；frontend/src/lib/result-reader-labels.ts、external-facade.ts；frontend/src/components/skill-run/CheckItemsReport.tsx；frontend/src/app/(admin)/external-apis/page.tsx；相关 EX-009/前端标签测试；test_local_rules_current_mode.py（定位字段已转入技术详情页签） | 中文标签、哈希对象名、fact/basis 标记回归；检查台账/导出/表格共 84 项通过；原文长引用仍无损分段；前端台账 DOM 通过 | 本批涉及的普通标签/主导出已修复；定位字段保留在技术详情 |
| EX-019 P2 | 问题优先的提示词后仍把每条正常项完整原因交给整理模型，模型会重新展开 | backend/app/services/author_result_service.py；backend/tests/unit/test_ex019_problem_only.py | 31 项结果整理测试通过；正常原因不进入问题型正文输入，只传计数；原始台账不变；原有入口夹具显式 show=all 以保留其正常项出处测试目的（test_check_items_streamed_run.py，6 项入口回归通过） | 代码修复 |
| EX-020 P2 | 历史 evidence_link_rate 直接乘 100 展示，多条引用没有按发现去重 | backend/app/services/audit_service.py；backend/app/schemas/audits.py；frontend/src/lib/api.ts；frontend/src/app/(admin)/audits/page.tsx；backend/tests/unit/test_ex020_audit_rate.py | 3 项审计测试通过；分子改为有链接的发现数（EXISTS），分母为全部发现；零发现不显示比例 | 代码修复；指标仅表示链接覆盖，不表示语义核验 |
| EX-021 P2 | 摘要遗漏 unsupported 类，候选总数与分类数无法对账 | frontend/src/lib/external-facade.ts；frontend/src/app/(admin)/external-apis/page.tsx；frontend/src/lib/external-readiness-counts.test.ts | 21 个 unsupported 加其他状态、未知状态的总数对账通过；external-facade 原有测试通过 | 代码修复 |

## 验证记录

- 最终完整相关组合（含数据库、材料原文、问答、局部规则、导出、边界、表组/续表）：308 tests，OK（`exbatchb-closure-tests.log`）。
- 最新纯单元组合（禁止任何 DB 访问）：43 tests，OK（`exbatchb-pure-final3.log`）。
- 最终新增回归组合：17 tests，OK（`exbatchb-new-regressions.log`）。
- 最终来源核验/通用文本/结果出口/导出/批次报告组合：87 tests，OK（`exbatchb-final-related2.log`）。
- 前端相关 DOM：7 tests，0 failures；最终资料列表/详情/恢复复核3 tests，0 failures（`exbatchb-front-tests.log`）。主体冲突详情 DOM 补充通过（`ex027-dom.log`）。
- `npx tsc --noEmit`：最终通过（`exbatchb-tsc-final2.log`）。`git diff --check`：通过。
- 最终标准全量：15,384 tests / 1049.331 秒，FAILED(failures=2, errors=4, skipped=132)。日志：`exbatchb-full-canonical.log`。未声称全绿。
  - 2 个失败是上述已在基线源码复现的说明书目录子用例。
  - 4 个 error 均核实为禁读保护：离线交付包装 3 个用例与 reranker 离线部署 1 个用例试图读取 .env 模板/示例。保护在打开文件前抛出 PermissionError；没有为了通过检查读取它们。
  - 132 项 skipped，其中 26 项由本次禁读约束显式跳过，其余为测试原有条件跳过。
  - 本批相关完整组合 308 项全部通过；标准全量没有剩余本批代码回归。
- 本机数据库使用 task 专属 *_test 数据库，不连接业务库。首次共用测试库曾被其他测试遗留的 created_at=test 阻断，随后改为本批独立库。
- 执行事故已收尾：自定义全量入口曾漏加 multiprocessing 主入口保护，子进程重复启动测试并耗尽连接，这是本次执行失误。修正入口后，系统仍拒绝信号终止（Operation not permitted）；重复进程随后全部结束，连接恢复。最后使用仓库标准 `python -m unittest` 入口完成上述有效全量，禁读保护单独通过 /tmp/exbatchb-site/sitecustomize.py 加载。没有重启数据库、没有终止业务进程。
- 临时 frontend/node_modules 与 agent-runtime/node_modules 软链均已确认属于本次并删除；没有改主仓依赖目录。

- 正式测试显式 `YXDP2_TEST_MODE=1`，业务配置不会加载 .env；未直接读取或打印业务 .env/secrets，配置模板读取已按约束拦截。

- 基线失败核实：`test_absence_completeness_is_request_scoped_for_record_and_tool` 的 2 个子例实际返回 label_unconfirmed、期望 label_catalog_identity_incomplete。独立重跑复现；通过只读 git-show import loader 加载基线 `7411de09e` 的 app Python 源码，完全相同的 2 个子例也失败（exbatchb-baseline-test.log / exbatchb-baseline-test.py）。没有把此失败归因给本批或顺带改目录选择逻辑。

## 中间机只读取证 / 留给 Claude 的资料修复

只执行 docker ps、带 BEGIN READ ONLY 的 PostgreSQL SELECT、指定路径 JSON 的只读提取；远端 Python 使用 PYTHONDONTWRITEBYTECODE=1。未写中间机文件、库或运行状态。

EX-028 实证：

- 用户文件 `99ffa4a7-cf04-40b5-9d96-ba3d87c22803`（医保目录2025.pdf）存在重复文件身份；没有把用户 file_id 直接查不到解析行误判为无资料，而是沿已知 table_id 反查真实 parse run。
- 实际 parse run：`prun_3d79b3b46d7d46011c49aeb795065e5f`，table `dtable_ebb9c9d0004ebed33107935f`，目标 row `drow_f8654ed87a157df4c2879eac`。
- 原始 `raw_ocr_payload.json` 路径 `.pages[133].items[0].content.html` 已有 `<td>8788</td>`、两个主体和两套条件拼接；IR matrix_status 为 untrusted。错在 OCR 结果早于平台续表合并；没有可证明的完整单元格边界可供自动拆行。
- 本机只读原始 IR 重放：relation_status=row_key_conflict，送入问答模型的文本只说明“不能确认对象与条件的对应关系”，原件/源面板仍保留原文。此保护可作用于重新读取的旧 IR，不要求先改中间机数据。

后续执行步骤（本次没有执行）：

1. EX-028：核对上述 file_id/解析/投影当前身份和原件物理第135、136页。禁止按粘连字符串猜拆；依原件恢复第87、88行各列及物理页。除本行外复核同一 OCR 表中其他粘连编号（如9394），避免只修一个药。
2. 优先使用现有“系统识别内容”表格结构修复入口。真实接口为 `POST /api/v1/library/files/{file_id}/parsed-content/structure-repairs`（owner：admin 且当前文件所有者）；先读当前候选，携带 source_item_id、expected_parse_run_id、expected_document_ir_hash、expected_raw_artifact_hash、expected_candidate_hash 与当前 image_confirmation，提交有表头的矩形 matrix。禁止使用本记录的旧 hash 硬覆盖。实现：document_structure_repair_service.py / document_failed_table_repair_service.py。
3. 若当前结构候选无法覆盖跨页全表，先在本机验证按物理页重新解析的输入，再由 Claude 单独取得中间机数据变更授权；不要直接 UPDATE kb_chunks、覆盖原始 OCR 或修改旧 parse run。
4. 等新 canonical parse/projection 激活后，对比原件确认：87行只含本行条件，88行独立；查询目标对象不得再包含邻行条件；新出处可点到正确物理页。旧问答保留其历史引用，不回写成“已修正”的历史答案。
5. EX-027：资料负责人查看 `340da7af-5e07-4819-983d-15daad832ff8` 的原件并确认实际主体。在负责人决定前保留文件与名称，仅显示冲突提示；如需改名或补传正确原件，作为独立资料维护操作。此次没有自动改名/删除。
6. EX-006：核对 `acaaab77-99aa-4e8b-8603-086aa6d49bff` 当前 active parse/projection 与原件；用详情“重新处理”（现有 `POST /api/v1/library/files/{file_id}/reprocess`）恢复，等原文问答 summary=available/available_with_limits 后复测10mg问答及与5mg比较；不得直接把 failed 状态改成 success。
7. EX-004 / EX-010：旧技能不原地重写。资料恢复后由作者重新整理依赖与结果样子，试跑验证可点击出处和缺口，再决定是否发布新版本。

## Git 与交付阻塞

已成功单独提交：

- `1a0fae28d` — fix: EX-008 deduplicate exported source locations across fields
- `78e54b31b` — fix: EX-020 count distinct findings in evidence coverage rate
- `ae4d9908e` — fix: EX-021 include unsupported external API candidates in counts
- `fb8bb9e22` — fix: EX-006 display actual original QA eligibility and recovery reason
- `b7921a699` — fix: EX-010 preserve verified sources in QA delivery and avoid check shell

此后 `git add` 无法创建主仓 `.git/worktrees/yxdp2-wt-exbatchb/index.lock`（Operation not permitted）；`git fetch origin` 无法写 FETCH_HEAD，同因被阻止。按用户指示保留所有后续修改及新回归文件，不绕过权限，不 push 只有部分修复的分支，不创建误导性的部分 PR。
EX-006、EX-008、EX-010 另有后续修正尚未提交；EX-004、007、009、019、027、028 的完整修改也未提交。上表逐 EX 列出文件，可据此继续各自提交。

并行文件影响：创建侧必须最小触及 authoring_form_assembler.py、authoring_assist_service.py、authoring_form_compile_service.py、general_authoring_session_service.py（EX-010/004）；汇总必须触及 batch_report_service.py / BatchReportCard.tsx（EX-007）。未修改运行列表、批量编排或病历确定性事实执行文件。无法 fetch/rebase，尚不能证明与 PR #1306 / #1305 最新分支没有冲突。

完整补丁：本机 QA 目录 `fixes-b/batch-b-full.patch`（基于 7411de09e，包含5个本地提交及全部后续未提交修改/新增文件）；验证机器可读摘要：`fixes-b/verification.json`。补丁不含依赖目录或原始资料数据。

Now：上述最小修复、本机测试、保存交接。Later：中间机资料维护、真实模型/浏览器复测、权限恢复后逐 EX 提交并 rebase、push、开一个 PR。不需要：新服务、全局路由调整、某药专用解析/判断逻辑。

PR：尚未创建（Git 元数据写权限阻塞）。verdict：PARTIAL。

https://claude.ai/code/session_01JzGGBUeam7jREZKJcwfAYC
