# 流程模式 PR3 实施报告

状态：READY（仅本轮 PR3 实施与离线验收；未提交、推送或部署）。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authwf`。
分支：`feat/authoring-v3-workflow-mode-pr3`。
基线：`29dbc151065acbb574df546f96f5da8d3406505d`，开始时 HEAD 与本地 origin/main 一致，含 #807、#810、#812、#814。
授权：本轮用户明确要求实施已批准计划的 PR3；不包含提交、推送、发布或 PR4 产品界面。
开始时仅有未跟踪 `.codex-out/`；没有读取或修改其内容。

## 冻结目标与因果链

目标：让流程卡片使用已经合并的持久表单、正式 session/candidate/Apply 及版本行；原稿可恢复，Apply 幂等且只产出未发布版本，画布与卡片能无损往返，新建能力只回填宿主关联的精确已发布版本。

完成条件：旧 ability 表单回归通过；workflow prepare/generate 无模型建图；图、sidecar 与 CAS 同事务；完整可逆子集可还原，复杂图保留并提示只读；父稿并发修改、重复回调与 Redis 丢失均不造成覆盖或重复版本；指定平台验收零跳过、test-all、相关 TS 与 tsc 通过。

现场因果链：第 1 期实际 `authoring_form_compile_service` 已用 PG `generation_json.generations` 保存稳定 session/request/apply 身份，并从正式版本恢复丢失响应。PR2 compiler 已提供精确 pin 的确定性图，但未进入共用 forms，Apply 元数据未保存卡片，画布也没有完整逆投影。PR3 只补这些连接，不另造表单或运行器。

已读 AGENTS.md 的 Decision and Execution Standard、最高优先级开发指南、架构文档、Skill 创建协议及能力来源索引。本轮沿用户已确认的 PR3 接线方案执行。现场事实源为 forms schemas/services/routes、V2 compiler/catalog/call-contract、session/Apply、版本 autosave 及已有隔离 PG/Redis 测试。没有查询或选择日常库中的真实技能/知识资产；验证库存为独立测试库的合成已发布 child。临床判断、医学正确性及新增证据门：N/A，本轮只接创作持久化与确定性图。

## 实施与实际接口适配

| 边界 | 实施与必要性 |
|---|---|
| 共用原稿 | `authoring_form.py` 拆出共用栏目，增加 ability/workflow union；旧记录缺 mode 默认 ability。workflow 只新增 `cards`（内含 start/output），复用原 assets/basis_file_ids、owner、revision 与 CRUD。客户端不得写 generation、map、graph、hash 或返回上下文。无 DDL、表或列增量。 |
| prepare/generate | 原 route 分派 workflow 到 `workflow_form_service`，继续使用原 generation owner 和 `_apply_generation`。prepare 只读资源与编译卡片、不写业务版本、不创建 session、不调用模型；generate 重新核对文件、资源、精确合同/catalog、基线、revision，并通过原 create/submit/apply 资格链。 |
| 第 1 期实际协议 | 沿用 `{expected_revision,prepared_hash,checks_review_hash,review_mode}`，没有建立第二套生成协议。workflow 的 checks 为空、checks_status=empty，checks_review_hash 绑定规范化 cards；retry_checks/LLM 检查项整理不进入 workflow 分支。response 保留原 envelope，并增加 projection、workflow_cards、step_node_map、warnings。cards.form_revision 在编译时由 PG revision 覆盖，客户端该字段不作为 CAS 真相。 |
| 原文与文件 | 七栏原文保存于共用 form，并在 Apply form_source.source_text 留痕。共用 read_assets 检查完整文本字节与 library-only 二进制；workflow 样例/资料是设计材料，不隐式安装成 child 的 bundle 或绑定全部父资料。basis 引用继续原资源 owner；文件内容变更需要重新 prepare。 |
| Apply sidecar | `form_candidate_hash` 只对 workflow 增加 workflow_spec 绑定；ability 原 hash 输入不变。正式 candidate 校验重新编译并核对 cards、map、执行 hash 和图。`authoring_meta_json.workflow_cards={schema_version,cards,step_node_map,execution_definition_hash}` 保留 GENERAL_AUTHORING_SCHEMA 及其他元数据。PG 已提交而 Redis finish 失败/TTL 失效时，仍读同一个正式版本。 |
| Apply 后改稿 | 原 form 保存历史及版本锚点；继续生成走原 revise，并冻结精确版本及 snapshot_hash。prepare/generate 之间的基线漂移拒绝；旧 form 与当前画布结构/配置/label 不一致时，也拒绝把旧稿投成新版本。卡片/画布不后台反写旧 form。 |
| 可逆投影 | `project_workflow_cards` 从实际拓扑、精确 pin、输入/encoding/文件提取/merge/body/output 反解；sidecar 只提供可保留的身份及未编码原文。完整重新 assemble，恢复原节点/边 ID，逐项比对图，仅排除 position、frozen_dependencies。保留 label、输出、位置、版本；无 sidecar 也必须证明完整往返，GET 不迁移历史数据。 |
| 复杂图 | 未覆盖节点、边、配置、自定义重试、condition、多能力 body、并行等返回 reversible=false、固定提示和全部节点概要（含 body），不返回可覆盖式 cards。保留原图，PUT 拒绝。 |
| 卡片读写 | 新 `GET/PUT /workflow-v2/skills/{skill_id}/versions/{version_id}/cards` 是 owner/admin 的未发布草稿接口；正式详情仍沿既有授权接口。PUT 在原 skill_versions 行锁中同时核对 draft ETag/cards hash，服务器编译后调用原 autosave，再写 sidecar，调用方同一事务提交；任一步失败全部回滚。已发布版本拒写。 |
| 新建能力往返 | 父 generation_json 的 workflow_return_contexts 保存 opaque context、source_revision、step_hash、服务器创建的 child form 身份及状态。只预填描述、上一交付物说明、预期输出，不带父文件绑定。关联依赖 child form 的实际 generation→正式 Apply 结果，不能指定任意 child/skill、假称已发布或替换成最新版。 |
| 返回与并发 | complete 核对 parent owner/revision、原 context revision、pending、step hash、精确已发布 call-contract；仅回填该卡 pin，并返回新的平台合同检查（映射尚需调整时保留问题，不伪称可执行）。重复完成/取消幂等；不同版本再次完成拒绝。删卡、父稿漂移不覆盖，409 包含当前父稿、context 和经核验的精确可选新版本。取消不修改卡片或 revision。 |
| 浏览器 adapter | `api.ts` 增加 union/薄 API 类型；`workflow-return-adapter.ts` 只消费 PG 响应恢复 pending/completed/cancelled，检查精确 pin，拒绝旧 revision/异父稿响应覆盖。没有 localStorage 永久稿或新增用户入口。 |

共用 capability/catalog 与 session/Apply 的模型资格仍是原政策；workflow prepare 无资格 ready 要求，generate 不绕资格。没有修改模型、预算、并发、发布证明、runtime/executor、证据门或 CompletionReceipt。

## 验证

实施前既有定向回归：70 项通过（forms service/compile PG、workflow cards unit/PG），包括 material/table/encounter 三类 ability 生成回归。

最终新增 PR3 定向套件：28 项通过，0 失败、0 错误、0 跳过。其中包含：旧 JSON 无 mode 的 ability 链路、incomplete 保存/跨连接读取/owner/CAS、workflow prepare/generate/精确 manifest/无模型、真实隔离 Redis finish 丢响应与过期恢复、并发 prepare/generate、伪造 candidate/sidecar 拒绝、图+meta 回滚和并发保存、published 拒写、基线漂移、旧 form 不覆盖画布、无 sidecar/原 ID/位置还原、复杂图提示、新建能力精确旧版本/未发布拒绝/父稿并发/删卡/取消/重复返回、API 403/404/409/422，及 DOM/API adapter。

说明：测试 child 的已发布状态是合成 fixture 在测试库中设置的，不代表真实模型试跑/发布链通过；PR3 没有执行真实模型、浏览器产品走查或端到端发布。真正产品交互、试跑与发布闭环属于 PR4–5。

最终执行结果：

- `scripts/acceptance/run_platform_acceptance.sh`：**1815 项通过，失败 0、错误 0、跳过 0，退出码 0**；manifest 仅末尾追加 PR3 新组，已比较之前所有组与顺序完全不变。
- `scripts/test-all.sh`：**退出码 0**；后端 unittest 共 14,138 项，失败 0、错误 0，既有条件跳过 114 项；HMAC proxy **3 项通过**。条件跳过包含 opt-in 集成、缺本地真实数据、退役 Python 路径和 sandbox 中不可用的 OS 进程元数据；本 PR 未新增 skip。平台 manifest 验收仍为零跳过。
- `test_workflow_v2_studio_projection`：**21 项回归通过**。上一轮全量唯一失败是旧路由清单未列入新增的两条 cards 路由，已明确补齐预期后完整重跑；生产代码未因该失败修改。
- `npm run test:workflow`：通过，包含旧画布/会话/运行/发布及相关 DOM 回归。
- `tsx src/lib/authoring-form-api.test.ts`：6 项通过。
- `tsx .../workflow-return-adapter.dom.test.tsx`：4 项通过。
- `tsc --noEmit --incremental false`：通过。
- `git diff --check`：通过。

预检曾因工作区缺少 agent-runtime 的 ajv 依赖失败；临时软链主仓 agent-runtime/node_modules 后，该 Node 合同检查复测通过。没有修改依赖版本或安装包。

最终平台验收日志：`/tmp/authwf-pr3-final-acceptance.log`；PR3 定向日志：`/tmp/authwf-pr3-final-focused.log`；路由回归日志：`/tmp/authwf-pr3-router-retest.log`；全量重跑日志：`/tmp/authwf-pr3-final-test-all.log`。上述最终平台验收、完整 test-all、相关 TS 与 tsc 均已执行通过。

## Now / Later / Not needed

Now 已实施：共用持久化、确定性 workflow 分支、可验证 Apply sidecar、可逆/只读投影、原版本双 CAS、宿主往返上下文与薄 adapter。

Later：PR4 填写页与正式导航/发布回调交互；PR5 分步试跑、发布确认、正式详情/运行；PR6 AI 批注。这些没有提前接入或宣称上线。

Not needed：新增表/列、平行表单系统、永久 Redis 域、运行器、全平台协议、模型/预算/证据政策变更、服务重启、真实模型或 SSH、commit/push。禁止的模型/provider 与停用工具均未选用或调用。

## 交付与清理

生产改动 owner：共用 authoring_form schema/service/assembler/compile、general_authoring session/Apply/API、workflow_cards_service、workflow_form_service、workflow_cards_draft_service、workflow_v2_studio API；前端仅 api.ts 与 return adapter。测试新增 workflow_form unit/PG/frontend、adapter DOM；旧 form service 的完整 JSON 断言只补默认 mode 字段；旧 Studio 路由清单只补计划内 GET/PUT cards。验收 manifest 追加新组。

依赖通过临时软链复用主仓 backend/.venv、frontend/node_modules 和 agent-runtime/node_modules；没有安装依赖或修改主仓。测试仅使用独立 `*_test` 库与测试框架私有 Redis、临时 storage。已删除并查询 PG 确认以下三个库均不存在：`authoring_workflow_pr3_20261009_test`、`authoring_workflow_pr3_unit_20261009_test`、`authoring_workflow_pr3_full_20261009_test`。三个临时依赖软链已按创建时的精确目标核对后删除，主仓依赖未修改。测试框架负责其私有 Redis 与临时 storage 的进程退出清理。

连接隔离日志 `/tmp/authwf-pr3-final-acceptance-isolation/database-connections.log` 和 `/tmp/authwf-pr3-final-full-isolation/database-connections.log` 仅记录对应本轮 *_test 库。没有向 pharmacy_review 写入，没有重启日常服务、调用真实模型、SSH、stage、commit 或 push。

最终源码与测试文件 hash 共 20 份与冻结快照一致；报告为第 21 个交付文件。HEAD 仍为基线 SHA，index 无暂存变更，原有 `.codex-out/` 保留。


可复现命令（执行时需要同样的依赖；测试库已按要求删除，test_env 会建立指定的新 *_test 库）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_workflow_pr3_unit_20261009_test \
  bash scripts/acceptance/run_platform_acceptance.sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_workflow_pr3_full_20261009_test \
  bash scripts/test-all.sh
# frontend 中执行：
npm run test:workflow
./node_modules/.bin/tsx src/lib/authoring-form-api.test.ts
./node_modules/.bin/tsx src/components/skill-studio/authoring/workflow-cards/workflow-return-adapter.dom.test.tsx
./node_modules/.bin/tsc --noEmit --incremental false
```
