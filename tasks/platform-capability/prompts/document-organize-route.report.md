# 绑定资料整理、Excel 交付与章节续读

## 目标与完成条件

只补一个普通 skill 路径：创建助手选择「整理文档 / 绑定资料 / 可下载文件」，生成并应用草稿；运行时无需上传，只允许可选补充说明；在既有 `deep_agent / tool_runtime_v1` 工具循环读取绑定原文、生成结构化表格，由宿主导出 Excel。新增章节续读作为同一运行时的通用绑定资料工具。逐行引用必须来自本次实际交付原文，伪造或未交付的依据标为「需人工」。

实施基线：`feat/document-organize-route`，HEAD `2683da702affcbdcf44632556ec95a10cea47dd7`。用户已确认接线方向；按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 核对现有平台工具、执行协议、合同与资产后实施。

## 原因与最短接线

- #13 的「所选处理对象当前没有对应的可用输入路径」和 #14 的确认按钮 disabled 是同一原因：`skill_brief.py` 把 document 处理对象固定映射到运行时 `input.file`；目录中该输入只有 workflow 接线，普通 skill 无对应绑定。前端确认按钮依照同一 `platform_gaps` 禁用。
- 本任务材料来自绑定资料，运行时输入不是上传文件。把这个明确组合映射到既有文字输入，声明一个可选 notes 字段即可。保留用户原始需求与资料角色，沿用创建助手草稿、应用、绑定读回、发布与运行权限。
- 创建助手使用与现有问答草稿相同的确定性编译方式，直接生成普通 Python skill；没有新建工作流、执行引擎或文件生成工具。
- 输出是 `columns / rows` JSON，合同声明宿主 `xlsx` 导出。宿主先核对依据，再复用 `table_review_export_service`、Excel 单元格安全写入和现有 artifact 落盘/下载链路。模型无需沙箱、Python 或 xlsx 写入权限。

## 实现与证据边界

1. `skill_brief.py` 和 `general_authoring_session_service.py`：接通 bound-document 表格草稿，原文要求完整保留；文件交付在此组合中声明为宿主 Excel。其他输入/工作流路径继续使用原有校验。
2. `general_authoring.py`：允许全部字段可选；仅 JSON columns/rows 可声明 xlsx。未声明导出的旧合同序列化保持原样。运行声明必须是 evidence_required=true 的 deep_agent/tool_runtime_v1。
3. `skill_run_router_service.py`、`general_task_service.py` 和运行页：空输入仅在实际选定版本的所有字段均可选时允许；精确版本、发布/运行资格、必填输入和资料权限照旧。
4. `read_skill_kb_section`：已检索片段或精确文档名+页码/章节定位；按 `document_blocks / document_tables.order_index` 与单元内窗口顺序交付。没有章节路径的表格按原文位置继承前方章节，读取连续章节区间，避免漏掉章节内的表格。每次最多 12,000 字符、8 个子单元；不足时返回 run 私有 continuation。文档 source 切片 doc_id=NULL 时通过 file_id 找绑定文档。每次续读重新检查绑定、权限与当前解析/投影；变更、撤销或未知游标拒绝读取。
5. 工具只直接查定位/排序元数据，原文使用现有 `resolve_retrieval_scope / open_canonical_children` 授权网关。只有本次实际交付的字符登记为宿主来源回执和 Evidence Token；未交付部分不能引用。读取失败时不登记被扣留的部分结果。资料缺少可核对 IR 顺序时明确拒绝，避免把不完整阅读称为完整。
6. 工具登记进入现有目录、权限归一化、调用预算和脱敏展示；可供普通绑定资料 skill 使用，也沿用 encounter skill 的说明书身份门槛。仅声明章节工具的普通文字 skill 同样获得现有来源标记指令；表格合同使用 rows/basis，不混入文字回复标记，避免内部标记进入单元格。Default Agent 的全库聊天执行协议不在本任务改造范围。
7. `structured_table_result_service.py` 和公共结果出口：每行核对 source_ref、已交付引文、文件身份及声明页码；单元格中带文件名的页码声明也核对。缺少或伪造依据的行保留内容并明确「需人工」，不会包装成已核对结论。宿主依据显示为「《文件》第N页：原文」，超长单元格复用软截断与公式转义。

