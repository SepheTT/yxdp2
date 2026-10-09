# AI 批注 PR4：form API 组合与确定性生成复查

状态：**READY（仅 PR4 ability API/确定性复查交付，不代表 AI 批注生产质量或第 2 期全部完成）**。

## 冻结目标与边界

只接通已保存 ability form revision 的分析生命周期，并在生成前用当前平台事实执行确定性复查。完成条件：四个分析 API、owner/revision/CAS 隔离、编辑/处理选择/文件资料 stale、当前平台必改禁止生成、AI 失败或未使用不新增生成门；平台验收零跳过、test-all、TS 测试、tsc 通过。

起点：`feat/authoring-v3-ai-annotations-pr4`；HEAD 与本机 `origin/main` 均为 `6f192df599fc39ada35c70e857b85460a21be840`，包括 #809/#813/#815 和第 1 期 #810/#814。初始仅有用户的 `.codex-out/`，原样保留。未 fetch/rebase/commit/push。

已读 AGENTS.md Decision and Execution Standard、最高优先级两份文档、获授权的 PR4 计划及 skill 创建协议。用户本次“实施”明确授权进入实现；本轮不创建/修改具体 skill，不另发接线审批。

## 原因与实现

1. 现有 `authoring_form_service._owned`、`authoring_form_drafts` 是 PG 原文和 owner 真相；初始 revision 是 **0**，因此将批注 snapshot 的下限从 1 对齐为 0。没有 DDL、新表或批注 PG 持久化。
2. PR3 原先只接受调用者传入的 snapshot。新增 `authoring_form_analysis_service` 从已保存 PG revision 构造七栏 snapshot，使用现有三种“处理什么”输入合同、当前平台检查和样例结构 owner。Redis 保留冻结原文/依赖与按目标结果，后续 API 不接受用户 supplied snapshot、owner 或平台事实。
3. `prepare` 的操作要求检查原来没有在 `generate` 重跑。抽出 `deterministic_form_checks`，由 prepare、分析初始化、generate 共用。generate 读取 PG 当前原文，检查来源 hash、实时 catalog、实际资源 ACL/readiness、文件内容和输入/结果合同；当前必改返回 422，带 code、field_keys、owner_ref、固定 message_template；目录不可核对返回可重试 503。保留第 1 期目录变化、清单核对、正式 candidate/apply 和证据规则。
4. 保存/归档提交 PG revision 后设置 Redis revision barrier；任意正文、名称、“处理什么”、record_variant、assets、basis_file_ids 变动都会使整组 stale。初始化竞争、每次 provider 尝试前后、提交前及返回状态时重新核对 PG 和文件事实；Redis 失效通知不可用时仍由 PG 防止旧请求提交。旧结果标“待重新分析”，不能成为新稿结果。
5. 生成只依赖确定性事实与原有清单核对。AI unused/failed/cancelled/running 均不新增阻塞；生成时取消未完分析，临时分析存储故障不新增生成可用性门（正式 session/apply 原有 Redis 依赖保留）。不调用 confirm_brief/run_turn，不让批注生成原文、候选或图。

## API 与 TS 合同

相对 `/api/v1/general-authoring/forms/{form_draft_id}`：

| API | 行为 |
| --- | --- |
| `POST /analyses` | expected_revision、request_id、可选 targets/mode；仅初始化，无后台 job/模型调用；相同请求幂等，参数不同 409 |
| `POST /analyses/{analysis_id}/targets` | target_id、attempt_id；同步单栏分析；失败后新 attempt 手动重试；完成目标/旧 attempt 不重发模型；running 竞争 409 |
| `GET /analyses/{analysis_id}` | owner 复查、状态读取与 freshness 检查；不续跑；Redis 过期明确返回 404 analysis_expired |
| `POST /analyses/{analysis_id}/cancel` | 幂等逻辑取消；停止后续调用/重试，迟到内容不能提交；已发调用成本仍走 PR3 审计 |

所有 API 沿用 member 与 Skill Studio gate；admin 知道 ID 也不能读取他人的 form。公共响应包含 scope/full_scope、按目标状态、annotations、dependencies、usage/provenance、platform_issues 和明确 ability/workflow 边界。TS 新增完整响应类型及四个 transport helper，读取 no-store，helper 不自动重试或驱动其他目标。

`workflow_cards_service` 现场存在纯 DTO→Workflow V2 compiler，但未接入 `authoring_form_drafts` 的保存/owner/revision API；所以只开放 ability。workflow 请求明确 422 `form_workflow_analysis_not_connected`，响应 `available_modes=["ability"]`、`workflow_analysis_available=false`。不是声称 workflow 代码不存在。

当前 FormInput 只有样例 role/file_id，没有已确认的 sheet/header_rows/mapping owner 字段；因此样例未确认时返回 unconfirmed/unsupported 等真实有限状态，没有臆造表头、医学必需列或每行数据齐全。三种输入合同直接复用 assembler 的 `form_input_schema`；模型 required_information 仍只形成依赖建议。

## 验证

- 改动前：PR3 analysis 和第 1 期 form 定向基线 88 项通过。
- 实施后定向组合：215 项通过，零跳过（包含 PR4 新增 29 项、PR1/PR3、第 1 期 forms 与 general_authoring_api）。
- TS：`npm run test:authoring-forms`，现有 6 项 + 新增 7 项全部通过、零跳过。
- `tsc --noEmit --incremental false`：通过。
- `scripts/acceptance/offline_manifest.json`：仅在末尾追加 PR4 新组，原分组内容和顺序保留。
- `scripts/acceptance/run_platform_acceptance.sh`：1856 项通过，失败 0、错误 0、跳过 0，521.311 秒，退出 0。`scripts/test-all.sh`：后端 14179 项，失败 0、错误 0、既有跳过 114，1461.196 秒；HMAC proxy 3 项通过；完整脚本退出 0。PR4 新增 29 项及平台验收均零跳过，没有改 skip 标记。

