# PR3 exact 模型按目标分析与临时状态

状态：READY。实施范围仅 PR3；本报告不构成上线、真实模型效果或后续 PR 完成结论。

## 冻结目标与现场事实

目标：可信离线 snapshot 驱动每栏目/步骤一次 exact 数据提交；批注绑定稿件与平台事实，重复/取消/超时/旧稿迟到不得触发重复付费或覆盖当前结果。完成条件：严格合同和失败状态、PR1/PR2 组合、Redis CAS 生命周期、既有运输兼容；要求的两套脚本通过，平台验收零跳过。

开始分支 `feat/authoring-v3-ai-annotations-pr3`，HEAD 与本地 `origin/main` 均为 `a00ee7b9dfeaddd5a2a69f09f8d30b296bae049c`（PR2 #813 merge，已含 PR1 #809）。开始仅有用户未跟踪 `.codex-out/`，已保留；未 fetch、stage 或改变 HEAD/index。

已读 AGENTS.md Decision and Execution Standard、优先开发文档、Skill 创建协议及能力来源导航。用户本轮已确认批准计划并限定 PR3，沿用接线方案；不再请求重复确认。非业务 skill/package/KB/规则资产创建，既有主轨与复用 owner 现场回查，无新资产安装或运行轨。

现场通过 PostgreSQL `SET TRANSACTION READ ONLY` 的独立连接核实 `resolve_authoring_route` 与 `route_provenance`，查询后 rollback。实际 model_name=`qwen3.8-27b`、config_version=57，现行资格通过，route fingerprint=`b07db00ed5e663ffc6017cfdb827522b8178beaba9db2af494e56e3117b58d07`。证据 `/tmp/authoring-pr3-route.json`。最初 readiness GET 因凭据不匹配返回 401，未把它当路由证据。没有模型请求；读取连接强制只读，没有写 `pharmacy_review`。

## 实现

- `authoring_annotation_service.py`：新增 `AuthoringAnnotationAnalysisService.begin/analyze_target/get/cancel/stale`。能力七栏分别调用，步骤卡按 section+step_id 一个目标；能力跨栏使用固定依赖表，必须提供已有相关完整原文，不使用模型摘要。空文字仅保留确定性投影；输入超原 32000 字界限明确失败，不截断或递归拆分。
- 独立 `authoring_annotations_v1.md` 与严格 submit_annotations schema：仅一次数据提交，没有业务工具执行器、候选生成或正式 run_turn。无/多/错工具、正文、缺字段、额外字段、非法引用位置、容量/枚举违规、截断或缺失 finish_reason 都失败，无服务层修复循环。缺 primary quote 沿 PR1 保留 missing 建议；related quote 必须对应完整原文。
- `authoring_analysis.py`：深度不可变的依赖输入和目标/整体 envelope。绑定 revision/form_hash/snapshot_hash/dependency_hash、target 身份、平台规则快照、精确模型与技术路由 provenance、prompt/input hash 和审计关联。流程可携带既有 `read_workflow_v2_call_contract` 的精确版本业务投影 JSON，核对其现有 contract_hash；不生成版本/映射/图，不新增合同发现机制。
- PR1 的 UTF-16 定位、机械去重与固定模板投影完整复用。模型清单/quote/事实对不上时降建议；确定性 issue 在 AI 未完成或失败时仍保留。PR2 compare_dependencies 按目标组合合同、样例、确认 mapping 和 required_information；已有年龄列为 present，仅证明列存在，未检查患者行。合同 validator 检查必须同时进入冻结规则快照，不能静默丢掉。
- `GeneralAuthoringDraftStore`：分析专属 owner/form/analysis key 与 form head；沿既有 WATCH/MULTI 和 24h TTL，不碰 candidate/session revision、active_turn 或 Apply lease。每 form 同时一个目标出站；analysis_id 同时绑定 owner/form/request，避免跨表单 request_id 复用混淆审计；request/attempt 幂等，已完成目标不重做，失败目标用新 attempt 人工重试，保留历史与整组 deadline。旧组/新 revision/CAS 竞争拒写；显式 stale 供后续 form owner 保存时调用。
- cancel 即时保留已完成结果并取消未完成目标，停止后续 transport 尝试；等待中的 HTTP 可按原 timeout 结束，先审计再拒绝批注。running lease 绑定组 deadline，进程中断/预算到期标失败，不自动续跑；Redis 过期返回 analysis_expired，不重建原稿或结果。预算耗尽须显式新建分析组。
- `LLMClient.chat_tools_exact`：`should_continue=None` 保持旧调用行为；尝试及退避前后检查。兼容保留旧返回字段并增加 finish_reason/usage/logical_call_id/request_hash。原 model controls、8000 tokens、retry/backoff、quota guard 与 per-attempt 审计不变。
- 无意见文案只对全部选定目标完成且确有模型分析、无批注/未投影检查/依赖缺口的结果出现；局部范围明确标“仅分析所选栏目”。失败、取消、过期、stale、全空目标均没有“没发现明显问题”。

运输 usage 明确为最后一次 HTTP usage；不伪称所有重试成本。所有 HTTP attempts 仍落既有 llm_call_audit，可按 logical_call_id 或 sandbox source_id 回读；取消导致没有成功返回元数据时仍保留源关联。sandbox 审计写失败沿原非 fatal policy，真实评估必须回查，不宣称仅有调用 envelope 就证明审计完整。

