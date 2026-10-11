# 内容发布：表单配置漂移修复与本机 PPI 隔离导入

状态：**READY（本机限定交付）**。2026-10-11。表单配置合同修复、真实冻结 PPI 的正式 owner 导出/独立目标安装与规定离线门禁完成；目标索引、模型试跑、正式发布/启用及验证机部署未执行，目标暂不可运行。

## 目标、边界与基线

一个目标：真实表单能力按既有发布、快照、ZIP 与正式目标创建 owner 迁移后，配置内容 hash 和逐路径文件 hash 相等，其他业务字段篡改仍被 drift gate 拒绝；再对真实 PPI 完成本机隔离导出/安装及目标资格检查。

工作区 `yxdp2-wt-contentrel`，分支 `fix/content-release-form-drift`，基线 `31b9e953cacf96ec1def48d710d98d4fb4e9199f`，含 BIN-PR4。起始未跟踪 `.codex-out/` 保留。已读 AGENTS 决策标准、两份优先文档、内容发布计划/PR1–5 报告、BIN-PR4 未闭合项、Skill 创建协议及能力来源索引。沿用用户已确认的整条内容发布接线；不创建或重新创作医学 skill，医学硬判 N/A。

实时认证库存接口可读：method types 13、capabilities 23、skills 3871、packages 81、KB 27，PPI 绑定 8。未把数量当资格或运行成功证明。本轮不部署工作树到 8000/3000。

禁止项按本机范围执行：没有 Git 写操作、SSH、服务重启、正式 skill 发布、正式库存安装、语言模型调用；不读取配置文件或输出凭据，不使用患者材料。临时依赖只复用主仓目录的 symlink。

## 三个字段的 owner、规则与最小修复

原始复现：四角色公开 fixture 经真实表单 prepare/generate、publish、preflight/export，再在独立目标 schema 安装，报 `general_skill_target_content_drift`。BIN-PR4 所列三个差异在本轮修复前的成功断言中实际复现；文件落盘成功不能算安装成功。

| 字段 | 源端生成规则 | 目标正式 owner | 决定 |
|---|---|---|---|
| `version.authoring_bundle` | 新表单走 `general_authoring_service._apply_deep_agent_skill` → Markdown 创建；`skill_service._create_general_skill` 的 INSERT 不保存该镜像，源为 NULL | `create_skill_version` 在 `resolve_skill_authoring_bundle` 后生成 section_schema/facts_contract/report_template/authoring_meta/reasoning_schema 五字段镜像 | 源内容 serializer 对缺省镜像按该五字段确定性构造并随包运输；已有显式镜像仍参与完整内容 hash，不改正式创建规则 |
| `version.output_object_types` | Markdown INSERT 未保存类型；此前 content serializer 将 NULL 变为 [] | `_normalize_output_object_types`：显式有效列表；medical_strict finding；deep_agent/workflow artifact；其他 consult_answer | 内容 owner 对 NULL/[] 直接复用同一函数得到有效默认值；非空显式列表保留，不改业务类型推断 |
| `version.output_schema.skill_meta` | Markdown importer 先检测模式，但 authoring apply 随后按 spec 覆盖 output_schema，真实表单不带此字段 | `create_skill_version` 在无声明时调用 `normalize_skill_meta`；`declared_patterns=[]`，检测来源/时间为派生字段 | 源 serializer 在字段缺失时复用同一模式 owner，保留空声明和确定性检测；不产生新的 detected_at。已有显式声明仍计 hash，未知字段仍拒绝 |

实现位于 `content_release_service._normalize_general_version_defaults`，由 `_general_configuration` 统一用于源导出和目标实际回读；快照已保存的子集在覆盖后也按同规则规范化。解码值深拷贝，避免修改调用者原始配置。预检和导出仍检查完整 manifest hash；生成时间不进入新载荷，避免每次生成产生不同运输 hash。