PR4 测试覆盖：member/admin owner ACL；revision/请求幂等/同 attempt；非法 target/伪造服务端字段；无模型初始化/GET与无 PG 修改；取消中返回/重试/并发；PG 与 Redis 初始化竞争；保存期间迟到输出、新分析隔离；文件 bytes/ACL、basis、处理选择/正文联动 stale；过期原文恢复；当前操作/合同 live availability 在 catalog hash 不变时拦截生成；平台修复后新 revision 放行；目录 unavailable 服务错误；AI 不同状态及 Redis 故障不新增生成 gate；three processing 合同与未确认样例；ability/workflow 分支。

平台验收首轮 1856 项零跳过，但既有 Node consumer 测试缺 `ajv` 而失败 1 项；临时软链主仓 agent-runtime/node_modules 后该项单独通过，再用新的测试库重跑完整平台验收得到上述全通过结果。没有修改该测试、安装包或扩大 PR4。

原表格 checks 整理失败测试的期望调整：generate 按当前确定性 `form_table_checks_required` issue 返回 422 `form_platform_issues`，没有变成 AI 批注失败门。

## 隔离与清理

所有模型调用用替身，开启 test_env 网络/PG 隔离，不发真实模型。独立库 DSN 均为 `postgresql://postgres:postgres@127.0.0.1:5432/<name>_test`：

- `authai_pr4_20261009_test`：基线与定向测试。
- `authai_pr4_acceptance_20261009_test`：平台离线验收。
- `authai_pr4_acceptance_final_20261009_test`：补齐 Node 依赖后的完整平台验收。
- `authai_pr4_full_20261009_test`：test-all。

每个脚本使用其自己的 private Redis 与临时 STORAGE_ROOT，没有连接应用 Redis/Qdrant。隔离记录核对：首轮验收、最终验收、test-all 的 database-connections.log 各只包含对应测试库，nonlocal-attempts.log 均为 0 条。临时软链主仓 backend/.venv、frontend/node_modules、agent-runtime/node_modules；完整验证结束后已全部删除，检查三处均无路径/软链。四个本轮测试库已删除，查询 pg_database 确认剩余数 0；未终止其他库或服务的连接。

未写 pharmacy_review、重启服务、调用真实模型、SSH、修改模型/预算/证据门或执行 commit/push。没有浏览器页面验证、真实模型质量/费用验证或部署；它们不属于 PR4 后端与 TS API 接线验收。

## Now / Later / Not needed

Now：本报告范围内 PR4 API、确定性复查与离线/隔离 PG/Redis/TS 验证。
Later：PR5 页面/高亮挂载、PR6 workflow card owner 与有限真实模型评估；未获本轮授权，不实施。
Not needed：新数据库批注历史、后台 worker、第二套表单 DTO、新模型/预算/证据政策、自动改文/图、发布/部署。


## 最终证据与工作区

| 证据 | 本轮保存位置 |
| --- | --- |
| 最终平台验收完整日志 | `/tmp/authai-pr4-acceptance-final.log` |
| test-all 完整日志 | `/tmp/authai-pr4-test-all.log` |
| 定向 215 项、缺依赖项复查 | `/tmp/authai-pr4-focused-final.log`、`/tmp/authai-pr4-node-dependency-recheck.log` |
| TS 13 项与 tsc | `/tmp/authai-pr4-ts-tests.log`、`/tmp/authai-pr4-tsc.log` |
| 平台/全套隔离记录 | `/tmp/authai-pr4-acceptance-final-isolation/`、`/tmp/authai-pr4-full-isolation/` |
| 实现与测试的冻结 hash | `/tmp/authai-pr4-implementation-hashes.json`（16 文件） |

最终 16 个实现/测试文件 hash 与完整脚本启动时一致；仅报告在测试期间补充结果。`git diff --check` 通过，index 空，HEAD 仍是起始 SHA。用户 `.codex-out/` 保留，工作区仅有本轮 16 文件及报告的增量。没有 commit/push/merge/release 或服务重启。

114 项跳过来自现有退役路径、显式 opt-in 或缺少历史/真实夹具等条件；不把它们声称为已验证。PR4 的浏览器与真实模型质量/费用评估仍为 N/A，后续开放入口属于 PR5/PR6 和独立授权。


## 执行期间 origin/main 推进

最终只读检查发现本机 origin/main 被外部更新为 `a75944ddc5274431f290514f55ecefaba9d0e453`（#816，第 1 期 PR3 填写页），本轮没有 fetch。已检查 `HEAD..origin/main`：form schema、form persistence/compile service、general_authoring API 与本轮基线无差异；增量主要是填写页、library authoring upload 和相关测试/manifest 组。workflow 卡片仍没有接入这个 PG form owner。

本次所有通过结果明确属于 `6f192df599fc39ada35c70e857b85460a21be840` 加本轮 PR4 增量；没有合入/重测 #816。之后更新基线时，需保留 #816 的 manifest 组及 FormPage DOM 测试，并把本轮批注 API 测试追加到同一 `test:authoring-forms` 命令，不能覆盖任一方。此报告是冻结基线上的 PR4 实施交付，不声明最新 main 的整合验收或 merge-ready。
