# 能力运行与结果页改造：第 1 批后端报告

日期：2026-10-26。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-runui1`；分支：`feat/run-ui-batch1`；HEAD 保持 `9d27c62f6fd0c18ba4c218f00763ecfbdef71eec`。

已实现 A、B 后端及入口 helper、C/D/E/F 后端。内容发布病历壳运输已核实，现有机制不能仅补钩子完成，本批按授权保留缺口。标准后端全量测试受沙箱限制，不能宣称通过。

完整读取 plan v2、codex-verify-v1 和 Skill 创建协议，沿用户已确认接线实施；没有创建业务 Skill 或修改线上资产。未读取环境密钥文件，未修改主仓文件，未提交、推送或切换 Git 状态，未调用模型供应商。原有未跟踪方案与设计文件保留。

## 完成情况与接口锚点

| 项 | 完成情况 | 锚点（相对仓库根） |
|---|---|---|
| A 壳识别 | 新增唯一 `platform_batch_wrapper_child`；病历复用 `fixed_batch_child`；表格要求反向登记的壳/子技能精确版本、合格图及冻结 judge 身份一致。作者自建、调用同一 reviewer 的流程仍显示且可编辑。 | `backend/app/services/platform_batch_wrapper.py:5` |
| A 列表 | 在计数、筛选和分页之前隐藏已发布的平台壳；草稿不隐藏，运行资格解析的 runtime_map 保留。卡片新增 `processing_targets`，值为病历/表格/文档/文字列表，来自输入声明及现有批量意图。 | `capability_library_service.py:510,650`；`schemas/capability_library.py` |
| A 跟随发布 | 复用原草稿生成器；生成和重试均尝试正式发布。正式发布前及重新编译冻结后重新验证固定图、反向登记、刚发布的精确子版本和无外部写入；只有此例外放行普通成员的管理员限制。 | `authoring_record_batch_service.py:25,54,58`；`general_workflow_v2_service.py:3656,3716`；`skill_service.py:3217,3282` |
| A 失败隔离 | 单份仍先提交，壳另事务；发布门禁拒绝时回滚壳发布保存点，保留草稿并给重试提示；其它生成异常仍由原独立事务隔离，不撤销单份。 | `backend/app/api/v1/skills.py:3384` 附近的 `_try_record_batch_draft` |
| B 入口 | 普通非 case 能力不再返回 chat shell；dedicated target 改为带精确 `skill_version_id` 的 run_page，表格附件入口保留。inline 自动选用规则不变，Default Agent Chat 自身保留普通对话语义。 | `skill_service.py:793`；`default_agent_capability_service.py:34,92`；`frontend/src/lib/skill-launch.ts:15` |
| C 列表 | 新增 `location`、`encounter_time_from/to`、`ready_only`、`skill_id + ran=yes/no`、`ids_only`；保留用户范围、active/voided、搜索及合并病历口径。日期区间反向、ran 缺少 skill_id 返回 422。 | `backend/app/api/v1/patient_records.py:314` |
| C 最近运行 | 历史接口与列表共用正式运行条件；一次查询覆盖全部合并家族，按当前用户可见权限取该能力最近项，含病历批量子运行，不含试跑和单份内部子任务；失败/取消也算已跑。每行 `latest_skill_run` 分开返回时间、状态、结论、版本。 | `patient_record_run_access.py:56,64`；`patient_records.py:423,1059` |
| C 全选 | 筛选在分页和 300 上限之前执行；`ids_only.items` 返回可运行项的 encounter_id/version_id，另有 `total`、`selectable_count`、`returned_count`；复用现有 default_run_ready，不另造 facts 门槛。 | `patient_records.py:1077` |
| D 详情 | 新增 `capability_name`、`capability_skill_id`、`capability_version_id`、`capability_version_label`、`operator_display_name`、`object_display_name`。病历显示确认后的名称和住院号，缺住院号时复用既有身份说明；文件显示文件名，表格父运行读取冻结输入文件。 | `skill_run_router_service.py:863`；`schemas/skill_runs.py` |
| D 批量身份 | 从实际执行壳版本的冻结 check_record/judge 依赖解析单份能力及精确版本；保留原 skill_id/skill_version_id/primary_skill_id，并补 `wrapper_skill_id/wrapper_version_id`，不拿最新发布版本替代。 | `skill_run_router_service.py:863` |
| E 过程 | 依顺序修 display 键、共享调用 ID、参数白名单、progress 投影；查询标题补中文名和已有可见 query。同名工具、重复 provider ID 的多次调用使用不同宿主 ID，各自开始/结束一致。 | `tool_runtime/patient_record_tool_catalog.py:30,54`；`deep_agent_tool_runtime_service.py:5657`；`skill_run_router_service.py:1212,1226` |
| E 参数边界 | 仅绑定病历单份工具集启用值投影：read_original 的 page_no 为正整数；search 的 keywords 最多 20 项、每项 80 字、总计 400 字，其余参数只存名称。材料层额外 trace 也复用白名单；其它 progress 参数仅投影已有可见 query，不暴露命令路径。批量父不汇总子查询词。 | `patient_record_tool_catalog.py:30,217`；`material_blocks/skill_input.py:1134` |
| F 用时 | 病历 summary 与通用批量行均补 started_at/ended_at/duration_ms，取自对应 child；无数据返回空值，不以父耗时推算，不显示无权查看病历的用时。 | `batch_check_service.py:500,611`；`skill_result_view_service.py:153,219` |

除表中带完整路径的项目外，服务文件锚点均位于 `backend/app/services/`。

未添加索引、迁移或历史回填。最新运行查询沿已有绑定、skill_id、parent_run_id 关联及索引设计；无法连接数据库，未取得 EXPLAIN，不作线上性能已验证的结论。扩展筛选为保证 readiness/合并确认值计数准确，会在分页前调用现有病历投影，其大数据量耗时尚未实测。

## 文件清单及原因

18 个后端生产文件、1 个前端 helper：

| 文件 | 修改原因 |
|---|---|
| `backend/app/services/platform_batch_wrapper.py`（新增） | 集中壳身份判断与处理对象投影。 |
| `backend/app/services/capability_library_service.py` | 在列表统计前隐藏壳，同时保留运行解析条目。 |
| `backend/app/schemas/capability_library.py` | 在公开响应中保留 processing_targets。 |
| `backend/app/services/authoring_record_batch_service.py` | 接入可重试、保存点隔离的跟随发布。 |
| `backend/app/services/general_workflow_v2_service.py` | 正式证明门禁重新验证精确病历壳例外。 |
| `backend/app/services/skill_service.py` | 收窄管理员例外，并统一普通手工入口。 |
| `backend/app/api/v1/skills.py` | 在单份已提交后返回壳发布失败提示。 |
| `backend/app/services/default_agent_capability_service.py` | 生成精确版本运行页 dedicated target，保留附件批量入口。 |
| `backend/app/api/v1/patient_records.py` | 接入新增筛选、最近运行投影与同范围全选计数。 |
| `backend/app/services/patient_record_run_access.py` | 共用正式运行口径并批量读取合并病历最近项。 |
| `backend/app/services/skill_run_router_service.py` | 补详情显示身份和安全 progress 字段。 |
| `backend/app/schemas/skill_runs.py` | 声明详情新增字段。 |
| `backend/app/services/tool_runtime/patient_record_tool_catalog.py` | 修 display 键名并集中参数白名单。 |
| `backend/app/services/deep_agent_tool_runtime_service.py` | 写入调用关联 ID、保留病历安全参数类型并补查询标题。 |
| `backend/app/services/material_blocks/skill_input.py` | 关闭材料层 trace 绕过白名单保存定位参数的遗漏。 |
| `backend/app/services/tool_runtime/search_skill_kb_tool.py` | 知识检索标题显示已有可见查询词。 |
| `backend/app/services/batch_check_service.py` | 病历批量 summary 查询和行投影补子运行用时。 |
| `backend/app/services/skill_result_view_service.py` | 通用批量行补子运行用时并保持逐份权限。 |
| `frontend/src/lib/skill-launch.ts` | chat/general_run/旧 chat 合同统一进入运行页，case 和默认助手保持各自入口。 |

测试文件：

| 文件 | 新增或修改内容 |
|---|---|
| `backend/tests/unit/test_run_ui_batch1.py`（新增） | 26 个合同测试覆盖壳正反例及列表计数、发布例外、入口、运输限制、筛选/全选、详情、脱敏、progress、批量用时。 |
| `backend/tests/unit/test_record_skill_input.py` | 新增真实工具循环回归：重复 provider ID 不混淆调用，事件与最终 trace 均无非白名单参数值。 |
| `backend/tests/unit/test_deep_agent_runtime.py` | 在现有脱敏测试中增加实际开始/结束 ID 配对断言。 |
| `backend/tests/unit/test_record_skill_path.py` | 草稿幂等与结构资格测试接入发布重试断言，保留先提交、失败隔离和旧门禁测试。 |
| `backend/tests/unit/test_default_agent_capability_action_routing.py` | dedicated target 改断言为精确版本 run_page，保留 inline、权限、交接与旧 fresh 传输保护。 |
| `backend/tests/unit/test_capability_library_service.py` | 普通 chat 合同的 shell 断言改为运行页回退。 |
| `backend/tests/unit/test_launch_contract.py` | 修改普通 chat 合同的手工入口断言，不修改合同本身。 |
| `backend/tests/unit/test_skill_run_service.py` | 更新 run-config 和表格对象技能入口断言。 |
| `backend/tests/unit/test_skill_runs_api.py` | 原详情 API 回归补真实版本/能力名/运行人字段及查询夹具，保留 progress 不泄露路径的断言。 |
| `frontend/src/lib/skill-launch.test.ts` | 6 个测试覆盖旧 shell、合同回退、case、标签和默认助手。 |

没有整文件删除保护测试。B1/G 中属于 chat 页退场、运行页/结果页 UI 的测试本批保留；旧 pinned fresh/new、inline 自动选用及历史读取的测试和实现保留。

## 实际执行的验证

以下命令均在本 worktree 执行。日志与补充 runner 保留在 `/tmp/runui-*`。

解释器校验：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -c 'import app; print(app.__file__)'
```

