# 结构不可信表格修复入口与解析提示一致性

## 范围与结论

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-untrustedtbl`；分支：`fix/untrusted-table-repair-entry`。
结论：READY。

起始 `HEAD == origin/main == 374a19fba6bd3d3768e8945f925cbb0b97fc9445`。原有未跟踪 `.codex-out/` 保留。

目标：已有不可信表格可进入原图确认修复；不可提取的图形仅作中性说明；顶部核对清单与当前用户可操作的条目一致。完成条件是候选、原图确认、新旧版本、权限、定位保护与 DOM 回归通过，并执行指定验收脚本和 tsc。

因果链：候选生成原来只覆盖疑似漏识别和整页表格失败 → 已识别的 `needs_human_review/untrusted` 表没有候选 → 前端依赖候选的修复按钮不会出现。顶部原来直接翻译页面级 limitations，因而把 `unsupported/unreviewed` 图形也说成需要核对。

真实文档数据采用任务中已核实的快照；本轮没有对业务库或运行中的服务做实际文档重测。后面的步骤供部署后使用。

## 改动（文件:函数）

- `backend/app/services/document_failed_table_repair_service.py:_identified_matrix_draft / untrusted_table_candidates / table_repair_candidates`：任一不可信状态生成 `repair_origin=untrusted_table`。仅在原始 artifact 中存在唯一、同页、合法 bbox 的单页表格时允许修复；缺原始数据、重复身份、多页/多 source item、页码不匹配或 bbox 不可靠均显示限制并禁止提交。当前 IR 单元格作为 `identified_matrix_unverified` 草稿，不修改原始 IR。缺失或重叠槽位不伪造为空白，不提供自动预填；横向合并值在编辑草稿中逐列重复，纵向合并沿用 `^`，均需人工确认。
- `backend/app/services/document_parsed_content_service.py:_canonical_items / list_parsed_content`：候选挂在原有表格条目上，避免重复条目；提供不受分页/类型筛选影响的 `review_items` 导航信息和不可提取图形数量。
- `backend/app/services/document_structure_repair_service.py:create_table_structure_repair / build_repaired_ir_bundle`：复用原图确认契约、审计和 canonical ingest。确认绑定原文件哈希、整页图片、目标 bbox、候选哈希与最终 payload。新版本仅替换目标旧表及其行/单元格，旧解析保留；存在表页安全 receipt 时继续沿用确认表格许可。未改后台投影验证或激活门禁。
- `frontend/src/components/library/DocumentParsedContentDrawer.tsx:DocumentParsedContentDrawerInner / CapabilitySummary / ParsedItem / TableStructureRepairSheet / FigureItem / TableItem / StructureSummary`：不可信表保留原有矩阵查看，同时显示“核对并修复”和“未经核验的识别草稿”，原图加载与确认前不能提交；所有表格和图形状态显示中文；不可提取图形说明只保存图片且不参与问答，不显示箭头核对要求。顶部仅列当前用户有权限且条目有入口的核对项，包含页码与表题/页码表格名，点击会加载必要分页、清除类型筛选、滚动并聚焦对应条目。缺定位与缺权限改中性说明；不可操作的章节边界数量改为“边界限制”。图形操作在前端也沿用后端已有的管理员且文件所有者规则。
- `frontend/src/lib/api.ts:LibraryStructureCandidate / LibraryParsedContentPage`：补齐新 origin、草稿来源和导航字段类型。
- `backend/tests/unit/test_untrusted_table_repair.py`：新增候选只读、3×8 无表题预填、未知槽位、两个状态独立触发、可信表排除、缺定位/重复身份/续表保护、真实 PG 审计/新旧版本/投影验证和前端 DOM 执行。
- `frontend/src/components/library/DocumentParsedContentDrawer.untrustedTable.dom.test.tsx`：按钮、预填、原图确认保护、中文状态、unsupported 中性说明、顶部清单、权限/定位排除与跨分页实际跳转聚焦。
- `frontend/src/components/library/DocumentParsedContentDrawer.failedTable.dom.test.tsx / DocumentParsedContentDrawer.structureRepair.dom.test.tsx`：保留已有修复回归；DOM 加载方式支持指定外部依赖目录，图形测试明确传入所有者权限。
- `frontend/src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx`：将旧英文状态和不可操作“需核对”断言改成中文状态/中性边界说明。
- `scripts/acceptance/offline_manifest.json / frontend/package.json:test:library-document-knowledge`：纳入新测试及现有修复、parsed-content、路由权限回归。

## 检索边界的实证说明

任务中“结构不可信的整表目前不进入检索”的假设不能一概成立：现有 `build_document_retrieval_projection_v3` 会保留带结构限制的表格行。PG fixture 中，确认前旧值 `20` 仍在既有投影里，修复草稿的新值 `21` 不在其中；生成候选前后旧投影完全一致。

本次遵守“不改变检索内容与证据规则”：新增草稿只存在于 parsed-content 编辑入口，确认前不修改活动解析或投影。界面准确说明“修复草稿确认前不进入检索”，没有把原有受限表格行误称为全部排除。若另行要求排除已有不可信表格行，应独立评估和授权检索规则变更。

## 验证结果

先运行新后端回归，原代码实际结果：3 项，2 个失败、1 个错误，原因都是没有生成候选。实现后完成定向 PG、权限和 DOM 验证。

| 检查 | 实际结果 |
|---|---|
| 移除临时链接后的专项模块 + parsed-content 路由权限回归 | 20 项，0 失败、0 错误、0 跳过，3.629 秒 |
| `scripts/acceptance/run_platform_acceptance.sh` 最终版 | 983 项，0 失败、0 错误、0 跳过，退出码 0 |
| `scripts/test-all.sh` 后端 | 13,663 项，0 失败、0 错误，114 个既有跳过，716.970 秒，退出码 0 |
| `scripts/test-all.sh` HMAC proxy | 3 项通过，0.13 秒 |
| `npm run test:library-document-knowledge` | 14 个不同前端脚本通过，退出码 0 |
| `tsc --noEmit --incremental false` | 通过，退出码 0 |
| `git diff --check` | 通过 |

本次新增的 8 项专项测试均未跳过（其中 3 项真实 PG、4 项候选单测、1 项执行 3 个 DOM 脚本）。全量的 114 个跳过项按既有环境/opt-in 条件跳过，例如沙箱无法读取 OS 进程启动时间；不将这些跳过项计作已验证。平台验收首轮另有 982 项通过，最终版已包含补充的 3×8 回归。

PG 测试实际调用候选读取、原图哈希确认、修复审计落库、修复 bundle 构建、IR/表格行持久化及 v3 投影构建/验证；队列投递被 mock，不启动真实 worker，不宣称对反馈文档完成了生产激活或实际问答验证。

复现环境：`YXDP2_TEST_MODE=1`、显式 `TEST_PG_DSN` 指向本机独立 `*_test` 库，Python 使用主仓已有 `.venv/bin/python`，`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。两套脚本的 bootstrap 在应用导入前隔离 DB、网络、存储和私有测试 Redis，并强制 mock/禁用真实模型路由。前端 npm/tsc 执行时临时链接已有依赖；移除链接后以指定外部目录再次执行专项 DOM 回归，通过。

