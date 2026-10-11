# 已发布批量流程并发 3 → 4：运维脚本验证报告

**READY — 本机独立临时数据库完成真实完整图试跑和正式发布；中间机尚未执行。**

日期：2026-10-11。代码基线：`95f2d7afc671d0d46c354fdf772fbf33e1754e53`，分支 `ops/workflow-concurrency-bump`。

## 目标、边界与验收

唯一目标：通过既有版本生命周期，把源版本 `review_objects.config.max_concurrency` 从 3 改为 4。成功条件：新版本自身、同一 owner、终态成功的 `studio_eval/full_workflow` 试跑通过正式发布门；发布读回仅有该定义值变化，冻结依赖不变。

不创建新 skill，不改变 PPI 判断规则、模型路由、知识绑定、运行轨或证据机制。判断范围/临床正确性评估 N/A：本次验收版本发布链路，不把单行合成样例当医学效果或四路吞吐量证明。复用 `workflow / code_block_v1 / native_json / general_workflow_v2`；所有脚本操作走 HTTP API。接线已由任务授权，不增加平台机制或修改生产文件。已读 `AGENTS.md` Decision and Execution Standard、最高优先级架构文档及 skill 创建协议，并现场查询源版本、冻结子版本、API 和服务 owner。

Now：脚本、隔离验证、报告。Later：中间机由运维运行。Not needed：生产代码修改、并发压力测试、新服务、模型切换、发布门豁免。

## 交付与使用

脚本：`scripts/ops/bump_workflow_iteration_concurrency.py`。Python 3.9+，仅标准库；可直接通过 stdin 送入 backend 容器。凭据仅读取环境中的 `STUDIO_USER/STUDIO_PASS`。不会打印凭据、服务响应体、模型输出或表格内容；输出为 JSONL：ID、状态、计数、hash、唯一 diff 和计划步骤。

参数：

| 参数 | 含义 |
|---|---|
| `--api-base` | 默认 `http://127.0.0.1:8000/api/v1` |
| `--skill-id` / `--source-version-id` / `--node-id` | 精确源版本及顶层 iteration |
| `--concurrency` | 整数 1–4；本任务用 4 |
| `--run-id` 或 `--file-id` | 二选一：已保存输入的历史 production run，或服务器已有单行表格 |
| `--sheet` | 文件模式可指定 sheet；默认第一张表 |
| `--dry-run` 或 `--execute` | 必选且互斥 |
| `--run-timeout` | 默认 1200 秒；超时对本次 preview 发取消请求并停止 |
| `--poll-interval` / `--http-timeout` | 默认 2 秒 / 30 秒；流读取使用试跑超时 |

前提：登录用户必须是该技能的 owner（仅有 admin 权限不能替代同一 owner 的试跑证明）；源版本仍为当前已发布版本；运维期间避免同时编辑/发布该技能。脚本在发布前检查源定义和当前发布指针的漂移，正式发布事务再次检查依赖、模型与证明；现有 API 没有针对“预期当前版本”的条件发布参数，因此这不是全程独占锁。

中间机确切命令模板（在服务器宿主机已有本脚本文件、已有环境凭据；填入实际 backend 容器名及该机的单行测试文件 ID）：

```bash
BACKEND_CONTAINER='<实际 backend 容器名>'
WFCONC_FILE_ID='<服务器已有单行测试表格的 file_id>'

docker exec -i -e PYTHONPATH=/app -e STUDIO_USER -e STUDIO_PASS \
  "$BACKEND_CONTAINER" python - \
  --api-base http://127.0.0.1:8000/api/v1 \
  --skill-id 2d78a686-e05c-4500-b2ac-de077d942deb \
  --source-version-id fa660675-a9fc-4cb4-bd22-42e980340fa3 \
  --node-id review_objects --concurrency 4 \
  --file-id "$WFCONC_FILE_ID" --dry-run \
  < scripts/ops/bump_workflow_iteration_concurrency.py

docker exec -i -e PYTHONPATH=/app -e STUDIO_USER -e STUDIO_PASS \
  "$BACKEND_CONTAINER" python - \
  --api-base http://127.0.0.1:8000/api/v1 \
  --skill-id 2d78a686-e05c-4500-b2ac-de077d942deb \
  --source-version-id fa660675-a9fc-4cb4-bd22-42e980340fa3 \
  --node-id review_objects --concurrency 4 \
  --file-id "$WFCONC_FILE_ID" --execute \
  < scripts/ops/bump_workflow_iteration_concurrency.py
```

