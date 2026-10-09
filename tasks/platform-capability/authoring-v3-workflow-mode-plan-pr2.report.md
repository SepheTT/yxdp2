# PR2：卡片 DTO、确定性 compiler、平台错误映射

状态：READY。PR2 已实施并通过指定离线门禁；未提交、推送、部署或接通普通用户入口。

## 冻结目标、授权与因果链

本轮仅实施 `authoring-v3-workflow-mode-plan.md` PR2，用户已确认 Claude 批准方案及本轮实施授权。分支 `feat/authoring-v3-workflow-mode-pr2`；开始 HEAD / 本地 `origin/main` 均为 `b4c834ad6c33a75623a113c12c01cc5eeceaa4e6`，已包含 PR1。开始仅有用户未跟踪 `.codex-out/`，未读取或修改。

已读 AGENTS.md 的 Decision and Execution Standard、优先开发指南、canonical architecture、Skill 创建协议、实时能力事实源索引、批准计划和 #805 迁移修复报告。本轮不新建业务 skill 或选择日常资产；调用资格和资产读取复用现场的 live catalog、精确版本 call-contract 和 DbDependencyResolver。业务/临床硬判 N/A：这里只编排已有能力，不定义专业判断规则。

原始问题：平台已有 V2 节点合同、编译器、candidate/Apply、运行器与 PR1 的精确合同/JSON transport，但缺卡片合同和确定性组图 owner。缺版本或输入的原稿不能被当作可执行候选；自然语言描述也不能用来猜输入映射。

完成条件：相同卡片得到相同执行 hash；全部指定映射使用现有 V2；不合法原稿返回固定平台 issues 且不返回 projection/hash；合成已发布 children 经真实 compile→Apply 仅产生一个未发布 parent，冻结依赖固定精确版本；新增测试纳入默认 offline_manifest 末尾，并完成指定门禁。

## 实现与 owner

| 文件 | 变化 |
| --- | --- |
| `backend/app/schemas/workflow_cards.py` | workflow_cards/v1、start/step/iteration/collect 来源、精确 skill_ref、each/all、显式 encoding/文件读取、handoff、最终 fields；各级 extra forbid，revision/bool/index 严格类型。字段、输入、收集与图数量上限读取 registry；文本上限复用 authoring 限制。允许缺 skill/handling 等未完成原稿进入预检查。 |
| `backend/app/services/workflow_cards_service.py` | validate_workflow_cards / assemble_workflow_cards 共用安全 envelope；稳定角色 ID、确定性控制边和服务端 step_node_map；复用 registry 节点版本及公开端口、V2 路径校验、compile 和 validate_workflow_v2_candidate/catalog gate。原始输入不修改。 |
| `frontend/.../workflow-cards/workflow-card-types.ts` | 对应卡片请求与预检查响应类型，图类型复用既有 WorkflowV2Definition。 |
| `frontend/.../workflow-cards/workflow-card-model.ts` | 纯重排保持身份/pin/映射；固定平台问题文案；未知及现有 readiness/publish code 复用 workflow-v2-copy。不渲染宿主 message、内部 node ID 或错误路径。 |
| `backend/tests/unit/test_workflow_cards*.py` | compiler 单元、真实 PG 合成资格/Apply、前端 DOM 离线入口。 |
| `frontend/.../workflow-card-model.dom.test.tsx` | pure model、固定错误文案与已有发布错误文案的 DOM 文本检查。 |
| `frontend/package.json` | 新 DOM 测试加入现有 test:workflow。 |
| `scripts/acceptance/offline_manifest.json` | 在最后追加独立 PR2 组；不依赖私有资料。 |

组图规则：一个 start/output；all 调一次固定版 skill；each 容器 body 一个 skill，可显式前置 document_extract；默认 concurrency=1。显式输入映射与控制顺序分别生成。2–10 个来源且至少两个不同上游才生成 wait_all merge；保留原顺序边，最后控制上游连接合并辅助节点。一个来源直接交给能力，不生成伪合并或 LLM 节点。