实际输出本 worktree 的 `backend/app/__init__.py`。

标准定向测试：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_run_ui_batch1 backend.tests.unit.test_record_skill_path backend.tests.unit.test_skill_runs_api -v
```

初始化在 `isolated_redis.free_tcp_port -> socket.bind` 失败：`PermissionError: [Errno 1] Operation not permitted`。退出码 1；业务用例尚未加载，0 项通过，不记为测试通过。日志：`/tmp/runui-standard-targeted-final.log`。开工时执行的 `backend.tests.unit.test_table_batch_first_follow -v` 同样被此处阻塞。

标准全量测试：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

最终输出 `Ran 4 tests; FAILED (errors=4)`，通过 0；四项均为加载错误：`unittest.loader._FailedTest.integration`、`skill_templates`、`support.test_env`、`unit`。原因均为上述沙箱 Redis 端口限制，未实际执行全量业务测试；不是“只有四个业务测试失败”。日志：`/tmp/runui-standard-full-final.log`。

补充离线回归使用临时 runner：运行仓库原测试隔离设置，但跳过 Redis 服务启动和数据库建库/初始化，随后拒绝真实数据库/网络连接；用例与断言仍执行仓库原代码。没有为环境修改生产测试或将 PG 用例改成跳过。**这不替代标准全量测试，也不证明数据库接线通过。**

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /tmp/runui-offline-check.py \
  tests.unit.test_run_ui_batch1 \
  tests.unit.test_table_batch_first_follow \
  tests.unit.test_table_batch_versioning \
  tests.unit.test_record_skill_path \
  tests.unit.test_patient_record_tool_catalog \
  tests.unit.test_default_agent_capability_action_routing \
  tests.unit.test_capability_library_service \
  tests.unit.test_capability_library_permission_matrix \
  tests.unit.test_launch_contract \
  tests.unit.test_tool_runtime_observability_redaction \
  tests.unit.test_default_agent_capability_decision_protocol \
  tests.unit.test_agent_capability_selection_control \
  tests.unit.test_tool_runtime_orchestration_tools \
  tests.unit.test_skill_run_service \
  tests.unit.test_workflow_v2_publish_proof \
  tests.unit.test_skill_runs_api \
  tests.unit.test_skill_run_patient_record_result \
  tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner \
  tests.unit.test_record_skill_input.RecordSkillInputTests
```