复用历史输入：将 `--file-id "$WFCONC_FILE_ID"` 替换为 `--run-id '<该机历史 production run_id>'`。读取 `inputs.general_input` 或 `inputs.options._workflow_inputs` 和原 `input_files`，原样重用文件与 mapping；不从可能截断的 input_text 重建，不回放历史内部运行选项、旧 proof、单步/续跑 scope。当前 Studio preview 详情 API 不暴露 saved inputs，因此 Studio 历史 run_id 不在支持范围，使用文件模式即可。历史输入多于一行会在创建草稿前停止；不会擅自截断。

本流程没有已确认的运行时“最多 1 条”参数。脚本使用 `table-review/preview` 实际要求 `objects=1 AND rows=1 AND ready=true`；否则拒绝。文件模式复用产品 inspect 返回的 mapping，支持当前 `file + mapping` 通用表格入口。最终脚本还把 preview 的 `material_hash` 传给已有 `table_material_hash` 冻结检查，防止预览后输入变化。其他输入图不猜测接线，直接停止。

`--dry-run` 会登录、读取版本，并调用只读 inspect/preview，输出计划和差异；不创建版本、试跑或发布。退出码：0 成功，1 执行停止，2 参数问题，130 用户中断。

## 每步的真实 API 与服务

| 步骤 | API | 现有 owner / 语义 |
|---|---|---|
| 登录/同一 owner | `POST /auth/login`、`GET /skills/{id}` | `auth.py`；`skills.py`；脚本要求登录 user_id 与技能 owner 一致 |
| 读取精确源版本 | `GET /skills/{id}/versions` | `skill_service.list_skill_versions / _hydrate_version`，保留全部可传输定义及不可传输字段的继承检查 |
| 检查一行一对象 | `POST /skill-runs/table-review/inspect`、`.../preview` | `table_review_entry_service.inspect_table / preview`；`user_table_review.read_material` |
| 历史输入 | `GET /general-tasks/{run_id}` | `general_task_service.get_general_task` 的 persisted inputs projection；只支持可读 production run |
| 新草稿并编译校验 | `POST /skills/{id}/versions` | 产品画布同一 `CreateSkillVersionRequest → create_skill_version → compile_workflow_v2_for_version(freeze_dependencies=False)`；携带源冻结依赖，仅改一个值 |
| 只读重新编译/校验 | `GET /workflow-v2/skills/{id}/versions/{new}/publish-readiness` | `general_workflow_v2_studio_projection.build_workflow_v2_publish_readiness`，真实 compiler 重新冻结并回滚；试跑前只允许 `workflow_v2_proof_required` 阻挡 |
| 完整图试跑 | `POST /skill-editor/{id}/versions/{new}/preview-stream` | `skill_test.api_preview_saved_version → stream_skill_run(run_purpose='studio_eval')`；不传 selected/resume scope；保持流连接并丢弃文本 |
| 轮询终态 | `GET /skill-editor/previews/{run_id}` | owner-scoped persisted Studio projection；必须 success、ended_at、确切 new version、studio_eval |
| 证明/模型路由 | `GET .../publish-readiness` | `assert_workflow_v2_publish_proof / match_workflow_v2_proof_runs`；本版本、owner、full_workflow、三 hash、当前 resolved_model_snapshot |
| 正式发布 | `POST /skills/{id}/publish`，仅 version_id/release_note | `skill_service.publish_version` 在事务内重新编译、冻结并查询同一 proof gate；不发送 proof 标志或客户端 run_id |
| 读回 | versions、`GET .../{new}/draft` | 当前仅新版本 published；源定义不变；三 hash 读回 |

**不能调用旧的 `/skills/{id}/compile` 当作 Workflow V2 编译入口**：当前 `compile_version` 面向规则 DSL，会改写 compiled_dsl。脚本使用新版本创建路径的真实 V2 compiler 和只读 readiness，不修改源版本。

定义比较：逐字段递归检查 compiled_dsl（包括整个 frozen_dependencies）、schemas/configs、authoring/runtime bundles、规则、协议、pack_format、launch contract、不可写继承字段和资产引用，只允许 `compiled_dsl.nodes[iteration_index].config.max_concurrency` 一处不同。版本 ID、label、created_at、发布状态/注记、validation/proof/snapshot 等版本生命周期字段另行验证，不算流程定义变更。API 规范化或继承引起其他定义变化时，在试跑前拒绝。

