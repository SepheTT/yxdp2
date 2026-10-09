# 病历中心院内标签 UI 修复（2026-10-09）

状态：READY（已读入 → 查看已补完；全部要求的自动检查通过，测试库与临时软链已清理）

## 目标与根因

目标是病历中心一次只显示一张列表，院内列表沿用现有组件、对齐、筛选和分页交互；进入病历后返回院内标签。

基线：工作区 `yxdp2-wt-hisui`，分支 `fix/patient-records-his-tab`，HEAD `46c58533769bf029638fd64d74a9ebde654bdcf2`。已有未跟踪 `.codex-out/` 保留，没有提交或暂存。

原实现通过 `showHis` 开关在“我的病历”前插入院内表，导致双表纵向堆叠。院内表用原生 HTML 表格、主按钮和独立分页样式。`safeListReturn` 会通过原来的筛选序列化丢掉标签参数。

## 已完成（Now）

- 使用现有 `Tabs / TabsList / TabsTrigger / TabsContent`，我的病历与院内病案互斥显示；删除标题栏院内按钮。
- URL 使用 `tab=his` 保存院内标签，切换标签写浏览器历史；院内分页使用 `hisPage`，已有我的病历筛选参数保留。
- 无读入权限（viewer / chat_first）隐藏院内标签；上传和批量运行仅在我的病历显示。院内标签不加载我的病历数据。
- 院内列表复用 `Input / Table / TableHeader / TableHead / TableCell / Button`，筛选卡片、左对齐、文字链接操作、空状态、加载状态和分页布局沿用现有列表。
- 病案号输入 400ms 后生效或 Enter 立即生效；就诊日期立即生效；筛选重置院内页码。
- 分页保持现有 API 的每页 50 条；文案为“共 N 条 · 第 x / y 页”，上一页和下一页为描边按钮；超范围页码回到最后有效页。
- 明细为零显示 `0` 与次要文字“无明细”；读入按钮禁用，外围可悬停提示原因，按钮可访问名称同时解释原因。
- 读入仍走原接口并跳到原版本入口，仅携带 `from`；现有上传入口已会在身份确认后跳转详情并透传 `from`，不改 PDF 上传流程。
- 读入失败保留当前行可直接重试；失败重试沿用幂等键，成功后清除。

## 本轮补完：已读入 → 查看

原 `POST /his-records/query` 响应只有 `source_record_id / mc_code / visit_type / visit_date / detail_count / last_read_at`，没有已读入版本 ID。`last_read_at` 来自当前用户的快照读入记录，但无法可靠映射到已有病历，也不能证明对应版本仍有效。

用户本轮转达 Claude 批准新增只读字段，不改变既有字段语义与权限。已在同一响应新增 nullable `last_version_id / last_encounter_id`，不增加表或迁移：

- 以当前用户、同一来源 ID 与机构筛选读入操作，再关联仍为 `active` 且属于当前用户的版本；按读入完成时间、操作开始时间、操作 ID 倒序确定最近有效读入。
- 按现有查看路径校验病历 document owner kind、快照 source/channel 与已绑定 encounter 的用户归属；管理员在这个列表中也只得到自己的读入关联。
- 新字段不指向作废版本；有更早有效版本时回退，否则两个字段为 null。保留原 `last_read_at` 历史时间语义，不以时间戳判断“查看”是否可用。
- 有有效关联：主操作为真实“查看”文字链接。已确认版本直达 `/patient-records/<encounter_id>?version=<version_id>&from=...`；未确认版本进入原 `/patient-records/uploads/<version_id>?from=...`，继续既有身份确认流程。
- “重新读入”进入现有描边“更多”菜单，沿用原读入及幂等重试行为。有历史时间但没有有效关联时仍显示主操作“读入”。
- 零明细未读入行禁用“读入”并提供 hover/可访问说明；有有效版本的零明细行仍可“查看”，菜单中禁用“重新读入”并显示原因。
- 查看、读入、重新读入均保留院内标签和页码；现有详情页返回按钮按 `from` 返回。没有通过病案号猜测关联。