最终：实际运行 505 个方法，成功 503；1 个断言失败、1 个方法错误，另有 1 个 setUpClass 错误（unittest 汇总为 `failures=1, errors=2`，类初始化错误不计入 505 个方法）。新文件 26 项全部通过，新增病历循环配对/脱敏及修改的工具配对断言通过。日志：`/tmp/runui-backend-final.log`。

因环境无法完成的名字，不能算通过：

- `tests.unit.test_skill_run_service.TestAuthoringResultContractInStream.test_no_tools_valid_output_streams_after_validation`：生命周期检查需要数据库，离线拒绝连接后流返回 error，后续 summary 断言失败。
- 同类 `test_no_tools_invalid_output_fails_and_streams_nothing`：同一生命周期数据库检查先失败，未走到合同验证，后续 error_stage 断言报 KeyError。
- `tests.unit.test_skill_run_patient_record_result.PatientReportSavingPG.setUpClass`：真实 PG 初始化被拒绝；该类以下 14 项全部未运行：
  `test_disconnected_preview_finalizes_after_current_step`、`test_preview_cancel_request_wins_success_and_step_error`、`test_host_report_without_success_receipt_is_not_saved_as_success`、`test_stream_save_reopen_success_and_failed_without_raw_draft`、`test_queued_save_reopen_success_and_failed`、`test_real_receipt_scope_candidates_delivery_hash_and_permission`、`test_deep_agent_gate_runs_before_text_projection_with_fake_model`、`test_non_patient_stream_write_does_not_touch_object_or_status`、`test_authoring_json_does_not_reparse_host_rendered_report`、`test_non_patient_queue_and_finalize_do_not_run_report_gate`、`test_long_rendered_report_is_preserved_by_both_saves`、`test_stream_save_error_cannot_close_as_success`、`test_v03_wrapper_and_partial_ledger_save_reopen_both_paths`、`test_runtime_collects_only_delivered_medication_pages`。

