# PR1：批注合同、定位、固定规则投影

状态：READY。范围仅为已批准计划 §9 PR1；不是第2期完成、合并或上线结论。日期：2026-10-09。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authai`；分支：`feat/authoring-v3-ai-annotations`；开始与交付 HEAD 均为 `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`，未 fetch。已先读 AGENTS.md Decision and Execution Standard、两份优先架构文档及 Skill 创建协议/能力来源索引；用户本轮确认与 Claude 技术接线批准构成 PR1 实施授权。不创建业务 skill，不消费医学资产或迁移运行轨。

## 冻结目标与结果

目标：模型批注不得凭合法清单 id、错误理由或伪造坐标形成生成阻断；当前宿主已证明的规则问题独立保留，原文定位可靠降级。

因果链：实验中合法限制 id 可以配错 quote/理由 → id 白名单不证明执行要求 → 必须同时核对宿主当前事实、要求来源和原文位置；即使命中，公开必改也只能使用固定模板。字符串旧错误无法安全反推规则 → 仅在实际 validator 分支增加可选 code/location 诊断，原 blocking 返回和判定不变，未知结果保留原 owner 错误。

已实现纯 Python helper，无新增 API/DDL、表单持久域、生成门接线或业务 skill。模型未调用；不声称运行或临床结论有效。

## Owner 与改动

| 文件 | 实施内容 |
| --- | --- |
| `backend/app/schemas/authoring_annotations.py` | 冻结 snapshot/target/原文来源、宿主规则事实、模型受限输出、公开 annotation/evidence/envelope DTO；嵌套 tuple 与 frozen 保持不可变，extra forbid/strict、长度和每目标12条限制；宿主 hash 绑定 revision、mode、处理选择、原文、依赖、平台事实和可选路由 provenance。没有复制第1期 form DTO。 |
| `backend/app/services/authoring_annotation_service.py` | UTF-16连续 quote 定位与切片往返验证；重复/重叠出现返回 ambiguous 全部坐标，缺 quote 返回 missing，平台空字段 field_only；高亮区间只在同字段内合并，批注身份保留；目标/step/field/context 严格校验；模型必改降级、关联已有平台问题、按 location+quote+category+rule_id 机械去重。 |
| `backend/app/services/authoring_annotation_rules.py` | 从宿主当前已验证 check 建立清单、predicate/owner/fact hash 与固定模板；未触发/撤回不产生必改，unknown 与 unavailable 分开返回；required 只接受用途/输入/输出空值，ACL拒绝不保留资源名；现有 brief 稳定 code 直接投影，不匹配旧自然语言消息。 |
| `backend/app/services/runtime_capability_catalog_service.py` | 原 `validate_catalog_selection` 添加可选 `issue_details`；原错误字符串/顺序/去重不变，提供声明实际容器、列表索引及嵌套流程路径。外部操作不可用保持通用目录约束，不根据 operation id/显示名推断邮件或HIS语义。 |
| `backend/app/services/general_authoring_session_service.py` | 原 `validate_skill_candidate` 的 Pydantic 错误分支添加可选 code/location 诊断；原 blocking、规范化和 bundle validator 行为保留。未识别的旧错误仍走原返回。 |
| `backend/tests/unit/test_authoring_annotations.py` | 公开合成 fixture，离线确定性矩阵与 owner 投影/兼容性测试，不依赖 `.codex-out` 或私有实验原稿。 |
| `scripts/acceptance/offline_manifest.json` | 新模块进入默认验收组“创建能力批注合同、UTF-16定位与宿主固定规则”。 |

固定规则与模型判级：先独立投影平台问题；模型 suggestion 始终保持建议；模型 must_fix 只有 id、当前位置、宿主 requirement/span 和当前触发事实全部对应才关联已有 issue。其他情况清空公开 cannot_do_id/rule_evidence、source=model。HIS id + 邮件理由但 HIS quote 对应时，仅保留 HIS 固定模板；邮件 quote 不对应 HIS 要求时降建议，原 HIS 必改保留。去重在清空模型公开 id 前保存机械规则身份，不会吞掉不同规则或同一栏目内不同候选错误。

## PR1 确定性矩阵

| 要求 | 测试证据与结论 |
| --- | --- |
| 重复 quote / emoji / CRLF / 重叠 / 伪造 offset | `QuoteLocationTests`：JS UTF-16切片往返；不规范化换行/组合字符；重复含重叠匹配全部保留，不取首次；missing底部定位；同字段区间合并且身份保留。`ModelContractTests` 拒绝坐标、anchor/source/evidence/id/replacement 注入。 |
| 合法 id 无关 quote、HIS id+邮件理由 | `HostRuleTests`：正确 quote 只关联固定模板；无关 quote/错操作 id 降建议，宿主必改不丢；跨步骤/字段不可借用另一处 quote。 |
| 有/无/撤回操作，否定/未来/说明引用 | 无宿主证明的所有自由文字均建议；未触发或撤回没有必改；已有真实 issue 旁的否定/未来/引用文本不可借用合法 id。显式确认邮件/HIS要求与已验证不可用事实可投影固定必改。 |
| 未知目录、未知 code、读取来源不可用 | `unavailable/unverified` 不当作“能力不存在”；未知 code/旧 template resolution 错误保留未投影检查与原 owner 错误，不猜模板。 |
| ACL、ready、结构错误、输入合同 | 无权资源名称从完整公开快照移除；已授权业务名可保留；required仅三栏空值；实际 catalog/Pydantic/brief结果投影，保留原判定；结构缺项用 field_only。 |
| 正向保护 | Excel、按编号分组/合并、Markdown、ready网络和“未验收仍可创建”原文不会通过关键词产生必改。 |
| 数据依赖来源边界 | required_information仅是引用当前原文的模型提议，不能提交 present/missing 等列事实；表头/样例/合同字段比较留给PR2。 |
| 目标、跨栏原文、机械去重、绑定 | 七栏分别属于独立目标；稳定step_id、field_key严格校验；跨栏引用逐字来自显式完整context；不同原始rule id不合并，平台同事实重复稳定；hash绑定保留emoji/CRLF和context，原文/快照/输入不修改。 |

本轮不运行 §8.1 A/B/C真实模型、表头读取/双层列/已有年龄/合同与业务缺列比较、流程语义小稿、生命周期PG/Redis/DOM及浏览器。这些分别属于PR2–6，未作通过声明。PR1无新数据库接线/页面，功能PG与浏览器验收为 N/A；下述PG使用来自用户要求的既有全套回归。

## 执行验证

| 已实际执行 | 结果 |
| --- | --- |
| 改动前：`test_skill_brief`、`test_runtime_capability_catalog`、`test_general_authoring_session` | 97项，失败0、错误0、跳过0，5.247秒。 |
| 最终定向：以上三模块 + `test_authoring_annotations` | 171项（新模块74项），失败0、错误0、跳过0，2.853秒。 |
| `scripts/acceptance/run_platform_acceptance.sh` 最终完整重跑 | 1538项，失败0、错误0、跳过0，267.137秒，退出0。新模块已进入默认组。 |
| `scripts/test-all.sh` | backend 13874项，失败0、错误0，既有跳过114项，816.253秒；HMAC proxy 3项全部通过，0.17秒；完整脚本退出0。 |
| 最终 Git 检查 | `git diff --check` 通过；index为空、HEAD不变；没有stage/commit/push。原有 `.codex-out/` 和计划文件保留。 |

全套114项跳过保留原有条件，没有删除/改写测试来取得通过：61项需显式 opt-in 的PG测试，37项私有/历史资料夹具，12项已退役路径，2项OS进程元数据条件，1项真实sandbox/Docker smoke，1项预编译Node projector。跳过不算已验证；用户特别要求零跳过的平台默认验收及PR1新测试均为零跳过。

验证使用现有 test bootstrap：模型mock、禁用真实registry路由、隔离临时storage与私有Redis、拒绝非loopback网络及线上Redis/Qdrant端口。数据库连接审计中，baseline/focused/acceptance仅出现 `authai_pr1_20261009_test`，full仅出现 `authai_pr1_full_20261009_test`，没有 `pharmacy_review` 连接。两库均由本轮从空库创建；DSN分别为 `postgresql://postgres:postgres@127.0.0.1:5432/authai_pr1_20261009_test` 和 `postgresql://postgres:postgres@127.0.0.1:5432/authai_pr1_full_20261009_test`。