`_check_general_target` 仍重读实际配置、实际文件和绑定，再与源 content hash 比较；其 gate 没有改动。没有整体排除 authoring_meta/authoring_bundle，没有扩大业务字段忽略名单，没有修改 create/version 的业务规则，也没有新增 DDL、runtime、模型或接口。

## PPI 现场发现的两个内容 owner 不一致

1. 8 份源资料均 `index_status=success` 且 `is_searchable=true`；其中 7 份为 `ready_with_warnings`、1 份为 `ready`。内容候选、目标复用及 reconcile 已接受这两个可用状态，D8 的 library/KB owner 也明确说明 warning 仍属 success。只有 `_portable_uploaded_knowledge` 要求严格 ready，实际报 `uploaded_knowledge_not_ready`。本轮让它遵循同一可用状态集合；processing/failed/deferred、索引失败、不可检索仍拒绝。不改源资料状态，也不把警告删掉。
2. PPI 主 metadata 具有自动 batch intent/entry，但创建时 authoring_bundle 镜像只有同一个 intent；`authoring_table_batch_service.materialize_table_batch_after_publish` 只更新主 metadata。原 codec 因镜像缺 entry 报 `general_skill_batch_dependency_incomplete`。只在镜像 intent 精确等于主 intent、镜像尚无 entry、主 entry 存在时补齐生成回链。显式/不同回链不改写。judge 内容 hash 同时拆除主/镜像的这两个自动引用槽位，完整单对象 hash 仍包含它们和精确 batch hash。

目标安装从主/镜像同时删除源自动回链，不携带源 draft 运行授权。主 metadata 仍是目标 lifecycle 回链 owner；回读先核主回链等于已登记 target batch_link，镜像仅接受创建时的 pending 状态，再逆映射具名引用用于内容比较；其他镜像内容照常比较。实际目标版本/pin 仍由原 prepare-batch/compile/freeze owner 生成。

这些改动均由本次真实 PPI 导出失败直接要求，仍在内容 owner 内；不是扩大知识索引或运行安全政策。警告详情和可运行资格在目标重新形成。

## 已确认的真实源与隔离方式

| 项目 | 本轮现场值 |
|---|---|
| PPI skill | `3bf06e57-fdab-41a1-9e67-190650b90d08` |
| 精确发布 version | `0d2b9708-8c18-43ce-8f5f-899786cefbff` |
| 源 runtime | 已发布、ready；deep_agent/tool_runtime_v1 |
| 源关联 batch | `2542306c-bae9-4efe-8aba-0aaeb270c51a` / `15c179fa-7fe1-4fc6-b68c-63b7615edbb4` |
| 源 KB | 8 份原件全部可读，逐件 SHA-256 与 files 行一致 |
| 只读真实闭包 | 10 资产：8 uploaded_knowledge + general_skill + general_workflow_v2 |
| 单对象内容 hash | `sha256:86251bf251a2df6679bb7edb510d2f5f437d4ca3be5f7630d4a69ed7a14924a4`（真实源只读 serializer、ZIP 载荷及目标回读相等） |

本机正式库连接以 `default_transaction_read_only=on` 建立，并核 `transaction_read_only=on`；只 SELECT 选定能力、batch、8份绑定文档/原件和对应 package。没有读取患者库/运行样本。

为满足不写本机正式库存，正式 create/preflight/export 不向主栈发 POST：先原样冻结精确行、发布快照和原件到本轮独立测试库中的源 schema，再调用本工作树原正式内容 owner；导出 ZIP 再安装到同一独立库的另一个空 schema，源/目标 storage 分开。这证明正式 owner 与真实冻结内容的本机迁移，不声称已通过主栈 HTTP 页面操作或已部署本工作树。