上述环境归因有数据库调用栈依据；未宣称这些测试在正常数据库环境已经通过，也未将它们定为已知基线失败。

前端先执行 package.json 中包含 helper 的 `npm run test:workflow`，退出码 127：worktree 未安装依赖，`tsx: command not found`；未执行到用例。直接复用主仓 tsx CLI 又被沙箱 IPC 的 `listen EPERM` 阻塞。随后在 `frontend` 下使用只读依赖与免 IPC loader，实际执行：

```bash
NODE_PATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules node --import /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules/tsx/dist/loader.mjs src/lib/skill-launch.test.ts
NODE_PATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules node --import /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules/tsx/dist/loader.mjs src/components/capabilities/CapabilityLibraryPage.test.tsx
NODE_PATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules node --import /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules/tsx/dist/loader.mjs src/components/chat/ChatView.capabilitySelection.test.ts
NODE_PATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules node --import /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules/tsx/dist/loader.mjs src/components/skills/SkillDetailPage.dom.test.tsx
```

helper：6 通过、0 失败；技能详情 DOM：34 通过、0 失败；能力列表合同、对话交接两个脚本均通过（脚本未逐用例统计，不虚报数量）。交接测试覆盖精确 skill_version_id 与 file_id 同时保留。主仓依赖仅读取，没有安装或修改。

