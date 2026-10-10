# 流程发布后详情、运行记录与发布反馈修复

状态：READY（6 项修复及本次冻结内容的约定离线验收完成；执行偏差见后文。本工作区未部署，浏览器复验由 Claude 完成）。

## 目标与冻结基线

目标：补通流程模式第 5 步已承诺的发布后详情与运行入口展示；同版本、已授权的试跑与正式运行可查，步骤与输入要求准确，发布反馈正常格式化并自动消失。

完成条件：用户问题 1–6 各有根因与最小修复；后端列表/访问控制与 DOM 回归通过；tsc 通过；平台验收零跳过；自有测试库删除。

- 工作区 `yxdp2-wt-detailfix`，分支 `fix/workflow-detail-runs-and-publish-ux`。
- HEAD 与本地 `origin/main` 均为 `52a0dbf18000b3a24520e4a57e76b50812b6cacb`；未 fetch、切分支或进行 Git 发布动作。
- 已读 AGENTS Decision and Execution Standard、两份优先文档、主仓 `tasks/walkthrough-2026-10-10.md`、流程模式计划及 PR5 报告。
- 未修改并行任务负责的创建表单、流程卡片页、试跑分步结果、发布时间写入等 5 个点；本次只格式化发布成功页已有的时间值。

## 现场证据与逐项修复

只读查询 `pharmacy_review`，测试流程 `b2a4c324-e716-4ccf-b569-6f42119e511e`、版本 `4fdb2cbf-6f41-41cc-b175-9d6c3b219b48`：

- skill 实际为 `skill_kind=workflow`、`skill_category=general`；版本 `runtime_mode=workflow`、`runtime_adapter=workflow`、`format=general_workflow_v2`，已发布。
- `cadcfbe1-f7a8-4020-8525-9307feb52076` 与 `9f9e1011-396f-4708-b80f-3e353dadb37c` 同 skill/version、owner `default`，均 success、internal、无 parent/external run ID；purpose 分别为 `studio_eval` / `pinned_skill_chat`。
- 两次运行都持久保存了同一步骤与固定 child 版本 `69518a4a-f17a-42d9-a748-e05686120127`。
- 开始输入合同已保存 `输入材料`、`type=text`、`required=true`，来源 `workflow_v2_start`。

| 问题 | 根因与因果链 | 最小修复与验收证据 |
| --- | --- | --- |
| 1. 发布门采用的试跑漏掉 | 详情仅按 `skill_category=workflow` 判流程，真实 general/workflow 被当普通能力；读取可变表单 generation 指针，而非已存在的 V2 持久历史接口。不是试跑丢失，也不是发布门问题。 | 详情按 skill_kind、兼容 category 和所选版本 workflow 标识识别，复用 owner/admin `listWorkflowV2TestRuns`。精确版本过滤及 saved preview 二次身份核对保留；列表显示运行短编号；有记录时不再同时声称“暂无试跑”。PG 验证持久试跑不依赖表单指针，DOM 验证真实分类组合及公开读者不查私有试跑。 |
| 2. 正式运行漏掉 | `production_skill_runs_view` 固定过滤 `production_review`；列表、结果、进度、技术事件和底层结果读取均无法读取 `pinned_skill_chat`。只修列表会留下打不开的结果链接。 | 普通列表在 `skill_runs_view` 上明确收录原 production_review 与 internal 的 general/pinned_skill_chat。新增只读 target fallback，结果序列化显式允许这类运行，其他调用默认行为保持。现有 ACL、版本、分页、parent、external ID 过滤保留，技术事件继续要求作者/admin。PG 覆盖列表、完整结果、进度、事件、非 owner 拒绝、试跑/其他 purpose/异版/子运行/外部运行排除。 |
| 3. 流程显示缺目录 | 与问题 1 相同的流程识别错误，进入普通文件分支，未使用版本已有的展示快照。 | 流程默认分页为“流程步骤”，复用只读 WorkflowCardDetail 展示步骤名、能力名、固定版本；隐藏无意义的文件/目录下载入口及资源查询，说明“流程按已保存的步骤调用固定版本能力，不使用能力目录包”。普通能力文件分页保留；旧图保留原有授权只读展示。 |
| 4. 原始 ISO 时间 | 发布时间 JSX 直接输出服务端 ISO，没有本地格式化。 | 用 `toLocaleString('zh-CN', {hour12:false})`，与现有日期展示方式一致；缺失/非法值显示“未提供”。DOM 覆盖格式与两类 fallback。 |
| 5. 发布提示跨页停留 | 编辑器使用全局 Sonner toast，导航不清理；已安装 Sonner 的计时器在 expanded/interacting/hidden 时暂停。代码确认这一停留路径，但未用浏览器判定原走查当次具体命中了哪种暂停。 | 发布成功通知改用项目已有 useToast/ToastProvider，固定 3500ms 移除；不改全局 Sonner 或其他页面通知策略。DOM 从真实编辑器发布路径触发，悬停并切到详情、对话占位页，3499ms 仍在、3500ms 消失。 |
| 6. 对话空态不讲输入 | ChatView 的零消息分支无条件显示通用说明和病例/调研示例；没有读取固定能力的运行配置。 | 在该分支接入 ChatWelcome；pinned_skill 通过已有 run-config-v2 读取能力名、用途 clinical_intent、input_schema 字段标签/类型。显示“请提供：输入材料（文字）”；读取失败诚实提示，不给无关示例。普通聊天保持原文案。DOM 覆盖用途/输入、无权限、合同身份不符、迟到旧响应、普通对话和普通固定能力。提交、输入编码及运行协议不变。 |