输入 file 明确 read_file_text 时，single extract 的 text 才传给普通 text child。list<file> 的现有 list extract 交出 items（含文本/metadata），因此还须显式 json_text 才能交给 text 输入；不会暗中拼接文件原文。each item 是 file 时，body 根读取文件，skill 读取根的 text；非根 skill 不再直接引用 iteration.item/index。未知路径保留待试跑 warning，已知列表下标保留可证明的元素类型。未被下游消费的 handoff 路径也使用同一 V2 类型校验，不遗漏错误。

each 的一个 handoff 选择 body skill 的公开结果；后续卡片引用容器公开 items/item_statuses/count。最终输出为空时只取末步确认的交付物；有明确 fields 时按其配置；严格一个 primary。每个 iteration 的 item_statuses 自动保留为非 primary 输出，算入现有字段上限，不能隐藏部分失败。

## 数据、接口、DDL与边界

纯服务调用：`assemble_workflow_cards(conn, dto, user_id=..., is_admin=False, parent_skill=...)`，返回 `{revision, issues, warnings, step_node_map, projection?, compiler_version?, execution_definition_hash?}`。issue/warning 为 `{code, step_id?, field?, source:"platform", params}`。客户端不能提交 graph、map、hash 或 manifest；只有合法图返回 projection/hash。

卡片来源：start 使用 output_key；step 使用 step_id + 真实公开 output_key + 显式 path；当前对象只可用于 each body；collect.values 只引用本卡显式收集的辅助结果。handoff self ref 仅用于本卡交付物。DTO 没有 node_id、自定义 body 或错误重试配置。

预检查需解析真实 child 合同：现有 V2 owner 仅在 freeze_dependencies=True 时装配 DB resolver，因此使用该只读解析路径，并显式 ensure_bindings=False；保留 required/key/type/path/version/ACL/authorable/catalog gate。返回前删除临时 frozen_dependencies；真实 Apply 自己再次验证并冻结。未调用 authoring 模型，不要求预检查走模型资格，不改变正式 session 的资格门。

没有新线上 API、业务版本写入口或 DDL；无需在 #805 新增迁移语句。隔离测试 schema 由现有 init_db/#805 启动 owner 创建，不另造表结构检查。PG Apply 测试写入的仅为本轮隔离 *_test 库。表单持久化、sidecar Apply 接线、inverse、往返上下文、产品入口、试跑呈现和发布 UI 均留给后续 PR。

## 验证

- 定向新增 35 项：通过，0失败、0错误、0跳过；`/tmp/authwf-pr2-focused.log`。其中 31 项 compiler/DTO/错误映射单元，3 项 PG，1 项前端 DOM wrapper。
- 单元覆盖：同输入同 hash、顺序/重排稳定 ID 与下游引用拒绝、来源/pin 变 hash、each/all、each→each 重新选列表、merge 入度和保留链、同源/单源/重复 key 拒绝、JSON transport、单文件/多文件/逐项文件读取、iteration 根限制、unknown 待试跑、已知列表索引、未消费 handoff path、最终 fields/primary/statuses、节点/字段/执行预算、forbidden body/伪造 graph/manifest/map/hash、catalog 拒绝及错误去内部详情。
- PG 用 3 个合成 published child（各有旧版/新版）与真实 live discovery、DbDependencyResolver、V2 compiler、candidate gate、Apply、create_skill_version；验证旧 pin、required/type/撤发布/未 ready/ACL 拒绝；compile 不增版本；Apply 重放仅一未发布 parent，manifest 固定旧版且执行 hash 与 projection 一致。只有 `_runtime_model_ready=True` 为测试替身，无真实 provider 调用，未验证正式模型资格或运行成功。
- `npm run test:workflow`：通过，退出码0；包括新增 DOM、原 V2/专业创作回归及该脚本附带的 skill-platform/table-review；`/tmp/authwf-pr2-frontend-final.log`。
- `tsc --noEmit --incremental false`：通过，退出码0；`/tmp/authwf-pr2-tsc-final.log`（无诊断）。
- `scripts/acceptance/run_platform_acceptance.sh`：1571 项通过，0失败、0错误、0跳过；426.683 秒，退出码0；`/tmp/authwf-pr2-acceptance-final.log`。
- `scripts/test-all.sh`：退出码0；backend unittest 13894 项，其中 13780 项通过、0失败、0错误、114 项既有条件跳过，948.121 秒；HMAC proxy 3 项通过，0.14 秒；`/tmp/authwf-pr2-test-all-final.log`。未修改 skip 规则，也不将跳过项算作已验证。