`git diff --check` 通过；全部修改/新增 Python 文件 AST 解析通过。未执行前端 build、真实发布、真实批量运行、浏览器跨批验收或线上执行计划验证。

## 内容发布接线结论

**现有 codec/deployment 不能运输病历批量壳；不是只缺调用钩子。**

1. `general_skill_release_codec.py:223` 的 `_project_meta` 只识别 table_batch_intent/table_batch_entry，record_batch_entry 会被拒绝，且两类版本键分别是 skill_version_id/version_id。
2. `general_skill_release_codec.py:394` 的批量内容投影只接受唯一 judge 子节点和表格节点类型；固定病历壳 check_record 不满足它。
3. `content_release_service.py:618,663` 的快照补链和源资产收集只接表格；`content_deployment_service.py:2310` 附近调用表格 materializer，后续还有表格专属目标核验/发布证明。

因此只照搬部署钩子会在导出、哈希投影或目标核验处失败。补全需要同时扩展源资产收集、传输合同、精确依赖重绑及部署证明，不属于本批允许的“最小接线”。没有另造发布体系，也没有通过静默丢弃 record_batch_entry 绕过合同。新增运输拒绝测试固定了这项核实结论；导入内容的病历壳不能宣称已接通。

## 偏离与遗留

- 必要补充：增加材料层 trace 的白名单接线。真实循环测试证明原路径另存 source_ref/continuation；不补这 1 处就无法满足本批 E 的“不落库”条件。没有改材料读取、证据裁决或执行内核。
- 验证替代：因沙箱端口/数据库限制增加临时离线 runner；其结果与正式测试严格分开，不修改环境失败测试。
- Now：在允许 Redis/测试 PostgreSQL 的环境重跑标准全量，实测普通成员发布、列表合并/权限/计数与实际查询计划，再决定是否可合并。当前不具备全量通过证据。
- 已报告缺口：内容发布病历壳运输未实现，符合本次“补不了写清原因”的授权边界。
- Later：第 2、3 批 UI、chat 页退场和跨页面浏览器验收；本批未提前修改这些页面。
- Not needed：新索引、历史查询词回填、发布新体系、批量内核和全局 launch_contract 改造均未做。

STATUS: BLOCKED（标准后端全量测试被沙箱 Redis/测试 PostgreSQL 环境限制阻塞，不能给出全量通过及真实发布验收结论）

## 第 2 轮修复

日期：2026-10-26。目标：关闭本轮指定的 9 项测试问题、草稿壳漏隐藏、旧登记壳漏识别和混合格式就诊日期漏筛；完成条件为定向测试全部通过、后端全量只剩允许的基线失败、前端入口 helper 通过。

### 原因、改法与锚点

