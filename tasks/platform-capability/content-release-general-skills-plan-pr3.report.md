# PR3：目标普通草稿安装、知识复用与安全升级实施报告

状态：**READY**。仅 PR3 草稿安装实施与离线门禁完成；不代表正式发布、启用或真实 PPI 迁移验收通过。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release`；分支 `feat/content-release-general-skills-pr3`；实施基线 HEAD / 本地 origin/main 均为 `1dcae2f7051f76164f6fc46940111870dff0e42e`。已有 `.codex-out/` 保留。用户已明确批准按计划实施 PR3，沿用原接线确认，不重复申请授权。

## 冻结目标与原因

只安装 ZIP 中的普通草稿：先注册/复用知识，再导入原 bundle，通过正式 skill/version owner 保存、重绑并回读内容；同源升级保留旧版本，同包续跑不重复创建；碰撞、权限/内容漂移、绑定变化和隐式移除均阻断。完成条件：计划规定的公开 fixture 正反例与 PG 故障恢复通过，默认平台验收零跳过、test-all 成功，测试资源清理完成。

医学硬判 N/A：本轮不创作医学判断，不改变原专业声明、模型、预算或证据门。

已读 AGENTS.md Decision and Execution Standard、两份优先架构文件、Skill 创建协议/能力来源索引、批准计划与 #805 修复报告。现场读取 formal create、package 导入、KB 注册/绑定/ensure、部署 generation/journal/fence 及既有 codec/export owner。复用代码事实已核实；没有重新读取业务库存，没有把测试库 fixture 当真实平台资产或模型可用性证明。

原因链：安装按 asset_type 排序 → 普通能力没有分支且资料总是新建 → 无目标文档映射/完整草稿内容回读 → 仅按 key/hash 判断升级可能接管异源对象、改动旧版本 skill 级绑定或遗漏其它受管资产。此次只补现有目标安装 owner。

## 实施与数据/接口

| Owner | 结果 |
|---|---|
| `preflight_content_deployment/_check_general_install_plan` | 内部接受已定义的 general capability，公开 capability 集合保持未宣告。核完整 desired state、源 environment/skill、精确源 version 身份（空目标也必查）、同 code/同名及改名后的同源碰撞、当前内容/ready、绑定集合、活跃运行和知识复用资格。安装前复核；预检结果仍沿用 blocker JSON。 |
| `install_content_deployment/_materialize_general_skill` | 显式知识→普通单对象→工作流排序。原 bundle 用 `import_local_skill_package` 安全导入，包含二进制；原 `skill.pkg.json` 声明与外部载荷配置冲突拒绝。正式 `create_skill/create_skill_version` 保存完整配置，不写发布位/ready，不用 AI apply。正式 owner 的规范化若改变内容，回读投影拒绝，不以 SQL 修合同。 |
| `_general_target_payload/_check_general_target` | 重新读 skill/version、实际 bundle 逐文件 inventory/hash、实际 KB 绑定，仅逆映射具名 doc 资源引用。校验内容 hash、独立来源 metadata；未知目标字段仍经原 inventory 拒绝。暂存 refs 的 hash 与身份错配也阻断。 |
| `_rebuild_general_skill_kb_bindings` | 正式 `bind_existing_doc`；保留 reference/specific_skill/enabled/priority，重复但语义不同拒绝。两条逻辑依赖不能压成一个目标绑定。绑定完成后回读完整投影并提交 verified stage；受管升级不改旧绑定集合。 |
| `_materialize_uploaded_knowledge/_general_document_candidate` | metadata+原文重算逻辑 content hash、原文件 hash + 系统权限 + title/type/version/effective_date 唯一匹配；多候选带目标 doc IDs 阻断。ready 同 hash 文档复用且不入队；原文件已有但没有 KB 时正式注册逻辑文档并 ensure；pending 文档复用/ensure；失败索引不伪装 ready。个人/归档原件不复用、不扩权限，包原文注册独立系统副本。元数据冲突建独立文档，不修共享文档。旧受管 refs 若缺少原件 hash/语义审计则明确报 `general_knowledge_managed_metadata_missing`，不盲用旧 IDs。 |
| `_staged_target_refs_exist/reconcile_content_deployment` | 暂存 refs 核精确 skill/version 配对、hash，以及目标原件/权限/元数据。复用原 generation/lease/owner CAS、逐 item commit、失败 journal 和 scoped retrieval probe。旧 generation/owner 回执忽略；队列失败续跑复用已提交 IDs。 |
| `create_skill/create_skill_version` | 最小扩充正式创建：agent_product_profile；admin-only 内部 `content_release_metadata` 来源参数；在同一正式 INSERT 保存 source/ref/staging、原 authoring_source/pack_format/asset_source_mode/auto-select 声明。保持已有配置/运行声明校验与默认行为。 |
| `_removal_blockers/activate_content_deployment/prepare_content_restore_handoff` | 复用资产 removal 显式拒绝；含 general 的包不隐式移除任何已有 active 受管项。PR3 显式关闭 general activation/restore，避免草稿被旧 owner 误计为已启用。 |

`target_refs_json` 新增 source identity/精确 source version、source payload 审计、document_map、binding_refs、owned/reused、before refs、content_projection_hash、install_stage；`result_json.install_plan` 保存顺序和批量延后准备计划。保留原 `authoring_meta.schema_version/evidence_required/brief` 等声明，迁移来源仅在 `authoring_meta.content_release` 子对象；不复制源 proof、approval 或运行授权。

关联自动批量仅登记 `awaiting_single_publish`；源批量 IDs 不写入目标运行配置，target 没有伪造 batch version。普通单对象的 batch backlink 以明确 pending 审计参与安装比较，不能把待准备阶段当可运行批量。发布、prepare-batch、真实 proof/新 hook 与 UI 均属于 PR4/PR5，本轮未实施。

无新表/列/索引或请求时 DDL；全部 PG fixture 通过现有 `init_db → #805` 统一启动迁移 owner 建结构。