全量默认跳过原因：61 项 PG opt-in/独立库条件，37 项私有或历史材料/可选冻结快照，12 项退役合同，4 项宿主进程元数据/真实 sandbox/Node 投影构建条件。具体原因保留在原始日志；平台默认验收及新增 PR2 组均零跳过。

最终完整脚本显式使用 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authwf_pr2_acceptance_final_test` 和 `.../authwf_pr2_full_final_test`，以及 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。测试隔离启用 mock、关闭 model registry、拒绝非测试 PG/非 loopback 网络，未读取日常环境配置。连接审计仅有这两个最终测试库名，见 `/tmp/authwf-pr2-{acceptance,full}-isolation/database-connections.log`。

前一轮完整门禁在自查补齐 path 校验时主动中断，不计为通过；定向早期测试发现错误映射在无 node/field 的预算错误上处理不当，已修正并由预算用例通过证明。最终完整门禁在代码冻结后重跑。

未做浏览器端到端验收；本 PR 仅纯模型/固定文案 DOM，不宣称已有用户页面或真实 child run。业务运行、证据正确性与完整产品闭环仍按后续 PR 验收。

## 计划外改动

一项 DTO 合同补足：CardValueRef 增加受限 `scope=collect, output_key=values`，只能给本卡 all 输入选择已明确收集的整体对象。计划 §4.1 的文字仅列 start/上游 step/当前 item，但 §4.3 与多来源例子要求 wait_all.values→skill 输入；不补这个占位，compiler 就只能猜哪一个输入要改接整体对象，违反显式映射要求。它不接受 node_id，只能指向本卡由宿主生成的合并辅助节点；没有 collect_sources、同源/单源、handoff、最终输出及 each 场景均拒绝。单元和真实三 child PG 正向链验证了该接线；延期会阻塞计划的多来源整体对象验收。没有增加运行协议、节点或跨 PR 接线。

路径校验和 statuses 最终输出均为 §4/PR2 合同所需。未改现有 runtime/executor、模型、预算、证据或发布门；未添加表或服务。测试登记和 npm 脚本更新属于用户指定交付。

## 收尾

Now：PR2 卡片 DTO、确定性组图、固定错误与上述离线验证。
Later：PR3 持久化/Apply sidecar/inverse；PR4–5 页面与真实运行闭环；PR6 AI 建议。
Not needed：新 runner/node spec/schema 推断器、日常数据库写入、服务重启、真实模型、SSH、commit/push。

本轮五个独立测试库已删除，并查询 pg_database 确认零残留：authwf_pr2_unit_test、authwf_pr2_acceptance_test、authwf_pr2_full_test、authwf_pr2_acceptance_final_test、authwf_pr2_full_final_test。维护连接只连 postgres，DROP 名单固定为本轮 *_test；未写 pharmacy_review。

三个临时依赖软链 backend/.venv、agent-runtime/node_modules、frontend/node_modules 均核对目标后 unlink；未安装依赖或删除主仓依赖。HEAD 仍为 b4c834ad6c33a75623a113c12c01cc5eeceaa4e6，分支不变、index 为空，git diff --check 通过。tracked 改动仅为本轮 package.json 与 offline_manifest；其余交付为上述新增文件和本报告。用户 .codex-out/ 原样保留。未重启服务、调用真实模型、SSH、commit/push，未改模型/预算/证据门。