失败即停止，不删除源/新版本，不自动重试建草稿、试跑或发布。HTTP 错误只输出阶段和静态原因，响应体可能带输入故不回显。试跑超时/中断会尝试取消本次 run；取消未确认会输出 run_id。传输错误可能是“服务已写成功但响应丢失”，必须按已输出 ID 和 Studio history 查证后决定重试。发布后读回异常也停止，不自动做二次发布。

## 隔离验证证据

未使用公共库的 public schema 做写入。创建了**独立数据库** `wfconc_a62dc6737af2`，该测试库自己的 public schema；API 为 `127.0.0.1:18084`。临时 FastAPI harness 仅挂载原 auth/skills/skill-editor/workflow-v2/skill-runs/files/general-tasks router，使用原依赖与服务，不启动主应用的 startup repair、worker 或 scheduler。生产 8000/3000 未操作。

模型配置全部经主仓 `scripts/dev/run-with-local-env.sh` 加载；仅覆盖测试 PG 数据库、临时 storage root 和测试连接池大小。不改变模型或 endpoint。复制两项技能及其版本、配置/用户/模型注册表、8 项知识依赖和 3428 个检索 chunks；不复制病例、就诊或生产运行数据。知识来源是只读依赖；新文件、运行、审计与发布快照均写测试库或临时 storage。

现场选中版本：

| 事实 | 值 |
|---|---|
| 本地技能 | `2542306c-bae9-4efe-8aba-0aaeb270c51a` |
| 源已发布版本 | `15c179fa-7fe1-4fc6-b68c-63b7615edbb4` |
| 冻结 PPI 子技能 | `3bf06e57-fdab-41a1-9e67-190650b90d08` |
| 冻结 PPI 子版本 | `0d2b9708-8c18-43ce-8f5f-899786cefbff` |
| 测试文件 | `d215ebc3-4ead-4edc-ba98-bb55b412517a`，1 行合成输入 |
| 新发布版本 | `d9173dbf-de41-4e00-870f-2949182bc022` |
| 父试跑 | `1c6acc7b-d7b7-4ae8-bbc2-f609d8d59f8d` |
| PPI 子试跑 | `e6378b5c-f7bf-4a3d-89a2-9d26b919847c` |
| owner | `0e4039da-86f6-4705-8017-c33d7a84a8d7` |
| 状态 | 父/子 success；studio_eval；完整图 full_workflow |
| 父耗时 | `122758 ms` |
| 调用审计 | **25 个 HTTP 调用、25 个 logical call、0 重试，25 个 HTTP 200** |
| 发布定义 diff | 1：`review_objects.max_concurrency: 3 → 4` |

任务提到的本地库存数量未作为事实继承；现场查询实际筛选到上述一个明确冻结 `0d2b9708…` 的已发布版本，足够本次验收。

实跑命令：

```bash
python3 scripts/ops/bump_workflow_iteration_concurrency.py \
  --api-base http://127.0.0.1:18084/api/v1 \
  --skill-id 2542306c-bae9-4efe-8aba-0aaeb270c51a \
  --source-version-id 15c179fa-7fe1-4fc6-b68c-63b7615edbb4 \
  --node-id review_objects --concurrency 4 \
  --file-id d215ebc3-4ead-4edc-ba98-bb55b412517a --execute
```

实跑退出码 0、`published_verified`。该次成功后扩展了继承字段比较、加入已有 material-hash guard，并延长流读取 timeout；最终文件重新跑了离线测试，并对真实已发布数据及 preview hash 做只读验证，未重复消耗模型调用。新增 guard 的整次真实模型运行未重跑；已有 preview/material hash 已现场匹配。

三种发布 hash 已与父 run 的 host proof 逐一核对，且调用真实 `match_workflow_v2_proof_runs` 读回匹配该 run，证明当前模型路由一致：

```text
execution_definition_hash = af7818606e6b2bd9667790083c45e913091353ab95d8f82d289d51573c784b8a
dependency_manifest_hash  = 10ddd2188b9f43f721629f48dfe14cb819e3f49473f838b5f3fb76239b3fdc9a
input_schema_hash         = f252771d089ca9e81880be99efd1a997eec5b972d6df8d4a8476890667f0c01f
resolved_model_snapshot_hash = de5cc423e8f7b8d518de80470f04f9b9897f539f5fe9fa9d26c13b77dd79f6a5
```