正式运行的本次定义：保留原手动 `production_review`，并把“固定已发布能力对话”产生的 `pinned_skill_chat` 纳入用户运行历史。studio_eval 仍独立显示。没有把 scheduled_task、chat_tool 或其他未知 purpose 一并纳入。流程详情的正式入口现在正确采用 PR5 已有精确 `/skills/<id>/run?skill_version_id=…`，历史对话与发布成功页的“对话使用”仍可用，产生的记录也可查。

只读执行新的 purpose/version/parent/external 筛选条件，现场返回 `9f9e1011-396f-4708-b80f-3e353dadb37c`。这是持久记录与查询条件的证据；本工作区未部署，未声称本机 8000 或浏览器已加载修复。

## 实际验证

| 检查 | 结果 |
| --- | --- |
| 定向后端/PG/API/前端包装回归 | 60 条通过，7.512 秒，零失败/错误/跳过 |
| 详情 DOM | 22 条通过，零跳过；覆盖 1–3、旧能力文件、版本切换、权限与结果链接 |
| 对话输入说明 DOM | 5 条通过，零跳过；覆盖 6 |
| 发布时间与真实发布通知 DOM | 2 条通过，零跳过；覆盖 4–5 |
| 既有卡片结果/发布确认 DOM 与投影 | 由定向后端包装回归执行通过，保留 proof、pin、warnings 回归 |
| 前端 `tsc --noEmit --incremental false` | 退出 0，无诊断 |
| 平台验收 | 2,509 条通过，失败 0、错误 0、跳过 0，627.865 秒 |
| `git diff --check` | 通过 |

修前回归复现：后端正式列表缺 pinned 行，结果读取 404；新增 general/workflow 详情 DOM 未进入步骤/试跑分支。夹具准备与断言形状错误已修正；没有为通过测试改门控或降低阈值。

新增验收组仅追加在 `scripts/acceptance/offline_manifest.json` 末尾，原有全部组及顺序逐项核对保持不变。

## 执行边界、验收纪律与复验

自有测试库 `workflow_detail_20261010_test`，使用项目测试隔离 guard 与离线 mock；不调用真实模型。验收后已 DROP，并查询 pg_database 确认同名库数量为 0。临时依赖链接只建立在本工作区，指向主仓已有依赖；三处均按目标核对后移除，不修改主仓。

平台验收第一次启动时发现并行工作区自有测试库仍有活动连接，立即 Ctrl-C 中止本次启动，随后等待外部套件结束；该次不计为通过。随后有另一套测试连接继续出现，启动器按每分钟一次、总连接数 <45 且其他测试连接为零的条件等待；正式启动门槛于 2026-10-10 10:44:47（北京时间）满足：总连接数 27、其他测试连接 0；本次随后仅运行一套完整平台验收，未另启测试套件。

测试启动器最初导入默认 test_env 时误触发了默认 bootstrap，曾连接默认 `pharmacy_review_test`（非本次专用库）；未连接生产库进行测试写入。启动器已调整为仅取得项目默认常量，实际测试子进程继续执行完整隔离 guard，测试操作使用本次自有库。非本次专用库不作删除操作。

执行偏差：最早文档/测试隔离源码读取曾输出示例连接串及隔离测试令牌常量，这是执行失误；后续已改为避免或遮蔽敏感行；未打开 `.env`、`.env.*`、`secrets/`，未打印环境变量值或读取实际密钥。未改主仓、重启服务、SSH、commit/push；未改执行器、发布门、证据门、模型、预算、数据库视图定义或运行协议；未做手机/窄屏适配。原 `.codex-out/` 保留未读未动。

Now：上述 6 项与约定离线验证。Later：Claude 在本机加载实际修复后，按原走查流程复验 cadcfbe1 试跑、9f9e1011 正式结果、步骤 pin、本地时间、3.5 秒通知、空对话用途/输入说明。Not needed：新运行协议、DDL、全局 toast 政策、表单 UX 改动、真实模型与浏览器测试。

收尾：13 个生产/测试/manifest 文件与平台启动前冻结 SHA-256 一致；最终 tsc 直接执行退出 0，无诊断；git diff --check 通过，index 无暂存。交付为本工作区变更与本报告，不含 Git 发布或运行环境部署。

## 执行期间主干推进

收尾时本地 `origin/main` 已推进至 `69ef61f625dc643ed99cf6b4d5c45d90d7f75d6e`（并行 UX 修复 #863）；本工作区 HEAD 保持 `52a0dbf18000b3a24520e4a57e76b50812b6cacb`。开始时确与最新本地 origin/main 一致；没有追逐中途的新主干或改变已经验收的冻结内容。

逐文件比较，本次 13 个生产/测试/manifest 文件与这轮主干新增修改仅重叠 `scripts/acceptance/offline_manifest.json`；本任务没有修改并行 UX 的 5 个实现点。后续整合须保留双方末尾追加的全部验收组，并对实际整合版本验证。本报告的 2,509 条平台结果不代表已整合 #863 的版本。
