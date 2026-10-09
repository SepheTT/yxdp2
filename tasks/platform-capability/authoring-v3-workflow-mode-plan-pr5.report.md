# 流程模式 PR5 实现报告

状态：READY（本次冻结基线上的实现与约定离线验证完成；执行期间新增主干合并尚未整合，见收尾说明）。

## 目标与范围

把 PR1–PR4 已保存的流程卡片接入既有真实试跑、发布确认、版本详情和正式结果展示。完成条件是：展示以当次运行的持久快照和 trace 为准；逐项失败不被父 success 掩盖；版本/pin/proof 不串；原发布门和 ACL 继续生效；计划要求的离线验证通过。

- 工作区：`yxdp2-wt-wfpr5`；分支：`feat/authoring-v3-workflow-mode-pr5`。
- 开始时 HEAD 与本地 `origin/main` 均为 `5dcd5039dec169dad3a261501616f6ff9a40f1b2`。未切分支、commit、push。
- 已读 AGENTS Decision and Execution Standard、两份优先文档、Skill Creation Protocol、流程计划 §PR5、流程 PR1–PR4 报告和第 1 期 PR5 报告。使用已批准的接线范围，不新增平台能力。
- 桌面范围；从计划 PR4 浏览器要求中删除 390 窄屏要求。本次未做手机/窄屏适配。

## 现场因果链与实现

### 1. 当次运行的卡片结果

原 `build_skill_version_snapshot` 排除 compiled DSL 和内部 meta，试跑读接口也不返回版本快照；单看 top-level trace 不能区分卡片内多个对象和辅助节点。

现在由 `workflow_cards_service.workflow_cards_display_snapshot` 校验 sidecar 语义 hash、原 pin、完整节点覆盖和 node map，再输出闭合的展示字段：`steps[].step_id/node_map/label/skill_name/version_label/skill_id/skill_version_id`，node map 仅 `container/skill/merge/extracts`。不带七栏原稿、原始输入、资源 ID、全部配置或 graph。缺失、过期、不可完整映射的 sidecar 不产生快照。

版本列表和原两条 run 创建路径复用该 helper；运行快照仍存既有 JSON 列，未增加表或结果协议。试跑预览仅投影安全的版本标识和此展示快照。public reader 的版本响应移除原始 `workflow_cards` 编辑 sidecar，owner/admin 保留原编辑访问。

`workflow-card-run-projection` 以 `(node_id, iteration_index)` 保留对象身份，只替换同对象的后续记录，合并 container、skill、extract、merge 的实际状态。运行器的 `item_statuses` 只保存前 20 个对象，投影同时读取持久 body trace，避免后面对象被隐藏；缺记录不能宣称全完成。

结果组件用于原试跑 workbench、既有版本详情试跑结果及正式 `RunResultRenderer`。支持逐卡/逐项展开、固定版本、失败/取消/未执行、摘要和 child 完整结果入口；来源只取本节点 refs 与原已校验 grounding 的交集。旧 V2 run 没有 map 时按当次 trace 节点展示，不拿当前卡片补映射。

### 2. 真实发布确认

保留原 readiness/compiler/publish proof gate。仅在原 studio read projection 中增加匹配 proof 的 run ID、原 warnings 和最小展示快照。发布壳显示固定依赖及警告，并要求人工确认；勾选不改变后端 gate。

发布前重新读取精确 draft/readiness，ETag、固定依赖、proof 或警告变化则关闭当前确认并重新核对。版本切换/后到的 readiness 不覆盖当前版本。成功页从真实 publish-result 读取精确版本状态；未确认、错误版本或读取失败不会显示发布成功和正式运行入口。

### 3. 详情与正式运行

复用 #843 的能力详情页与既有精确 `listSkillRuns(skill_id, skill_version_id)`，保留分页、访问控制和 return link。流程的发布前记录通过既有 owner/admin `listWorkflowV2TestRuns` 和 saved preview 单独展示，不开放 admin audit，不与正式历史混列。所选流程版本未发布时不提供正式运行入口；已发布版本使用精确 version ID。

不可逆复杂图保留全部节点只读展示及专业画布入口，不简化、不反写。已发布卡片入口通过既有 draft/版本列表读取只读展示，不调用会拒绝已发布版的草稿卡片接口。

## 与计划的现场差异

- 冻结 dependency 清单没有能力名：展示快照创建时按 pin 的 skill ID 读取名称；版本身份始终取原 frozen manifest。运行创建后名称随运行 JSON 冻结，历史 run 不再查询当前名称。版本详情的能力名为当前可展示名称，精确版本 ID/label 不跟随升级。
- 逐项容器可能 success、某些对象 failed，同时下游实际继续：显示 partial 警告，不修改执行器，不把这种 parent success 当作所有对象成功。readiness/publish-result 使用原 gate 匹配的 proof 和 warnings，不另造“全部成功”规则。
- 失败的调用节点不保证记录 child_run_id：有 ID 才提供子结果入口；没有 ID 保留原失败信息，不猜测子运行。
- studio_eval child 不能通过正式 `/skill-runs` 结果页读取：复用已有 owner/admin preview 在详情弹窗展示完整输出/数据/文件；正式 child 跳到既有结果页。
- 表单 generation 指针是可变的：参考样例仅在 apply_result 与所选 skill/version 一致时读取。原表单已关联其他版本或权限不足时明确提示，不借当前样例解释旧版；复用原 OutputSample 文本/文件展示，不建样例真相或新协议。
- 旧 edit 兼容跳转不转发 `screen=test`：试跑入口直达既有 `/skill-studio/flow/[skillId]`，携带精确版本和原卡片页 returnTo，不新增路由。

## 验证