## 测试与证据

新增 `tests.unit.test_content_general_install` 37 项，公开合成内容、不依赖私有资料；在 `offline_manifest.json` 文件末尾追加单独默认组，并纳入 3 项既有工具声明回归（本组共 40 项）。

定向最终日志 `/private/tmp/pr3-targeted-final.log`：新增模块、既有部署、general codec、PR2 导出及工具声明共 **123 项通过，0 失败、0 错误、0 跳过**，8.727s。覆盖：default/deep_agent、二进制原字节、完整配置/绑定投影、同包重放、同源同 hash 精确版复用、新版升级/旧版仍在、异源/异环境/同名/同 code/同源改名、身份/hash/内容/ready 漂移、活跃运行、绑定变化/重复语义/重复目标、完整 desired state 遗漏、个人库不可提升权限、同 hash ready/无 KB/元数据冲突/歧义/失败索引/不可读原件、文件落盘后 DB 保存失败、已提交知识保留、KB enqueue/reconcile enqueue 失败续跑、模拟 worker 重启后的 reconcile（从持久化 journal 重查）、旧 generation/owner 忽略、批量 pending 与 activation/restore 关闭。

PG 中的既有 activated/published/ready 仅为测试直接构造的历史状态 fixture；没有执行真实 publish、模型、child 或启用。enqueue 与检索 probe fixture 使用 mock，证明事务/状态/调用契约，不证明真实解析索引或原文实际交付。

前一轮完整 test-all 执行 14,073 项，发现 1 失败、1 错误（114 项既有默认跳过）：两个既有工具声明测试使用 `params[-2]` 读取 INSERT 字段位置，正式创建新增列后不再对应工具列。已改为按实际 INSERT 列名匹配值，原持久化/继承断言保留；实际 PG 回读检查此前已通过。最终两个门禁均从冻结源码重新执行。

最终 `scripts/acceptance/run_platform_acceptance.sh`：**1,753 项，0 失败、0 错误、0 跳过，通过**，528.393s。使用独立 `content_general_pr3_acceptance_verified_test`，指定主仓 frontend node_modules；不是排除失败项后的部分验收。

最终 `scripts/test-all.sh`：**退出码 0**。后端 **14,073 项，0 失败、0 错误，114 项既有默认跳过**，1544.486s；HMAC proxy **3 项通过**，0.13s。使用独立 `content_general_pr3_full_verified_test`。平台验收零跳过与全量 unittest 既有跳过分别列出，未将跳过算作通过。

收口期间较早启动、主动中断或不对应最终源码的门禁均不计通过证据。系统拒绝终止部分较早进程；最终执行使用新的独立库、独立日志，未修改或重启任何业务服务。

没有前端源码/API 类型变更，专门 npm/tsc N/A；指定 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules` 供既有门禁中的前端契约/Node 测试使用。

两轮最终门禁共同环境：`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`；各自 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/<上述独立库>`，`TEST_ISOLATION_REPORT_DIR` 分别为 `/private/tmp/content-general-pr3-acceptance-verified-isolation`、`/private/tmp/content-general-pr3-full-verified-isolation`。命令分别为 `bash scripts/acceptance/run_platform_acceptance.sh`、`bash scripts/test-all.sh`，无组过滤或放宽 skip 策略。