日志：`/tmp/untrusted-before.log`、`/tmp/untrusted-focused.log`、`/tmp/untrusted-acceptance-final.log`、`/tmp/untrusted-full.log`、`/tmp/untrusted-frontend.log`、`/tmp/untrusted-tsc.log`。隔离日志在 `/tmp/untrusted-isolation-{focused,acceptance,acceptance-final,full}/`；每组 DB 连接日志仅记录该组指定测试库。

清理结果（`/tmp/untrusted-cleanup.json`）：本轮使用的 `untrustedtbl_20261008_test`、`untrustedtbl_acceptance_20261008_test`、`untrustedtbl_full_20261008_test`、`untrustedtbl_acceptance_final_20261008_test` 共 4 个测试库，删除前连接数均为 0，删除后查询均不存在；没有终止连接。`backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 临时链接均已删除。新 PG fixture 的文件保存在临时目录并自动清理；初始 fixture 调整过程中本轮生成的 4 个 scratch generation 也已清理。没有写 `pharmacy_review`，没有重启既有服务、真实模型调用、SSH、commit/push 或变更模型配置。

## 本机部署后用反馈文档验证

本轮没有部署、重启服务、调用模型、SSH 或 commit/push。

1. 以该文件的管理员所有者登录，进入知识库文档《抗流行性感冒病毒药物合理使用专家共识.pdf》，文件 ID `273e9a3e-df3b-4a85-91c2-15959e863576`，打开“查看解析内容”→“原文内容”。无需重新解析。
2. 查看 parsed-content 响应：第 6 页 `needs_human_review/untrusted` 表应有 `structure_candidate.repair_origin=untrusted_table`，草稿与当前 3×8 矩阵一致、表题为空。若实际原始定位不可靠，应明确显示“缺少可靠定位，暂不能修复”，不能绕过保护。
3. 顶部应有可点击的“第 6 页表格”；点击后跳到该表，条目显示中文“结构不可信”和“核对并修复”。即使先筛选到图形或条目在后续分页，跳转也应定位到目标表。
4. 图形页签中 `unsupported/unreviewed` 图显示“仅保存图片”与“这张图只保存为图片，未提取结构，不参与问答”。顶部显示“1 张图未提取结构”，不把它列入核对清单，不提供复核箭头的操作提示。
5. 点击表格修复入口：左侧整页原图及目标区域框可见，右侧明确标“未经核验的识别草稿”，3×8 预填；对照原页修改数字、表头、空白、合并关系与注释。未加载原图或未勾选整图确认时，提交按钮禁用；修改任意内容会撤销确认。
6. **保存前检查**：打开/编辑/取消草稿后，活动 parse/projection ID 和既有检索内容保持不变，业务证据仍绑定原版本。单纯查看候选不会入队或生成新版本。
7. 如执行真实修复确认，记录旧 parse/projection ID、提交后的 repair ID 与审计。等修复任务通过原有检索投影验证后，确认状态为 active，新 parse/projection ID 生效且旧解析仍可查；仅目标表被替换，没有重复的第 6 页旧表。若验证失败，旧活动版本必须保留。
8. 用非管理员所有者和非所有者管理员分别打开：表格修复及图形复核入口不可操作，顶部不出现这些用户无法处理的核对项。缺定位条目也不能提交；后端原有权限/定位拒绝继续有效。

## Now / Later / Not needed

- Now：本次入口、草稿、图形说明、中文状态、清单跳转与离线验收。
- Later：授权部署后的上述真实文档验证；其结果不由离线 fixture 代替。
- Not needed：改解析器、重新解析反馈文档、改变检索/证据规则、模型调用、新增基础设施或扩展修复协议。
