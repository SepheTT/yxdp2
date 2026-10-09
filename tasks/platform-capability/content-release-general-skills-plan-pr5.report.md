# PR5：内容发布页面接线与 PPI 验证机验收交付

状态：**READY（本轮限定交付）**。页面接线、离线门禁及真实验收执行包已完成；**本轮未执行公开验证机迁移或真实模型试跑，不代表真实 PPI 迁移已验收通过**。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release`；分支 `feat/content-release-general-skills-pr5`；实施基线 `2d9a867343cc13ac47047ecb5e4639188083897d`，开始时与 `origin/main` 相同，已含 #806、#811、#819、#826。本 PR 不包含后续 PR、commit/push 或部署授权；既有 `.codex-out/` 保留。

## 目标与因果链

冻结目标：已有普通能力内容发布 owner 能通过现有 `/skill-assets` 页面操作，并交付由 Claude 在用户确认后执行的 PPI 单对象与三对象批量真实验收说明及脚本。

原问题：后端 PR1–PR4 已有普通 codec、闭包、安装、目标 proof、prepare-batch 与启用，但候选仍只公开旧试点，TS family 缺 general_skill，页面没有单对象材料与批量准备阶段；旧 workflow 验证客户端先无限等流，再丢弃超时 run ID。操作者无法从页面完成普通能力迁移，而且等待失败容易重新启动模型任务。

完成条件：普通能力及随包资料/自动批量可审阅且精确选版；输入/表格确认→目标 saved-version 证明→正式发布单对象并准备批量→批量证明→启用回执接通；失败不能显示完成，超时及启动结果不明可恢复而不盲重发；规定离线、前端和全量门禁通过；真实执行材料完整可交给 Claude。

判断型业务规则：N/A，本 PR 不创建或重解释 PPI 专业检查项。8项声明、角色、人工降级及证据/完成机制仍由原能力和原 runtime owner 决定。

## 实施与复用

- `content_release_service.py:list_content_release_candidates`：新增 ordinary general_flexible/default/deep_agent 候选。调用 PR2 的现有精确闭包 resolver，展示源 version、snapshot/content hash、所需原资料 hash 与自动批量精确版本；缺快照、hash漂移、child不合法等候选显示不可选原因。旧临床和独立 workflow 的试点边界不放宽。构建编号与 capability 投影读取目标预检同一个 owner，尊重 BUILD_GIT_COMMIT。
- `api.ts`：TS family 新增 general_skill 和候选依赖摘要；新增正式 prepare-batch 客户端。普通验证复用 requestSavedVersionPreviewStream/getSavedVersionPreview，不传模型或预算覆盖；收到 X-Run-Id 后立刻保存，流消费与持久状态等待分开，轮询有等待/请求超时。原 runId 续查不发送第二次 preview POST。
- `/skill-assets`：保留原页面结构、按钮样式与五步交互。单对象选择自动包含原资料和 batch，并可审阅精确 IDs/hashes；选择 general 时自动声明 content_release_general_skills_v1。新增单对象填写/脱敏文件、现有 TableReviewPrepare 的文件与列对应/分组确认、独立「发布单对象并准备批量」、目标映射与证明编号展示。使用正式 owner 的 allowed_actions/status，publication 失败或 batch 准备失败不显示已完成。
- 新增页面内部 `ContentGeneralValidation`：只负责试跑交互与恢复；调用正式目标 proof 验证 API。localStorage 只存 deployment/asset/version 对应的 runId/启动不明状态/上一失败 ID，不存患者文本。可请求取消，cancel_requested 与真实终态分开；超时后继续查询原运行，终态失败后须显式勾选重新试跑。返回编号前失联时阻止重复启动并提供原运行编号核对入口；重复试跑失联不会沿用旧失败 run 作为新证明。
- 新增 [真实验收脚本](acceptance/content-release-general-skills-e2e.py) 和 [runbook](acceptance/content-release-general-skills-e2e.runbook.md)：正式 API 分阶段导出、上传、检查、安装、知识原文/检索验证、单对象证明、正式发布/批量准备、表格 inspect/preview 确认、三对象证明、Excel比对、启用及回执、取消/续跑/恢复。目标硬限定公开验证机并拒绝重定向；explicit execute/model-start flags；每次启动先保存 pending，头部 ID 收到即落盘；超时只续查。检查原 bundle 路径/bytes（含二进制）、8/24 模型项与宿主0、原声明角色与目标资料身份、子版本、平台 Excel 理由/建议及模型/宿主计数，最终回读 published/ready、目标 frozen judge 和原 bytes。

实时事实源复查：已读 AGENTS、两份优先架构文档、SKILL_CREATION_PROTOCOL 和 SKILL_CAPABILITY_SOURCES，现场检查普通 export/install/lifecycle、saved preview、正式 table inspect/preview/export、publish/rollback 与 maintenance owner。原计划已获用户本轮明确实施授权，不重复请求确认。本轮通过 default_transaction_read_only=on 连接本机 pharmacy_review，仅SELECT并结束回滚，核对已发布「PPI处方点评（通用逐项版）」的输入合同为 input/text（一个审核对象的文字），output result_contract 为 table_review_report，检查ID为check_1…check_8，table marker为frozen_table_items_v1。未读取患者材料、未写该库；这只证明当前合同形态。精确当前版本、8份资料/文件hash、源及验证机模型/API资格仍须 runbook discover/正式预检重新核对，不用旧资产 IDs 代替当前选择。

数据/接口：只扩展候选 JSON 投影与 TS 类型，调用前四 PR 已提供的正式 API；试跑材料不随 release 导出。**无新增生产表/列/索引/表结构检查，不新增请求期 DDL**。已有 PG 测试仍通过 #805 统一初始化 owner 建表；未引入新启动迁移路径。

## 计划外改动

无计划外生产 owner、模型、预算或证据门改动。页面内部组件拆分与 transport 辅助函数是 PR5 接线实现；runbook/脚本替代本轮真实模型执行，是用户 10-09 的明确交付调整。

Now：完成本 PR 接线、离线门禁、验证机执行包。Later：用户确认后由 Claude 执行真实 PPI 迁移并另交付真实证据。Not needed：新 runtime/基础设施、后续 PR、真实库写入、模型/预算/证据门变更、服务重启、SSH、commit/push。

## 测试与证据

测试使用显式本机 loopback `*_test` DSN（postgres:postgres）、既有 test_env 的 mock/network/临时 storage/独立 Redis 隔离；Qdrant 不访问正式端口或默认 collection。全量平台验收和 test-all 串行，每套启动前 count(pg_stat_activity)，达到60就每分钟等待再查。

- 新 PR5 模块：16 项最终专项通过，0失败/错误/跳过，5.191秒；`/tmp/content-pr5-unit-final.log`。覆盖精确候选、自动 batch、资料hash、缺快照/漂移/unsupported、构建 owner 一致、目标 allowlist、模型显式启动、pending先落盘、原run续查不重发、人工降级/角色/目标来源、二进制与目录比对、Excel一致、环境身份续跑与CLI禁止隐式执行。
- 页面实际 headless DOM：7项通过；API transport：6项通过。完整 DOM 路径为选择PPI→导出→上传→检查→安装→单对象验证→正式发布准备batch→列对应确认→批量验证→启用→下载回执；另覆盖映射改动失效、超时/取消/重载续查、发布失败、首次与再次启动结果不明。使用公开脱敏fixture及假 HTTP，**不当浏览器真人/真实模型验证**。
- `npm run test:skill-assets`、上述两个前端文件、`tsc --noEmit --incremental false`：均退出码0。`/tmp/content-pr5-npm-final.log`、`/tmp/content-pr5-tsc-final.log`。
- `offline_manifest.json` 在文件末尾追加新默认组，前组顺序不变，不依赖私有PPI材料。
- 平台验收最终结果：2063项，0失败、0错误、0跳过，706.788秒，退出码0。`/tmp/content-pr5-platform-final.log`；启动前连接数48。
- `scripts/test-all.sh`：退出码0；后端14389项，0失败/错误、114项既有条件跳过，1330.492秒；HMAC proxy 3项通过，0.13秒。`/tmp/content-pr5-test-all.log`；启动前连接数47。零跳过要求由平台验收默认组满足，未删除或伪装全量既有条件跳过。
- 最终隔离日志：平台8138次连接全部为 `content_pr5_acceptance_final_20261009_test`，全量11931次连接全部为 `content_pr5_full_20261009_test`；两个 `nonlocal-attempts.log` 均为空。记录目录分别 `/tmp/content-pr5-isolation-platform` 与 `/tmp/content-pr5-isolation-full`。

第一轮平台验收不作通过证据：启动前61，等一分钟降到52后启动；运行期间发现最终脚本两个测试替身漏传wait_seconds，并尝试中断。隔离Redis的信号清理钩子停止了测试实例，runner继续导致后续Redis连接拒绝。最终2063项、33失败/109错误、0跳过，569.922秒，退出码1；`/tmp/content-pr5-platform.log`。已补齐两个替身CLI参数，并用新独立库完整重跑；没有据此改生产Redis、重启正式服务或修改业务代码。

## 真实验收的明确边界

本轮未登录验证机、未导出本机真实PPI、未上传真实资料、未调用真实模型、未正式发布/启用、未实际宿主回退。源精确版、8份资料、OCR策略、目标build/capability和模型资格，由 runbook 的现场步骤核对；失败就停止，不改路由/预算/证据门。

现有 PR4 恢复限制已写明：空库首包没有旧发布版本或旧内容回执/备份锚点时，原rollback/handoff gate可能进入restore_required并拒绝假回执。脚本保留阶段、fence、已导入/复用资料与审计，不SQL改发布位、不删除新能力来冒充恢复。若首包自动回退闭环被列为真实验收必过项，Claude须报告BLOCKED并取得补齐恢复前置或另批修复的授权。本 PR不扩张该恢复协议。

## 收尾

四个本轮独立库 `content_pr5_unit_20261009_test`、`content_pr5_acceptance_20261009_test`、`content_pr5_acceptance_final_20261009_test`、`content_pr5_full_20261009_test` 已逐个确认0连接并删除，最后查询剩余为空；未使用FORCE或终止其它连接。

临时 `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 软链已核对目标并移除，主仓依赖不动。最终 `git diff --check` 通过，index为空，HEAD/origin/main仍为实施基线，仅保留本PR文件与原有 `.codex-out/`。没有stage、commit、push、SSH、正式服务重启或真实模型调用。下一步仅是用户确认后由Claude按runbook执行真实验收。