源 snapshot loader 保留原 source IDs、发布位和 readiness 值；仅复制数据时以事务局部 replica 模式保留其既有 active parse/projection 指针，避免搬运与导出无关的整套解析历史。该设置在复制 commit 后核已恢复 origin；正式导出、目标安装的事务均保持正常门禁。目标没有复制源版本、ready、parse/projection 或运行证明，完全由正式 import/create/KB registration 生成。

## 本机真实 PPI 正式导出与安装结果

正式源链为 `create_content_release → preflight_content_release → export_content_release`；目标链为 `create_content_deployment_from_archive → preflight_content_deployment → install_content_deployment`。源和目标均使用原正式 owner，目标未 stub 创建、导入、绑定、就绪预检或队列。

| 项目 | 实际结果 |
|---|---|
| release / deployment | `3d625600-3e2a-46f4-be1a-0dd0a73ecca8` / `10934a8d-9d6e-4770-855c-dbfe0b0a143a` |
| 目标初始库存 | skills 0、KB documents 0；源 skill ID 不存在 |
| 目标新 skill / version | `7640fb72-d2cb-4fd9-b4f7-2f88fb2d998f` / `e68fa474-8e41-4ee0-ab50-0ee781212c3a` |
| ZIP | 13,187,362 bytes；SHA-256 `7effe0f2f4032484cb25e53f938419b78575571cb1a8439f0ade4f89dbc5e8af`；本机保留 `/tmp/contentrel-checks/ppi-content.zip` |
| 单对象 source/target hash | 均 `sha256:86251bf251a2df6679bb7edb510d2f5f437d4ca3be5f7630d4a69ed7a14924a4`；目标实际回读完整配置、文件和绑定后计算 |
| SKILL.md | 17,416 bytes；SHA-256 `3b704fcb5d361261f11af42885b92d9a0308a6cab4dad195c3f33cdf6a5fdc21`；源 snapshot / ZIP / 目标 bytes 相同 |
| references/method.md | 11,340 bytes；SHA-256 `bfe7f9e65b48c7f7f946a19d988701c55a7f52d1d526a34d60276728451fd055`；三端相同 |
| 知识迁移 | 8 份原件随包注册为新目标系统资料，逐件 hash 相同；8 个新目标 doc/file ID；均 owned=true/reused=false |
| 绑定 | 8 份均 reference / specific_skill / enabled=true / priority=0；逐绑定与包中语义相等 |
| 重放 | 同 ZIP 返回同 deployment、同精确目标 version，不重复创建 |
| 单对象安装阶段 | content_verified，is_published=false，runtime_status=NULL |
| 部署状态 | indexing；8 份资料为 pending/processing；正式 ensure/reconcile 任务只入本次私有 Redis，无 worker 执行 |
| 批量阶段 | item 为 validation_required，install_stage=awaiting_single_publish；目标 batch 尚未创建/冻结，源 batch 身份只作来源审计 |
| 可运行资格 | 暂无；allowed_actions=[]；资料索引与目标正式证明完成之前不发布、不启用 |

本轮没有伪造源 proof、目标验证回执或索引成功，没有用 mock 文本/假向量把 PPI 标成可检索或可运行。PPI 的 model provider 调用为 0；未进行单对象/批量试跑、目标正式发布或启用。

本机包 manifest 的构建身份是当前未提交工作树的基线 SHA，实际实施证据由 baseline 加六文件冻结 hash 定位；不将这个 ZIP 当作已包含修复 commit 的验证机交付包。验证机许可及修复 commit 确定后须按真实目标 identity/SHA 重新导出。

证据：[PPI 映射、文件与资料状态](content-release-form-drift-e2e.evidence/ppi-e2e.json)、[正式库只读闭包](content-release-form-drift-e2e.evidence/ppi-readonly-closure.json)。只保存 ID、hash、状态和绑定语义，不将原始资料、患者材料、凭据或源配置全文提交到仓库。

## 验证机导入前准备清单