## 验证

模型全部替身：服务层 fake exact client；运输层 fake guarded_post/HTTP 响应。生命周期使用隔离真实 Redis；审计使用独立 *_test PostgreSQL。196 项定向/兼容回归通过（0 失败、0 错误、0 跳过），包含新增 40 项、PR1、authoring_budget/session、LLM determinism 与 Node 依赖故障复核。启动 DDL 锁整类单独 7 项通过。

| 核验 | 实际结果 | 原始日志 |
| --- | --- | --- |
| 定向与兼容回归 | 196 项，0 失败/错误/跳过 | `/tmp/pr3-final-focused.log` |
| `scripts/acceptance/run_platform_acceptance.sh`（冻结版本） | 1797 项，0 失败/错误/跳过，exit 0 | `/tmp/pr3-verified-acceptance.log` |
| `scripts/test-all.sh`（冻结版本） | 后端 14120 项，0 失败/错误，114 个既有跳过；HMAC proxy 3 项通过；exit 0 | `/tmp/pr3-verified-all.log` |

最终脚本使用显式 `postgresql://postgres:postgres@127.0.0.1:5432/<name>_test` 与既有测试隔离 bootstrap。数据库连接记录、网络隔离记录位于 `/tmp/pr3-verified-{acceptance,all}-isolation/`。

offline_manifest.json 新组只追加在文件末尾。首次平台脚本 1790 项、零跳过，唯一失败是 agent-runtime 缺 ajv；临时软链主仓依赖后对应子测试通过，最终脚本重跑。首次全套执行 14113 项（114 个既有跳过），唯一失败为启动 DDL 锁测试要求日志包含列名；实际锁命中了参数化 pg_attribute 探测，日志含 SCHEMA_MIGRATION_DEFERRED/lock_timeout 而没有具体列名。单项、整类和后续全套中的该用例已通过；不修改断言或生产迁移代码。最后版本单独重跑完整脚本。

## 计划外改动

1. 已观察到 PR1 RuleCheck before-validator 使 Redis JSON 读回的 params 数组被 strict tuple 拒绝，含平台 issue 的 envelope 因此无法恢复。仅在 JSON 模式还原 tuple；Python 输入仍 strict，ACL 脱敏和规则权威边界不变。延后会使真实平台问题的分析状态无法读取；新增 AI 失败仍保留确定性 issue 的测试覆盖此链路。
2. HTTP 200 的非法 JSON 原先在 per-attempt 审计前抛错，会漏记已发生尝试。为 exact 运输增加格式失败审计，仍不重试、不修改预算或审计策略。测试证实一次 HTTP、一次审计、零补跑；延后会破坏取消/失败成本追溯。

临时依赖软链和独立测试库仅用于运行用户指定脚本，交付前清理；不是产品接线或基础设施变更。

## 边界与后续

Now 已完成 PR3 服务与临时状态。PR4 的实际 PG form owner/API、保存后 stale 调用、PR5/PR6 UI 与流程 adapter 仍未接线，本轮没有 form API、DDL、frontend 产品改动。服务本轮只接受可信离线 snapshot；不把它冒充已连接真实表单的安全边界。

真实模型 §8 回归留到 PR4 后，需另行安排；本轮没有真实效果、时延/P95、费用或上线结论。未写日常库、重启现有服务、SSH、使用禁用模型或 endpoint、修改模型/预算/证据门、commit/push；未调用禁用插件或相关服务。

全部 7 个本轮独立测试库已删除并从 pg_database 查询确认不存在：authoring_pr3_{target,acceptance,all,all_final,acceptance_final,verified_all,verified_acceptance}_test。三个临时依赖软链 backend/.venv、frontend/node_modules、agent-runtime/node_modules 已删除，主仓依赖未改动。隔离 Redis 由原测试 fixture 退出清理。

冻结 9 个实施/测试文件的 SHA-256 记录在 `/tmp/pr3-code-hashes.json`；最终脚本结束后复核无漂移。Git HEAD/分支与开始一致，index 空；任务改动为上述 9 文件加本报告，用户 .codex-out/ 保留。`git diff --check` 通过。

全套 114 项既有跳过来自退役路径、显式集成 opt-in、外部真实夹具/回放等旧测试；未改变任何 skip 标记，新增 40 项与平台验收全部零跳过。通过脚本不等于这些未执行路径已验证。没有后续产品接线或部署授权。

## 验收期间的外部基线变化

最终检查发现 origin/main 已被外部更新为 `29dbc151065acbb574df546f96f5da8d3406505d`（PR #814，第 1 期 PR2）。本轮未 fetch；本分支 HEAD 仍为 `a00ee7b9dfeaddd5a2a69f09f8d30b296bae049c`。上面的冻结 hash 和通过结果均属于该 HEAD 上的本轮未提交改动。

已只读复核共享文件差异：main 在 GeneralAuthoringDraftStore 的 session 路径新增恢复/确认及 form-source 验证；本轮在文件末尾新增独立分析 methods，未触碰这些 session 分支。main 的 manifest 增加第 1 期 PR2 组，本轮组仍仅追加在当前文件末尾。没有把新 main 合入或 rebase；与 PR #814 的整合验证尚未执行，不能把本报告当更新基线后的验收。