原始日志与隔离审计留在 `/tmp/authai-pr1-validation/`：`baseline.log`、`focused.log`、`acceptance.log`（首次环境错误）、`acceptance-final.log`、`full.log` 及各组 `database-connections.log`。这些不是新生产持久化或私有实验依赖。

清理已实际完成：两份测试库 DROP 后查询确认均不存在；backend/.venv、agent-runtime/node_modules、frontend/node_modules 三处软链在核对目标后删除，确认均不存在。未安装/修改主仓依赖，未写 `pharmacy_review`、重启线上/日常服务、调用真实模型、SSH、修改模型/预算/证据门或 commit/push。测试fixture创建的私有进程按既有测试隔离生命周期管理。

## 计划外改动

生产代码无计划外扩展。validator可选诊断、schema容量限制、无权名称清除和机械规则身份区分均为PR1既定合同/定位/固定规则投影所需，没有改原判定、模型/预算/证据门或接通后续PR。

验证环境补充：首次平台验收1538项、失败0、错误2、跳过0，两项既有DOM测试因工作区缺少 `frontend/node_modules/.bin/tsx` 无法启动。除用户指定的 backend/.venv 和 agent-runtime/node_modules 临时软链外，增加指向主仓的 frontend/node_modules 临时软链以完成既定脚本；不安装或改依赖，用后删除。延期会使用户要求的完整验收无法执行，未涉及新生产接线。

## 尚未接线与限制

- V3 form/card owner 尚未在该基线落地。`RuleCheck(proof=confirmed_requirement)` 是宿主 adapter 的明确输入合同，测试使用隔离 fixture；PR1不提供自由文字执行意图识别、要求确认UI或持久化机制。没有真实owner确认来源时不得据此升级自由文字为平台必改。
- 平台事实、ACL/ready、依赖与路由由未来调用 owner 构造；本轮 helper 不读实时数据库/catalog/API、不进行模型资格核查。未知分支不能借新模板解除旧 validator gate。
- 本轮未接 prepare/generate，因此不宣称线上生成无法绕过、revision/CAS/stale/取消已实现，也不宣称真实分析质量、时延或上线门槛已达标。
- Now：交付PR1 helper与公开离线验收。Later：按独立授权实施PR2–6。Not needed：任何本轮API、DDL、模型调用、服务重启、commit/push或上线。
