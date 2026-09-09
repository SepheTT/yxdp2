# QFO 接回普通 Chat / Default Agent：实施与验收记录

日期：2026-09-09（Asia/Shanghai）

实现检查点：`580bc6cade49cb680dba5680efac5f96c1293449`

实现起点：`621281c2ba6de376ce2b01b77370495d74076ff2`

分支：`codex/medical-kb-main-integration-20260909`
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`

## 结论

本批完成标准已达到：QFO 已作为普通 `pi_v1 / default_agent_v1` 的可组合阅读能力接入，普通 Chat 没有被 enrollment 成独占资料会话。一个真实普通 Chat 已连续完成知识库查证、同轮查证并选择 Skill、真实 Skill 生成、真实产物续改以及回到普通追问。

本结论仅适用于当前本机候选与下列已验证路径。它不表示所有 Skill 都能成功产物交付，也不表示受限解释、医学适用性判断或生产上线已经完成。

## 实际调用链

```text
普通 /chat 消息
  -> chat_agent_turns / dispatch_turn
  -> create_default_host_run_from_binding（冻结本轮 QFO 合同和 KB 授权范围）
  -> 原生 Pi/Node 模型循环
       原普通工具 + Skill 工具 + document_source_quote
       QFO: Query -> Find/Read -> select/stop（仅结束局部阅读任务）
       Skill: list_skills -> request_skill_selection/run_skill -> 真实 child run
  -> Host 恢复并重新核验 current_evidence / artifact 内容源
  -> agent_default_finalizer_service（唯一父级最终化）
  -> project_terminal_turn -> chat_messages / artifact / SSE / history
```

关键语义如下：

- 专用资料会话仍保留原独占合同；普通 Chat 仅在服务端开关启用时增量加入 QFO 工具。
- QFO 的 `select/review/stop` 只完成当前 evidence 子任务，不会撤掉 `run_skill` 等父级工具，也不会直接结束整个父轮次。
- QFO 候选正文不会由模型自由生成；父 finalizer 从持久回执重读、校验、按因果顺序渲染 Host publication。
- `current_evidence` 不是模型复制的临时引用。Host 根据当前父 run 的真实 QFO 回执恢复内容，再检查合同 hash、访问身份、来源版本和正文 hash 后交给 Skill。
- Skill child 使用自己的 `general_runs` 身份；父 Agent 关系保存在 `options_json.parent_agent_run_id`、父 invocation 和领域工具回执中，不伪造 `general_runs.parent_run_id` 自引用。
- 新一轮保留正式回答、Skill 结果和产物指针，但移除已完成的 QFO/Skill 选择临时工具轨迹，避免旧选择权或旧临时 ref 串入新轮。

## 主要代码接点

| 层 | 文件 | 实际变化 |
|---|---|---|
| 开关/身份 | `backend/app/core/config.py`, `agent_session_binding_service.py`, `agent_runtime_chat_adapter.py` | 新增默认关闭开关；每个普通父 run 冻结组合合同，不改 session enrollment |
| 工具集合 | `agent_default_tool_spec_service.py`, `agent_runtime_phase6_host_service.py` | 在原普通工具集合上增加 QFO；专用 QFO 仍保持独占工具集；grant 与实际 Node 工具同步 |
| 阅读 | `agent_controlled_excerpt_contract_service.py`, `agent_controlled_excerpt_tool_service.py`, `document_retrieval_gateway.py`, `document_source_reading_service.py` | 支持局部 evidence 子任务、窄化 query、真实 KB 范围和可继续的普通父循环；保留来源/版本/结构核验 |
| Skill | `tool_runtime/orchestration_tools.py`, `deep_agent_tool_runtime_service.py` | 精确 Skill 名称定向；服务端已冻结选择时要求直接 `run_skill`；支持 `current_evidence` |
| 内容继承 | `chat_content_work_context_service.py` | Host 恢复当前证据和已交付 artifact；HTML/PPTX 等格式按目标 Skill 合同检查；文件 hash、会话 owner 和产物版本不放宽 |
| 父最终化 | `agent_default_finalizer_service.py`, assistant finalization schema | 组合 publication 由唯一父 finalizer 提交；实际受审内容不经父模型再次自由改写 |
| Node 上下文 | `agent-runtime/src/runtime/agent-runtime.ts`, `isolated-review-context.ts`, Python gateway | 组合 QFO 模型边界、完成轨迹压缩、Skill 结果保留、临时选择权不跨轮 |
| 页面 | `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | 普通 Chat 显示组合 QFO 启用说明；正式原文、Skill 卡、产物仍由现有消息组件消费 |

## 真实普通 Chat 验收

地址：<http://127.0.0.1:3000/chat/015d42c7-9a3a-4b85-acaa-b5f31f72fe43>

数据库确认该会话为 `runtime_kind=pi_v1`，`controlled_publication_contract_json IS NULL`，即不是伪装的专用资料会话。页面与数据库共记录 68 条消息，包含如下链路：