1. Claude 另行取得验证机部署许可。确认实际目标代码 SHA 已包含本修复及 BIN-PR4，并与发布包 `target_requirements.git_commit_sha` 精确一致；本机包的隔离 target_environment_key 不能直接冒作验证机包，须针对真实验证机 identity 重新正式导出。
2. 用管理员认证查询目标 capability，至少具备 `content_release_v1` 和 `content_release_general_skills_v1`；检查空间、存储路径、原正式 worker/Redis/Qdrant 与维护窗口。确认没有受影响的活跃父/子运行，不自动取消。
3. 本包携带全部 8 份资料原件，无需目标事先按源 doc/file ID 建库，也不需要访问本机。若目标已有资料，只在原文件 hash、元数据、权限和状态唯一匹配时复用；个人资料不能自动变成系统授权，多候选/失败索引须处理，不靠同标题合并。
4. 管理员必须经正式设置 owner 明确保存 OCR 策略，可选择 disabled/local_trusted/external_authorized；禁止因为源资料 warning 而默认授权外传。目标按自己的策略重新解析/索引，不复制源 success/ready/projection。
5. 源 warning 包括 `figure_structure_unverified` 和 `program_recognized_unreviewed`。目标仍需审核自己的结构状态、警告与原文可用性，尤其未审核程序识别内容；安装 content_verified 不代表检索或原文已交付。8 份目标资料需达到可检索状态，并通过 scoped retrieval/probe 和实际原文核查。
6. 检查完整 desired state 与目标 current/base/backup receipt。同名/同code、同源非受管资产不能自动接管；已有其他受管内容不可被本包遗漏而隐式移除。升级的 skill 级 KB 绑定集合必须保持原合同，不在此次安装顺便改旧发布版的绑定。
7. 重新核目标真实模型 registry/路由资格、预算和证据/完成合同；禁止 MiniMax。源发布/ready/model provenance 不授权目标运行。本轮没有调用模型，也没有证明验证机模型合格。
8. 安装后先完成资料索引、单对象精确 saved-version 的正式验证；再经原 prepare-batch 动作发布单对象并创建/冻结目标 batch，检查 frozen judge 是新目标精确版本；源 batch 不直接可运行。之后完成三对象批量 proof、Excel/回执与启用。试跑材料须脱敏，runId 一经取得先保存，超时续查原 run，不盲目重发。
9. 准备备份/恢复锚点。空目标首包无旧版本/旧 content receipt 时，原恢复 gate 可能进入 restore_required；不能用伪回执或 SQL 发布位冒充可回退。保留 journal、fence、资料和精确 refs，由管理员确认后续恢复动作。

## 验证记录与后续

最终定向：**473 项，失败 0、错误 0、跳过 0**，69.432 秒，runner exit 0。涵盖 content release/contract/codec/general export/install/lifecycle、表单、BIN-PR4、snapshot/resources、authoring/version/package 和相关前端 contract；其中本轮默认值/镜像/readiness 模块 8 项。

真实四角色 fixture 使用 BIN-PR4 的有效小 xlsx/docx/png/pdf，分别为 input_sample、output_sample、template、reference，经正式表单创建、未发布版本、publish、快照和内容 ZIP 导入一个独立目标 schema。源四个 file_id 在目标不存在，源 resolver 调用被设为失败；目标安装到 validation_required，源/目标 content hash 及 ZIP/目标每路径 hash 相等，目标文件事实 digest 与源相等、baseline 使用新目标 version、不含源 file_id。同包重放返回同部署/精确版本，目标只有一个版本。

PG 负例实际修改目标 logic_notes、skill_config、authoring_meta.evidence_required，三者均由未改动的 `_check_general_target` 报 general_skill_target_content_drift。纯配置用例另核三个字段的显式业务变化会改 hash、未知 skill_meta 字段拒绝、false/0 的业务配置仍受保护、预检/导出的缺省结果确定且不修改调用者配置。

