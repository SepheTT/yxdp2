# PR4：单对象证明、正式发布、批量重绑与启用/恢复

状态：**BLOCKED**。PR4 实现、专项、平台验收与前端检查已完成；`test-all.sh` 被冻结基线中一项独立能力目录漏登记阻塞。仅实施批准计划 PR4；不包含 PR5 页面接线、真实 PPI 迁移或模型验收。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release`，分支 `feat/content-release-general-skills-pr4`。基线 HEAD 与本地 `origin/main` 均为 `47d50ed4933ec2524945404ec9c4b08ad9111e23`（已包含 #806、#811、#819）。既有 `.codex-out/` 保留，未 commit/push、未操作索引。

## 冻结目标与根因

目标：完成 PR3 草稿安装之后的目标端生命周期：目标单对象 saved-version proof → 正式发布并准备精确目标批量 → 完整 V2 proof → 正式启用、回执与安全恢复。完成条件是批准计划中的 PR4 门禁和离线生命周期测试通过，不把 mock 测试计为真实 PPI 迁移验收。

现场因果链：PR3 安装普通版本并重绑资料，但自动批量停在 `awaiting_single_publish`；V2 的正式依赖解析要求子能力已发布，deep_agent 还须 runtime ready。因此必须增加明确的提前发布阶段，不能让两个未发布草稿互相执行。原普通 preview 运行快照缺少启动时内容 hash；仅校对现存版本不能证明“试跑发生时就是这个内容”。

已读 AGENTS.md Decision and Execution Standard、优先开发/架构文档、Skill 创建协议与能力来源索引；使用用户本轮对批准计划 PR4 的明确实施授权，没有新建或改写专业 skill。平台依据是当前 `publish_version/rollback_skill`、V2 compiler/proof matcher、既有 common result submission、单对象 streaming/sync owner 与表格协调器。线上资产/API 库存未重新验证；本轮没有在线业务调用。医学硬判/非硬判 N/A：迁移编排沿用原合同与证据门。

## 实施

- `content_deployment_service.py`：普通 saved-version 验证核对目标 run、owner、skill/version、studio_eval、终态、内容/输入/文件 bytes hash 和宿主 sealed submission。批量还核子 run 的精确 judge、完整 V2 hashes、当前依赖和现有 proof matcher。源 proof 不构成目标证明。
- `prepare_general_batch`：只接部署 ID，要求已验证的精确单对象；维护 fence 与活跃运行检查；先持久化 `publish_pending`，通过原 `publish_version` 正式发布，记录 before/after、actor、generation，再调用批量 owner。pending 只在精确发布版本和持久化 snapshot 可核实后续跑，未证明的 pending 不盲目重发。
- `authoring_table_batch_service.py`：版本化 content-release 分支关闭源 draft 自动生成；显式准备动作读取包内原 graph，递归替换唯一 judge，正式 create/version/compile/freeze。新建目标 backlink；受管升级沿用目标 skill、保留旧版本；同 hash 重放复用精确 batch version。原 authoring 分支维持原行为。
- `activate_content_deployment`：重核单对象及批量证明/依赖；提前发布版本不重复 publish，batch 沿用原正式 publish gate。activation snapshot 记录提前发布与最终发布的 before/after；managed state、receipt、smoke 分属各自提交阶段。提交后响应丢失只续查 smoke；失败不伪造 activated receipt。
- 恢复：沿用原 `rollback_skill`，先单对象再批量，version_label 必须唯一且回读精确 ID。原 gate 不支持、基线无旧版本或标签歧义时进入 `restore_required`，保留 fence、草稿、版本、run、资料和审计；使用原宿主恢复 handoff/evidence/smoke，错误恢复证据拒绝。新基线没有备份锚点时如实拒绝 handoff，不 SQL 改发布位、不自动归档新能力。
- admin 新路由：`POST /api/v1/skill-assets/content-deployments/{deployment_id}/prepare-batch`。`allowed_actions` 增加 `prepare_batch` 和部分已发布时的恢复动作。仅增加表格 `inspect/preview` 两条精确维护路径，未放开批量 start 或业务前缀。
- 目标支持集合新增 `content_release_general_skills_v1`；普通候选和前端入口仍属于 PR5。

数据变化仅使用既有 `result_json`、`target_refs_json`、`proof_refs_json`、`skill_version_snapshot_json` 和 activation snapshot。无新表、列、索引或 request-time DDL。测试初始化全部使用 #805 统一 `init_db` owner。

## 计划外改动

1. `skill_run_service.py` 和 `general_task_service.py` 的两处启动快照加入仅匹配 `content_release_general_install/v1` 的目标 proof stamp。正式 workflow streaming 会进入 sync owner，后者会重写 snapshot；只加 streaming hook 会丢失 proof。完整 mock 表格 preview 已复现并验证两处均需接线。非 content-release 版本返回 no-op；不改模型、预算、runtime 权限、证据或 completion gate。
2. `general_skill_release_codec.py` 的 batch 投影新增 `authoring_bundle.authoring_meta` 宿主字段归一化，与单对象投影一致。原 V2 owner 自动写入 provenance 曾导致 `general_batch_target_content_drift`；修复只排除既有宿主字段，不忽略业务内容。
3. `_mark_content_install_failed` 增加提前发布后的阶段判断。原 reconciler 在该阶段失败会解除 fence 并开放重新 install；现在保留 fence 和发布审计，停在 validation_failed。专项回归证明发布前仍按原规则解除 fence，提前发布后保留 fence。
4. PR1/PR3 的“PR4 前不广告/不启用”断言改为 PR4 当前合同；批量测试 fixture 采用唯一名称并去掉重复闭包项，以支持同库多测试和升级，不放宽生产碰撞检查。

## 验证

全部测试显式连接本次独立 loopback `*_test` 库，DSN 含 `postgres:postgres`，`YXDP2_TEST_MODE=1`、`LLM_MOCK_MODE=true`；沿用 test_env 的 DB/storage/network 隔离。未写 `pharmacy_review`、未重启服务、未 SSH、未调用真实模型、未改模型路由/预算/证据门。

- 专项最终回归：130 项通过，0 失败、0 错误、0 跳过，21.623 秒。日志 `/tmp/content-pr4-focused-final3.log`。新生命周期模块 43 项；其余覆盖既有 deployment、PR3 安装与 codec。
- 新模块覆盖错 run/owner/version/purpose/终态、内容和材料漂移、假 success/缺 submission/源 proof、发布 gate 拒绝、deep runtime 非 ready、nested judge、V2 step test/依赖 hash、真实子版本、升级、同 hash 重放、活跃运行、generation 失效、发布事务失败、提交后回执丢失、batch 创建/试跑失败、activation 失败、smoke degraded/retry、原 rollback/标签歧义/拒绝、复用资料保留与恢复证据/真实状态不一致。
- 正式 mock 执行：单对象 streaming 启动、宿主 submission 和持久化终态；完整两对象表格 preview 使用正式 compiler、协调器、table preparation、child dispatch、子 run 和 full-workflow proof，只 mock 模型文本。PG 构造的其他 sealed run fixture 用于生命周期/故障矩阵，不当真实模型执行证据。
- `offline_manifest.json` 在文件末尾追加新默认组，无私有资料依赖。
- 平台验收最终结果：1958 项通过，0 失败、0 错误、0 跳过，350.895 秒，退出码 0。日志 `/tmp/content-pr4-platform-acceptance-verified.log`。启动前 `pg_stat_activity=42`。早期一次运行在补齐发布后 reconciler fence 回归前主动停止；另一次 1958 项运行仅前端依赖解析失败 1 项（ESM 未从 NODE_PATH 解析到 `@testing-library/react`），临时软链主仓 `frontend/node_modules` 后原组 4 项通过并完整重跑验收。两次均不作为通过证据。
- `scripts/test-all.sh`：14278 项，0 失败、1 错误、114 项既有条件跳过，861.254 秒，脚本退出码 1；**未通过**。启动前 `pg_stat_activity=30`。唯一错误为 `test_runtime_capability_catalog.PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail`，缺 `frontend_navigation/agent_admin.structured_create`。日志 `/tmp/content-pr4-test-all.log`。PR4 新模块在全量中通过；114 跳过包含私有历史资料、显式 PG opt-in、真实 sandbox 和退役轨道，不算已验证。本轮未遇到 too many clients。
- 因 backend 阶段退出码 1，test-all 未进入其 HMAC 阶段；另行执行同一 HMAC proxy 测试，3 项通过，0.15 秒。日志 `/tmp/content-pr4-proxy.log`。这不能替代整套脚本通过。
- 两道全量套件始终串行；每次启动前检查 `pg_stat_activity`，未在 ≥60 时启动全量，不因连接争用改代码。
- 无前端产品文件修改；`npm run test:skill-assets`、`npm run test:table-review`、`tsc --noEmit --incremental false` 均退出码 0；既有失败前端组修正依赖后 4 项通过。日志 `/tmp/content-pr4-{npm-skill-assets,npm-table-review,tsc,frontend-deps-check}.log`。平台原前端组使用 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。

## 唯一剩余阻塞与待确认动作

冻结基线已经存在 structured_create 导航，但能力目录没有对应登记。独立进程只运行该 1 项测试也报同样的 `uncovered catalog source keys`，排除 PR4 测试污染：`/tmp/content-pr4-catalog-baseline-repro.log`。

最新 main 的 #822（精确 commit `37febb8438bcf63700f291662e391ddee6af3672`）已修复此问题：只在 `scripts/build_runtime_capability_catalog_policy.py` 添加 2 行、`backend/app/services/runtime_capability_catalog_policy.json` 添加 16 行，登记已有导航的 support 元数据，不新增 runtime 权限、模型、预算或发布门。完整已审读 patch 保存 `/tmp/content-pr4-catalog-baseline-fix.patch`。该 patch **尚未应用**。

AGENTS.md Decision and Execution Standard 第 5 条要求："Before ... crossing into another runtime/UI/Artifact/governance area ... obtain explicit user approval." 因这两个文件属于目录治理，本轮通过确认工具询问是否允许仅同步已合并 #822 的这 18 行；未收到明确答复，因此没有擅自扩展改动。确认后需要重新建立本次依赖软链和独立测试库，应用精确 patch、验证目录回归，再串行重跑平台验收与 test-all；不能用本报告把后续运行写成已经通过。

## 收尾与边界

Now：PR4 生命周期、比例适当的离线证明及规定门禁。

Later：PR5 页面接线、隔离目标真实 PPI 单对象/三对象模型试跑、Excel 与专业合同验收、真实目标路由资格。mock 不证明这些条件。

Not needed：DDL、新 runtime、未发布 child 执行权限、模型或预算修改、额外平台化、真实资产修改、服务重启、commit/push。

全量测试期间共享 `origin/main` 被其它任务更新至 `59f796acd18c25da53af20bd2f987a8a38e2b6cf`（#820–#823）。已实读增量文件清单：与本轮生产 owner 无文件重叠，共同文件仅 `offline_manifest.json` 末尾新增组，集成时需保留全部组。本工作区 HEAD 仍为冻结基线，未擅自 rebase/merge；验证结论只覆盖该基线加本 PR4 diff，不宣称验证了后续 main 组合。

本次 5 个独立测试库已删除：

- `content_general_pr4_20261009_test`
- `content_general_pr4_acceptance_20261009_test`
- `content_general_pr4_acceptance_final_20261009_test`
- `content_general_pr4_acceptance_verified_20261009_test`
- `content_general_pr4_full_20261009_test`

删除前本轮库连接数为 0；通过维护库 `postgres` 按精确名称 DROP，无 FORCE、无终止会话；删除后 `pg_database` 中剩余数为 0。未清理其它任务的数据库。

核对目标后已移除本轮 `backend/.venv`、`agent-runtime/node_modules`、`frontend/node_modules` 三条软链，确认均不存在且非 symlink；主仓依赖目录未改、未安装依赖。`.codex-out/` 保留。`git diff --check` 通过，索引为空，HEAD/分支未改；未 commit/push、未重启服务、未写 pharmacy_review。