连接审计分别记录 7,202 / 11,026 次，唯一库名严格等于对应的独立库；源码、测试、manifest 共 7 个文件的 hash 在最终检查时与冻结清单全部一致。最终 `git diff --check` 通过，索引为空，HEAD 保持实施基线。

原始证据及 SHA-256：

| 本机文件 | SHA-256 |
|---|---|
| `/private/tmp/pr3-targeted-final.log` | `4b4e15e33f2294dd633e776da283ad801bd14c7880b7f5fbd60156a779edc43a` |
| `/private/tmp/content-general-pr3-acceptance-verified.log` | `f1e4d448510f23167d86eaaac7f2fe6008f590cfebb8b3046d4082483443fc96` |
| `/private/tmp/content-general-pr3-test-all-verified.log` | `87ecd730b36fb47d3156ce4e65cc491ed5896dc59e7d83c3950a3a9fc4938c22` |
| `/private/tmp/content-general-pr3-source-hashes.json` | `89bd7d09c99c40d09c342786b20dd8fd5a85577b18c94e15e2fbb98e366571bb` |
| `/private/tmp/content-general-pr3-cleanup-proof.json` | `031d82b39ff434477767922a621eee7968a87910a7f381b395c26b53efe20e28` |

## 计划外改动

1. PR2 `_general_configuration` 对正式 owner 的工具存储格式做精确解码：NULL → 空列表，严格的 `{schema_version: tool_runtime_tools_v1, enabled_tools: [...]}` → 工具列表。实际 PG 创建证明 default 空工具保存 NULL，deep_agent 工具保存带版本对象；PR1 codec 要求列表，原实现无法对这些真实创建结果执行源/目标投影。未知 object 字段或版本仍拒绝，不丢弃行为声明。
2. 共享 codec 对 `authoring_bundle.authoring_meta` 复用原 `_project_meta`。正式创建会把新的来源 metadata 同步到这个副本；原 codec 只排除顶层 metadata，使内容完全一致的草稿在回读时报 hash 漂移。定向实际 PG 复现并验证；业务 authoring 元数据仍参与内容 hash，不整体排除 authoring_bundle。

3. 更新 `test_tool_runtime_tools_plumbing` 两个过时的位置断言。失败原始日志 `/private/tmp/content-general-pr3-test-all-clean.log`；按 SQL 列名核工具 JSON，且核参数/列数一致和列名唯一。未改变生产存储行为或放宽预期，并纳入本次默认离线组。

默认 `prompt` adapter 是正式 owner 的推断输出，并被 catalog 禁止作为新显式选项。导入默认能力时使用该 owner 已有的 implicit-default 输入，再回读必须得到原 adapter；未改 catalog 的允许列表，也未引入新 runtime/选项。

## 收尾与边界

Now：PR3 草稿安装、知识复用、安全升级、故障续跑及规定离线检查。

Later：PR4 普通 proof/正式发布/批量 prepare/freeze/启用恢复；PR5 前端与一次真实隔离 PPI E2E。

Not needed：DDL、新基础设施/服务、模型/预算/证据门改动、真实模型、SSH、业务库写入或服务重启。

未 commit/push，未写 pharmacy_review，未触碰原 `.codex-out/`。已清理本轮全部 **11 个独立测试库**：`content_general_pr3_test`；`content_general_pr3_{acceptance,full}_test`；`content_general_pr3_{acceptance,full}_{final,gate,clean,verified}_test`。删除前核本轮库连接数为 0，通过维护库 `postgres` 按精确名称 DROP，未 FORCE/终止会话；删除后重查本轮库剩余数为 0。

已核原目标并移除本轮两条软链：`backend/.venv → /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv`、`agent-runtime/node_modules → /Users/ryan/Documents/dev/vscodeprjs/yxdp2/agent-runtime/node_modules`；核路径均不存在且非 symlink。主仓依赖目录未改动，日志/hash/清理证明保留在上述本机路径。

收口期间共享 `origin/main` 被外部更新至 `6f192df599fc39ada35c70e857b85460a21be840`（#813、#814、#815）。已实读增量文件清单：与本轮生产 owner 无重叠，共同文件只有 `offline_manifest.json` 末尾独立新增组；后续集成须保留所有组。本工作区 HEAD/冻结源码/索引未变，未擅自 rebase/merge；本报告验证的是初始 `1dcae2f7` 加 PR3 diff，不宣称已验证新增 main 组合。