## 验证

新增 `tests.unit.test_document_organize_route` 已登记在 `scripts/acceptance/offline_manifest.json`。合成资料采用 #14 原始需求和真实结构形态，不复制业务原文或调用真实模型。覆盖创建确认/应用/绑定读回、无上传入口、同一工具循环多行结果、无需沙箱的 Excel artifact、伪造页码/引文/编号、已交付字符范围、续读、NULL doc_id、撤销绑定、块/表 IR 混排、长单元格与公式安全。

最终状态：**READY（离线接线与回归完成，真实 #13/#14 待部署后验证）**。

| 检查 | 实际结果 |
| --- | --- |
| 平台离线验收（含新增 8 项） | 368 项，失败 0，错误 0，跳过 0；47.546 秒 |
| 仓库根全量后端测试 | 13,122 项，失败 0，错误 0，跳过 114；608.972 秒。跳过项为既有 opt-in / 历史资料等条件，新增 8 项无跳过 |
| 同一全量脚本 HMAC proxy 测试 | 3 passed，0.12 秒；脚本整体 exit 0 |
| 前端运行页 DOM 单测 | 6 passed，包含可选说明、不上传直接提交 |
| 创建助手 DOM 单测 | `npm run test:authoring-gaps` exit 0，包含绑定资料整理说明 |
| TypeScript | `tsc --noEmit` exit 0 |
| Git 差异检查 | `git diff --check` 通过，HEAD 仍为基线，无 commit/push |

实际执行命令：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/docorg_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/docorg_full_done_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/test-all.sh

# 在 frontend/：
node --import tsx src/components/skill-run/UnifiedSkillRunPage.workflowV2.dom.test.tsx
npm run test:authoring-gaps
./node_modules/.bin/tsc --noEmit
```

本机最终日志：`/tmp/docorg-acceptance-done.log`、`/tmp/docorg-full-done.log`、`/tmp/docorg-front-run.log`、`/tmp/docorg-front-brief.log`、`/tmp/docorg-tsc.log`。新增工具真实数据验收记录仍为 pending，不把离线测试提升为真实数据通过或更改目录发布门槛。

首轮并行执行全量与平台验收时，PostgreSQL 测试 schema 清理触发 `out of shared memory / max_locks_per_transaction`。改为串行复跑，不调整数据库或运行服务配置。全量检查发现的新工具精确元数据 owner 登记、工具数量断言及旧合同空字段序列化兼容问题，已按当前接线修正并分别复验。

随后只读核对 #14 活跃投影：312 个片段全部可映射到 IR 顺序，其中 15 个表格片段没有章节路径。这直接证明按路径过滤会漏表；因此改为连续原文区间，并在混排回归中实际读出空路径表格、验证来源回执。该修改后重新串行执行最终验收和全量，不把修改前结果算作修改后验证。

## 范围与后续

- 业务库只读核对使用 `SET default_transaction_read_only=on`；#14 文档 `9db1470a-3de1-41d9-a100-9040d0f11433` 当前已有 canonical 解析与检索投影，source file `f18d328d-2b55-47a8-b479-a43374b28bdc`。测试写入仅隔离的 `*_test` 数据库。
- 不调用真实模型，不重启/部署服务，不读或打印 .env，不写业务库，不 commit/push。原有未跟踪 `.codex-out/` 保留。
- 真实 #13/#14 浏览器端到端由 Claude 部署后执行；本报告的离线通过不证明真实模型整理准确率、临床正确性或整份指南的穷尽覆盖。预算与 continuation 尚未读完时不能声称全读完。
- Later：真实 #13/#14 验证。Not needed：新执行轨、沙箱 xlsx 生成、全局模型/部署策略调整、额外平台协议。