新增后端单测 1 项、PG 测试 2 项，扩充既有响应字段测试；新增院内列表 DOM 测试 2 项，扩充现有详情页 DOM 测试以验证返回院内标签及页码。

## 本轮验证

- 先运行新增 PG/DOM 检查，复现旧实现缺少关联字段和“查看”入口，再补实现。
- 后端定向：`tests.unit.test_his_snapshot_contract` 与 `tests.unit.test_his_snapshot_import_pg` 共 27 项通过。覆盖字段与 null 返回、按当前用户隔离（含管理员）、最近有效读入、确认后 encounter 关联、机构隔离、作废回退与全部作废后不再指向；原 `last_read_at` 不变。
- `npm run test:patient-records` 退出 0；院内列表 DOM 5 项通过，覆盖实际链接及版本参数、返回页码、“更多 → 重新读入”、未确认版本入口、零明细查看与禁用原因、历史时间不能启用查看；详情页 DOM 额外确认返回 `/patient-records?tab=his&hisPage=2`。
- `./node_modules/.bin/tsc --noEmit --incremental false` 退出 0；`git diff --check` 通过。
- `scripts/acceptance/run_platform_acceptance.sh` 最终退出 0：执行 **1454**，失败 **0**，错误 **0**，跳过 **0**；耗时 **277.300 秒**。日志：`/tmp/his-view-acceptance-final.log`。
- 首次完整验收执行 1454 项，失败 1、错误 0、跳过 0；唯一失败是工作区 `agent-runtime/node_modules` 缺失，导致既有 Node 合同测试找不到 `ajv`。临时链接主仓已有依赖后该检查单独通过，随后完整验收通过；未修改 agent-runtime 代码。
- 本轮使用独立数据库 `his_view_20261009_bca1_test`，显式 loopback DSN；入口强制 `LLM_MOCK_MODE=true / MODEL_REGISTRY_ENABLED=false`。原服务与业务数据库不参与测试。
- 定向及两次完整验收的隔离日志均只包含上述测试库，非本机网络访问记录均为 0。最终隔离日志目录：`/tmp/his-view-acceptance-final-isolation/`。
- 独立测试库删除前连接数为 0；删除后查询确认不存在。`backend/.venv / frontend/node_modules / agent-runtime/node_modules` 三个本轮创建的依赖软链已按原目标核对后删除，确认路径不存在；主仓依赖保留。
- 分支仍为 `fix/patient-records-his-tab`，HEAD 未变化、暂存区为空。未进行浏览器或截图验收。

## 上轮验证（补完前）

- 修改前：`npm run test:patient-records` 退出 0。
- 修改后：`npm run test:patient-records` 退出 0；新增 3 个病历中心 DOM 测试，改写 3 个院内列表 DOM 测试，新增返回 URL 单测。
- `./node_modules/.bin/tsc --noEmit --incremental false` 退出 0。
- DOM 已覆盖标签互斥、刷新/历史返回、权限隐藏、上传范围、URL 页码和读入返回地址、服务端 offset 分页、筛选、零明细禁用、共享组件及空/加载/错误状态、读入幂等重试。尚未覆盖无法实现的“已读入显示查看”。
- `scripts/acceptance/run_platform_acceptance.sh` 退出 0：执行 1451，失败 0，错误 0，跳过 0；耗时 290.394 秒。使用独立 `his_tab_ui_20261009_8fba_test`，DSN 显式包含 `postgres:postgres`，`FRONTEND_TEST_NODE_MODULES` 指向主仓依赖。隔离日志只记录该测试库；非本机网络访问记录为 0。
- 浏览器与截图验收由 Claude 负责，未启动浏览器。建议核查 `patient-records?tab=his` 与默认页，确保各仅一张表；核查两页院内分页、零明细 hover、返回标签。

## 边界

Later：Claude 截图验收。

Not needed：新增服务、列表统一抽象、全局样式改造、PDF 上传流程改造、模型调用。

未写 `pharmacy_review`，未重启服务，未调用真实模型，未 SSH，未 commit/push。上轮及本轮使用的测试库和临时依赖软链均已清理；没有未完成的本轮实现或自动验收项。