1. `agent_run_26be9a8ca95c9579baec78c34852b6280c89d8ecef11aaec`：普通 Chat 中实际 Query/Find/Read/select，发布三个完整医学知识库单元。
2. `agent_run_998a60ea2b553827a2d8b1c385266a02d541e86d094e2fae`：同一 Chat 追问，重新读取并发布“奥美拉唑口服制剂适应证”完整表格行。
3. `agent_run_8f0187d6b0470b899431d6d506fb9911067b6b84e43c6bbb`：一个父轮次依次发生 `list_skills`、四次真实 QFO 动作和 `request_skill_selection`；QFO 没有提前结束父任务。
4. `agent_run_ee53343f6dee3304a38265b26ec259e65a32094cb10a6908`：确认后真实运行现有 `html-ppt`。首次 child 缺少交付文件，第二次 child `b862ab24-3dba-4ccb-8f60-f7226015ae0a` 成功，生成 `art_a501758b347f4eed`（HTML，3877 bytes）。失败和重试均保留。
5. `agent_run_8d6abc9d0ce70509365a54c1e95177a444ae95e98c86190a`：在同一 Chat 中修改该 HTML。模型先错误调用 `list_skills`，Host 返回定向提示且未消耗为新的选择；随后真实 `run_skill` child `e6b46bcc-fe68-492c-9c41-963b8810cbe4` 读取原 artifact 并生成后继 `art_131aa97d86a94319`（HTML，3854 bytes）。产物实际差异仅为主标题。
6. `agent_run_7163b26f6f4bdac1fae9836f4a00806dc9f65f66d7b07b83`：下一轮回到普通问答，“刚才你修改后的页面主标题是什么？只回答标题。”最终回答“奥美拉唑口服制剂适应证原文”，没有领域工具调用。

页面 DOM 取证：`exactFinalText=1`、QFO 标识 3 处、`html-ppt` 成功文本 2 处、保留的 `required_artifact_missing` 失败 1 处。截图见 `tasks/evidence/qfo-ordinary-chat-skill-integration-20260909/ordinary-chat-final-continuity.png`，SHA-256：`03620ed2c86879076cad60d2184035685e9cb84bf9cfe5023eb641e95c5d2e80`。

## Skill 版本与产物事实

本地数据库保留原版本，没有覆盖历史：

- `html-ppt` 当前发布版本 `98fea697-7253-40ee-91c0-fccc120c0dd0`，支持 HTML 生成与既有 HTML 续改；前一批生成版本 `d8784b37-42a7-4916-bbec-06f152cf64f7` 及原版本 `27e7d119-b963-4e3c-a385-3264fa8ee817` 均保留。
- `pptx-generator2` 当前发布版本 `ffd2da3f-8223-41c8-9ed9-792e60428732`；两次真实 child `95aa071e-f2df-464b-8976-139753714fae`、`4d8213a8-9f36-45a8-a2b7-00f0459ce263` 都以 `required_artifact_missing` 失败。本批没有把它写成成功。
- HTML 续改的 `general_runs.options_json.content_work_context.source_artifact.artifact_id` 为 `art_a501758b347f4eed`，新产物的 `source_run_id` 为 `e6b46bcc-fe68-492c-9c41-963b8810cbe4`；这证明编辑使用了明确旧产物，不是重新生成无关文件。

## 自动化验证

### Backend

```bash
PYTHONPYCACHEPREFIX=/tmp/yxdp2-qfo-pycache PYTHONPATH=backend \
backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_agent_composable_qfo_integration \
  backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_agent_runtime_phase6_host_policy \
  backend.tests.unit.test_document_retrieval_gateway \
  backend.tests.unit.test_document_source_reading_service \
  backend.tests.unit.test_default_agent_capability_decision_protocol \
  backend.tests.unit.test_chat_content_work_context_service -v
```

结果：230/230 通过。

### Agent Runtime

```bash
cd agent-runtime
npm run build
node --test dist/test/isolated-review-context.test.js
```

结果：TypeScript 构建通过，18/18 通过。

### Frontend

```bash
cd frontend
npx tsc --noEmit
npm run test:document-grounded-chat
npm run test:chat-pi-runtime
npm run build
```

结果：TypeScript 检查通过；资料答案相关 49 项断言通过，Pi Chat 运行时相关测试通过；Next.js 生产构建完成。仓库没有 `npm run typecheck` 脚本，首次按该名称执行只得到“Missing script”，随后使用仓库实际支持的 `npx tsc --noEmit` 验证，未把缺少脚本记录为业务失败。

### 本机服务

`scripts/dev/status-local-stack.sh` 确认 3000/8000/8091、OCR、全部 worker、PostgreSQL、Redis、Qdrant 健康；运行目录为本工作树，文档蒸馏 producer/worker queue identity 一致。服务继续运行。

## 保留失败与未完成范围

- 页面保留了早期的 Skill 选择失效、HTML 内容源原先仅允许 PPTX、模型重复旧失败结论等失败记录；这些失败促成了本批的定向修复，未从历史中删除。
- `pptx-generator2` 的当前本地发布版本未能产生合格 PPTX。它是该 Skill 自身交付能力问题，不是 QFO 与普通 Chat 组合链已解决的内容。
- 已验证“查资料后运行 Skill”和“Skill 产物后继续普通追问”。没有另外制造一个全新的“Skill 成功后同一父轮再查资料”真实样例；代码侧的父循环、工具保留和上下文压缩有固定测试覆盖，但该顺序仍是后续真实试用项。
- QFO 开关在代码中默认关闭；当前本机测试配置明确启用。未绑定会话和专用 QFO 会话的合同回归已通过。
- 本批没有开放受限资料解释、个体化治疗建议或剂量推导。原文引用正确不等于医学适用性判断正确。
- 未运行全仓库测试，也未重跑全部历史评估；测试范围仅覆盖本次接线及其直接回归面。

## 启动、停用与回退

本机启动与检查使用仓库标准脚本：

```bash
scripts/dev/start-local-stack.sh
scripts/dev/status-local-stack.sh
```

停用应用进程（保留本地数据库）：

```bash
scripts/dev/stop-local-stack.sh
```

代码层回退可撤销本实现检查点 `580bc6cade49cb680dba5680efac5f96c1293449`；本地 Skill 数据层可重新发布上述保留的旧版本。当前未执行任何推送、PR、真实 main 合并或远端部署。