| 检查 | 实际结果 |
|---|---|
| 定向后端/PG/DOM，含原 readiness/详情回归 | 45 条通过；后续前端加强检查 12 条通过 |
| 新结果投影/DOM | 11 + 9 条通过、零跳过（既有详情 19 条、流程填写页 33 条均由回归覆盖） |
| 既有前端 `npm run test:workflow` | 通过；最终入口 query 另由平台验收中的 33 条流程填写页 DOM 覆盖 |
| 前端 `tsc --noEmit --incremental false` | 退出 0、无诊断 |
| 平台离线验收 | 最终 2,226 条，失败 0、错误 0、跳过 0，498.639 秒 |
| `scripts/test-all.sh` | 退出 0；后端 14,521 条、既有跳过 112 条，1,083.480 秒；HMAC proxy 3 条通过 |
| `git diff --check` | 通过 |

平台验收首次 2,226 条、零跳过，既有 `test_large_toast_vectors_return_bounded_candidates_within_4_seconds` 性能断言失败：17.2007 秒超出 4 秒。该用例隔离复跑通过，随后完整平台验收复跑通过。未修改检索代码、测试阈值或跳过策略；本次未扩展为检索慢因诊断。首轮失败记录保留在临时验证日志；该性能用例在最终 test-all 中也通过。112 个后端跳过为 test-all 原有条件跳过，平台验收仍为零跳过；本 PR 未新增跳过。

每套测试串行启动，使用 `LLM_MOCK_MODE` 及项目测试隔离 guard；没有另启测试套件重叠。平台最终复跑启动连接数 42。test-all 于 UTC 2026-10-09 18:33:24 启动前连接数 38（低于 45，无需触发每分钟等待）。平台验收与 test-all 未并发。三套自有测试库均已 DROP，并通过 pg_database 查询确认不存在；三个临时依赖链接均已按原目标核对后删除。

新增定向覆盖：展示字段 allowlist/ACL/stale hash/map/pin/辅助节点、多个对象/retry/20 项摘要边界/partial/取消/未执行、旧 run/旧复杂图、child 正式链接与 studio 权限失败、样例精确版本、真实发布 warning/固定 pin/勾选不绕 gate/新 proof 重置确认/真实发布回执不符时禁止 launch。

PG 使用自有隔离测试库及项目临时 schema helper，真实 compiler/Apply、同步父子执行与持久记录；调用原离线 mock 模型，不调用真实模型。逐项失败使用单个合成项故障注入，其他 children 运行原离线路径；取消 proof 测试将真实 full run 标为 cancelled；已发布 parent 为合成发布夹具，未声称该测试执行了实际发布事务。真实发布门由原 readiness 和其回归测试验证。

## Claude 合并前桌面走查清单（本次未执行）

1. 三条计划 §1 脱敏链：填写→保存/刷新→精确版本试跑→展开输入/输出摘要→child 完整结果/文件→样例人工对照→发布确认→详情→正式运行。
2. 单步失败：定位失败节点，下游未执行；没有 child ID 不出现伪造链接；owner/nonowner 读取权限符合原接口。
3. 逐项部分失败：至少 3 项含中间失败、超过 20 项含后段失败；对象结果不覆盖，父/子状态和下游实际继续行为一致，发布警告仍在。
4. 输出 null/路径不存在：显示原错误/未执行，可定位；不显示虚构最终结果。
5. 试跑结束刷新：从持久记录重新打开同一运行、精确版本、逐项状态和来源；摘要与完整结果明确区分。
6. 发布确认勾选、切版、换 proof、改配置及另标签修改：旧确认失效，不能绕 gate；成功页只能宣称真实精确版本发布。
7. 发布后升级/撤回旧 child，再跑 parent：child ID 和版本仍取原 pin；历史详情/正式列表过滤不串版本。
8. public reader 只见最小步骤/固定依赖展示；不见编辑卡片原稿或私有试跑；复杂画布返回全部图结构仍在。

## 边界与收尾

Now：上述展示/原接口接线及计划要求的离线检查。Later：Claude 桌面真实产品走查与业务正确性验收。Not needed：新运行 API/表/协议、DDL、执行器/发布门/模型/预算/证据门改动、手机适配、大 benchmark。

读取约束偏差：前置文档最早一轮输出包含文档里的示例连接串，这是执行疏漏；随后使用敏感行遮蔽读取。未打开 `.env` / `.env.*` / `secrets/`，未打印环境变量或实际密钥。未使用禁用模型/端点；未调用真实模型、浏览器、SSH 或重启服务。未改主仓业务文件；测试使用只读依赖符号链接，已删除本次临时链接。原有 `.codex-out/` 保留。没有计划外新机制。


### 执行期间主干推进

收尾读取本地 `origin/main` 已为 `d7a7923bc0312506f99edeb4163ff8e64dfeb7a8`，新增 #845–#849；本工作区 HEAD 保持 `5dcd5039dec169dad3a261501616f6ff9a40f1b2`，未 fetch/commit/push/merge/rebase。上述测试结论严格对应本次冻结工作区，不代表已与后续主干整合验证。

逐文件比较仅有两个同文件整合点：`frontend/src/lib/api.ts`（主干新增二进制资产操作类型/恢复字段，本 PR 增流程展示快照类型）及 `scripts/acceptance/offline_manifest.json`（两边末尾追加组）。已读新增 API 差异，没有把这些新机制带入 PR5。后续同步时保留双方类型与所有验收组，并重新验证实际整合版本；Claude 桌面走查清单如上。

最后 `git diff --check` 通过；32 个生产/测试/计划文件的冻结 hash 无漂移，原 `.codex-out/` 未读未动，index 无暂存。本次交付为工作区变更与本报告，不含 Git 发布动作。