1. **9 项测试问题分类处理。** 已确认的产品行为更新断言；工具展示越界修生产代码；Node/deep retrieval 项补 worktree 依赖接线；安装流程测试补新增查询的持久化夹具。逐项见下表，没有修改工具 golden 或检索保护断言。
2. **草稿平台壳漏隐藏。** 原列表仅在 `runnable_version.is_published` 为真时识别壳。现在对 runnable、editable/draft 两种版本都检查，在计数、分类、筛选和分页之前隐藏；不删除草稿，不移除 runtime_map 中的运行条目。锚点：`backend/app/services/capability_library_service.py:510`；回归：`backend/tests/unit/test_run_ui_batch1.py:326`。
3. **旧格式登记漏识别。** 原判断把来源证明绑定到了壳版本和 `single_version_id`，病历分支则只有模板资格。现在统一要求：冻结子技能所属技能的任一版本，其 `table_batch_entry.skill_id` / `record_batch_entry.skill_id` 登记这个流程技能；表格仍须 `qualified_definition` 合格且冻结 judge 身份与节点完全一致，病历仍须 `fixed_batch_child` 合格。来源登记不再要求壳精确版本或 `single_version_id`。作者流程仅调用同一 reviewer、登记指向其他流程、其他子技能持有登记、冻结身份不一致等反例均不能隐藏。**这只改变列表识别，不放宽精确版本发布门禁。** 锚点：`backend/app/services/platform_batch_wrapper.py:5,20`；回归：`backend/tests/unit/test_run_ui_batch1.py:48,326`。
4. **就诊时间漏筛。** 原先将文本直接与 ISO 日期字符串比较，中文日期被错误排除。现在 SQL 先去首尾空格、统一年月日分隔符，并校验年月和实际日历天数，再构造 PostgreSQL date 做包含边界的区间比较；空值、未知文本和非法日期在有日期筛选时不命中，不影响未设置日期筛选的结果。测试覆盖 ISO 日期、尾随空格、中文日期、闰日、无效年月日、单侧/双侧区间及列表与 ids_only 一致性。锚点：`backend/app/api/v1/patient_records.py:348`；真实 SQL 回归：`backend/tests/unit/test_run_ui_batch1.py:326`。

### 9 个指定测试逐项处理

以下名称均以 `backend.tests.unit.` 为前缀；最终 9 项全部通过。

| 测试 | 处理与依据 |
|---|---|
| `test_content_general_lifecycle.GeneralLifecyclePGTests.test_single_publish_then_exact_nested_freeze_batch_publish` | **改测试。** 按 plan v2 §0、§2、A，平台壳应隐藏。改验壳不在列表、单份能力仍在；保留原冻结子版本、发布、runtime policy、公开运行目标可运行与业务漂移拒绝检查。锚点：该测试文件 `:102`。 |
| `test_deep_retrieval_post_explain_failure.PostExplainDispatchTests.test_post_explain_transport_regressions` | **环境接线，未改源码或测试。** worktree 缺少 `agent-runtime/node_modules`，补指向主仓对应依赖目录的软链接；原编译产物与原测试执行通过，未修改 transport 限制。 |
| `test_deep_retrieval_tool_deadline_closeout.DeadlineNodeAcceptanceTests.test_compiled_host_closeout_without_model_retry` | **环境接线，未改源码或测试。** 同上；原 Host 超时终止测试通过，未改重试或 closeout 语义。 |
| `test_middle_retest_defects.RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading` | **环境接线，未改源码或测试。** 同上；三类材料的原 Node 消费合同通过。 |
| `test_publish_patient_record_trial.TrialGatePG.test_publish_commits_single_before_generating_real_batch_and_retry_is_idempotent` | **改测试。** 按 plan v2 §3-1、A，将壳预期由草稿改为已发布；保留第二连接确认单份已先提交、重试幂等、所有者和精确冻结依赖检查。锚点：该测试文件 `:239`。 |
| `test_skill_market.TestListingPackageSummary.test_list_installs_includes_package_summary` | **改测试。** 按 plan v2 B，普通手工入口不再是 chat；改验 `preferred_entry_shell is None`（默认进入运行页），保留包摘要断言。锚点：该测试文件 `:525`。 |
| `test_tool_hook_golden.TestToolHookGolden.test_display_started_golden` | **改代码，golden 不变。** 根因是通用 display 层对任何带 query 的工具追加标题，污染了 web_search 等已有展示。删除通用追加，把查询词展示放回知识检索工具自己的 projection。锚点：`backend/app/services/deep_agent_tool_runtime_service.py:2969`、`backend/app/services/tool_runtime/search_skill_kb_tool.py:399,408`。 |
| `test_tool_hook_golden.TestToolHookGolden.test_display_status_golden` | **改代码，golden 不变。** 同一根因；网页搜索的成功、失败和未配置状态恢复原展示，知识检索仍显示查询词。 |
| `test_ui_walkthrough_create_use.InstalledWorkflowTests.test_exact_staging_workflow_becomes_launchable_only_after_content_owner_validation` | **补测试夹具。** 新壳来源查询遇到旧夹具 `conn=None` 报错；为没有平台反向登记的合成作者流程补空查询结果。保留内容所有者验证、可运行及 fingerprint drift 拒绝断言；真实 SQL 来源正反例由新增 PG 测试覆盖。锚点：该测试文件 `:67`。 |