公开 fixture 的模型 route/readiness 使用既有离线替身；替身保留正式 preflight 的 readiness 持久化副作用供 batch compiler 核验。它证明事务/配置/文件/gate，不证明真实模型资格。表格型 fixture 自动生成的 batch 尚未经正常资格/发布，正式源 export 仍拒绝 skill_version_not_published，未用 SQL 发布 batch 或伪造 proof 来把这个负例变成成功。

平台最终验收：**2708 项，失败 0、错误 0、跳过 0**，711.426 秒，runner exit 0，清理也退出 0。`scripts/acceptance/run_platform_acceptance.sh` 按完整默认 manifest 执行；本轮只在末尾追加一个 8 项组，原 116 个组的内容和顺序经 HEAD 对比保持。没有另跑未要求的 test-all 或大型模型 benchmark。六个实现/测试/manifest 文件在最终运行前后 hash 相等，`git diff --check` 通过。

PPI 安装 runner exit 0，3.68 秒；结束后再次从正式库只读计算闭包，单对象和 batch 内容 hash 仍与本轮 ZIP 相同。该读回不产生新 release 或运行。

较早平台 2704 项虽然零失败/错误/跳过，但其后还有 PPI owner 修复，不计最终冻结源码验收；其外层首次清理见到尚未自然释放的连接，未删除该库，之后复核连接 0 才删除。精确终止中途 runner 的进程元数据读取被沙箱拒绝，未猜 PID/杀进程，旧套件自然结束后才启动下一套。前期 source snapshot seed 的适配/投影指针触发器、生成时间造成运输 hash 变化、batch 镜像回链不完整、table fixture 未发布 batch 等失败均未计为通过；生产 gate 没有为测试绕过。

所有套件串行；每次启动前读 pg_stat_activity，达到 45 就每分钟等一次，本次实际启动计数均低于 45，最终定向为 29、最终平台为 27。测试库名称及隔离日志记录完整，连接日志仅含本轮 contentrel_*_test 库，非本地/正式 Redis/Qdrant 连接尝试日志均为 0 bytes。**本轮 16 个精确测试库最后均不存在、活动连接 0**；不使用 FORCE、不终止他人连接。测试 storage/私有 Redis 随进程退出清理；原件冻结副本和 ZIP 只保留在本机 /tmp 供追溯。

三条本轮创建的依赖 symlink 已逐条核精确目标后移除，主仓实际目录不动。HEAD 仍为基线，index 为空，未 stage/commit/push。运行期间共享 origin/main 更新到 `201919ff34baef986c1108da9770b2b6a533a178`；只读核实 81 个增量文件与本轮生产 owner 无重叠，唯一共同文件是 offline_manifest.json。本结论仅证明原冻结基线加本轮补丁，不声称已验证后来 main 的组合；Claude 集成时必须保留两边末尾验收组，不在本工作树擅自 rebase/merge。

证据：[定向结果](content-release-form-drift-e2e.evidence/backend-targeted.json)、[平台结果](content-release-form-drift-e2e.evidence/platform.json)、[库清理](content-release-form-drift-e2e.evidence/all-database-cleanup.json)、[冻结文件](content-release-form-drift-e2e.evidence/frozen-files.json)、[最终隔离/依赖复核](content-release-form-drift-e2e.evidence/final-verification.json)、[日志 hash](content-release-form-drift-e2e.evidence/log-hashes.json)。原日志位于 `/tmp/contentrel-checks/{backend-targeted,platform,ppi}.log`，仓库证据只保留安全摘要。

Now：本机字段合同修复、公开 fixture 正反例、真实冻结 PPI 的正式 owner 导出/隔离安装与离线门禁。Later：获许可后的验证机实际部署、索引、真实单对象/批量模型验证、发布启用及浏览器验收。Not needed：新基础设施、历史回填、DDL、模型/预算/证据门改造或生成新的 PPI 医学正文。