负向实测：

- 创建相同定义但无自身试跑的草稿 `0851e5dc-9af6-409d-84c4-00820c7a5fdc`，readiness 为 definition_valid=true / publishable=false / workflow_v2_proof_required。实际正式 publish 被 4xx 拒绝；未复用另一个版本的成功 proof。
- 测试库的源旧版本没有复制历史 proof。调用正式 rollback 也被 4xx 拒绝；当前发布指针保持新版本。两项负测没有模型调用。
- 本机正式库重新只读核查：源版本仍 published 且并发 3；两个新版本 ID、父/子 run ID 均不存在于正式库。

离线验证：

- 最终脚本临时 unittest：**15/15**。覆盖成功、dry-run 不写版本/运行/发布、owner 错误、多行拒绝、冻结依赖变化、其他字段变化、失败/非终态运行、proof 拒绝、发布后 diff、历史输入原样复用且不回放内部 options、无效 node/相同值、禁用 provider 冲突、URL 内凭据拒绝、HTTP 错误隐私。
- 仓库现有 `backend.tests.unit.test_workflow_v2_publish_proof`：**50/50**，覆盖三 hash、owner、完整图 scope、模型路由漂移和正式回退路线的 gate。
- 最终脚本 AST 语法检查通过。脚本 SHA-256：`d10d1a6f99ba6ddbde7e797e560cc1651227a3ffd7203525f5bf09b190d1dcf5`。

临时测试代码/原始日志不进入交付；只交付脚本与本报告。本次创建的两个临时数据库（包括首次复制失败留下的空测试库）均已删除；报告保留脱敏 ID/hash 证据。隔离 API 进程 PID `27095` 在 `127.0.0.1:18084` 仍残留：沙箱拒绝 SIGTERM，不能在本会话清退；数据库已移除，不能继续运行测试。可在宿主机核对该 PID 仍为本次 uvicorn 后执行 `kill -TERM 27095`。临时 storage/log 仅在 `/tmp/wfconc-*`，不属于交付。单行验证证明可发布并发值 4，不证明四对象同时运行的性能。

## 中间机时长、调用量与回退

预计一次单行执行 **2–5 分钟、约 25 次模型 HTTP 调用**，依据本地 123 秒/25 次；服务器路由、知识依赖或失败重试不同会改变结果。默认 20 分钟超时。dry-run、草稿、readiness、发布本身不产生模型调用；耗费来自 PPI 子运行。本次真实调用总数 25 ≤ 40。脚本不人为修改子技能预算，也没有全局“40 调用硬停” API；本地 40 上限通过单次运行及审计核对满足，不承诺中间机故障重试也固定不超过 40。

正式回退有两条现有路径，均保留发布门：

1. **推荐精确版本恢复**：同一 owner 重新对源版本 `fa660675-a9fc-4cb4-bd22-42e980340fa3` 使用单行输入完成 Studio 完整图试跑（若当前 hash/模型仍匹配既有成功 proof，可复用该源版本自己的 proof），再 `POST /api/v1/skills/2d78a686-e05c-4500-b2ac-de077d942deb/publish`，body 为 `{"version_id":"fa660675-a9fc-4cb4-bd22-42e980340fa3","release_note":"Restore original iteration concurrency 3"}`。读回该旧版本 published/max_concurrency=3，当前发布指针回旧版本；新版本保留为历史版本。
2. **既有 rollback API**：`POST /api/v1/skills/{id}/rollback`，body `{"target_version":"<源版本的精确 version_label>"}`。这里 target_version 是 **version_label，不是 UUID**。`rollback_skill → assert_workflow_v2_publish_route` 会重新编译、冻结并验证同一 proof；旧版本没有有效证明或路由已变时同样拒绝。

不能用 SQL 改 is_published、伪造 proof、删新版本或绕过 gate 来回退。源版本从不改写定义；正常发布按产品语义把旧版本 is_published 置 false。

最终范围：无生产代码变化，无主仓写入、git 写操作、SSH、commit/push；既有 `.codex-out/` 未动。中间机版本和环境未直接访问，执行前 dry-run 会现场确认其精确源版本与单行输入。