依赖接线只创建 worktree 内的 `agent-runtime/node_modules` 软链接；未安装依赖，未删除或改动 `frontend/node_modules`，未修改主仓文件或编译产物。

### 实际验证

- 定向：依次运行上述 9 个完整测试 ID 与 `backend.tests.unit.test_run_ui_batch1 -v`，**Ran 38 tests in 62.686s，0 failures、0 errors，OK**。其中本批合同测试共 29 项，新增的 3 项 PG 测试使用测试库事务内临时表，覆盖草稿壳、旧登记与日期 SQL。日志：`/tmp/runui-round2-targeted-final.log`。
- 前端：在 `frontend` 执行 `node --import tsx src/lib/skill-launch.test.ts`，**6 passed，0 failed**。
- 业务库只读核对：连接设置 `default_transaction_read_only=on` 并确认生效；规范化后的同一 SQL 筛选 2026-01-01～2026-03-31，active 且未作为合并来源的病历 **5 份**。两份指定草稿版本均未发布且有技能级登记；其中表格草稿及旧已发布表格壳登记的壳版本不同，证实技能级来源判断的必要性。没有写入业务库，也未通过真实发布或页面操作改数据。

- 三份原始快照重放：只读取得指定版本及子技能登记后，用实际分类函数重放；`a96fe9a7-e261-40b0-b7bf-3a82291eeec8`、`6ae4b63b-99a1-45c5-9eae-e1211ba81d4c`、`4226e866-1ca6-4e84-ab33-f8f2e57ecfde` **3/3 识别为平台壳**。重放没有连接业务库；这项证明分类结果，不代替真实页面验收。日志：`/tmp/runui-round2-wrapper-replay.log`。

后端全量在 worktree 根执行原命令：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

实际结果：**Ran 14410 tests in 1021.091s；failures=3、errors=0、skipped=106；退出码 1**。三条失败记录只涉及以下两个已知基线测试方法，没有额外失败：

1. `backend.tests.integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`：两个 subTest 失败，分别为 `generic_name=缺货药注射液 / approval_number=OTHER`、`generic_name=无关药片 / approval_number=REQUEST`；实际 `label_unconfirmed`，预期 `label_catalog_identity_incomplete`。
2. `backend.tests.unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`：一条失败；实际 kb_scope 比原断言多 `file_ids=['ref-1']`。

上述两项按用户提供的 main 基线归类，代码及断言均未修改；没有需要追加 main 对照的额外失败，本轮未在主仓重跑测试。全量日志：`/tmp/runui-round2-full.log`。测试使用仓库隔离引导、测试 PostgreSQL 和私有 Redis；没有用业务库跑测试。

`git diff --check` 通过。分支仍为 `feat/run-ui-batch1`，HEAD 仍为 `9d27c62f6fd0c18ba4c218f00763ecfbdef71eec`；未提交、推送或切换 Git 状态，未读取环境/密钥文件，未调用供应商、外网或其他机器。

### 范围与结论

- **Now：** 本轮指定问题已关闭，定向 38 项及前端 helper 6 项通过，全量没有新增失败。前文“草稿不隐藏”“精确版本来源登记”及“标准全量受沙箱阻塞”的结论由本节替代。
- **Later：** 第 2、3 批前端页面、浏览器整体验收；第一轮已说明的病历壳内容发布运输缺口仍按原授权保留。
- **Not needed：** 未改执行内核、发布门禁、索引、迁移或历史数据，未修两项已知基线失败。

STATUS: READY FOR REVIEW
