# PR2：精确发布版本导出与闭包实施报告

状态：**READY（仅 PR2 实施与离线验证）**。不代表目标安装、发布或 PPI 真实迁移验收通过。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-release`；分支 `feat/content-release-general-skills-pr2`；实施基线 HEAD / 本地 origin/main 均为 `b4c834ad6c33a75623a113c12c01cc5eeceaa4e6`（已含 PR1、#805）。原有 `.codex-out/` 保留。

## 冻结目标与原因

只实现批准计划的 PR2：源端选定精确已发布普通能力版本，导出原快照 bundle bytes、完整业务配置及有界知识/自动批量闭包；预检后任何内容、依赖或运输载荷漂移都必须阻断导出。完成条件是该 serializer 正反例、隔离 PG 和离线 ZIP 校验通过，默认验收零跳过及 test-all 成功。医学硬判 N/A：本 PR 不生成医学结论，也不改变专业声明或运行证据门。

已读 AGENTS.md Decision and Execution Standard、两份优先架构文件、Skill 创建协议/能力来源索引、批准计划及 #805 修复报告。沿用用户本轮明确确认的 PR2 接线；现场回查普通能力 codec、发布快照、KB 原件/绑定、自动批量生成、V2 编译及 qualified_definition owner。未通过业务库或真实模型重新做库存/端到端验收，不把源码存在当环境可用。

原因链：service 未接受 general_skill → 不会读取普通版本快照/配置 → 批量仅检查顶层节点，无法证明嵌套 judge → 无自动 KB/批量闭包 → 预检只比较 desired_state_hash，不能发现不参与内容投影的运输字段变化。此次在现有 owner 接通，不新建导出框架。

## 改动与数据/接口

| Owner | 结果 |
|---|---|
| `content_release_service.py:_normalize_selection/create_content_release` | 接受 general_skill，skill/version 必填；创建时解析并固定关联批量精确版，持久化 sealed_collection、selected_general_batches、collection_frozen_at；显式要求两个 capability。 |
| `_general_rows/_general_configuration/_portable_general_skill` | 关联读取选定 skill 与精确 published version，补齐快照没有保存的业务字段。所有当前行字段先做 inventory，未知填值阻断；已知临床专用非空配置阻断。保持 false/0/空列表；不继承 latest，不重建 SKILL.md。 |
| `_read_general_snapshot` | 只复用 `get_version_snapshot` 读取，不调用 snapshot 创建 owner。核身份/digest、source/compiled/bundle 的逐 path/size/hash 和实际文件集合，拒绝缺件、多件、软链接及路径逃逸；bundle 原 bytes 入包，支持二进制；default 明确无包，deep_agent 必须原 SKILL.md。 |
| `_resolve_general_release_closure` | 当前 skill 级 reference/specific_skill 绑定全部自动入包，保留 enabled/priority，原文经 KB → files 读取，覆盖个人库存储。未支持的 sample/global/data_source 等当场阻断。KB 是导出时冻结的当前集合，不声称还原历史发布时绑定。 |
| `_portable_workflow_v2/_editable_workflow_definition` | 仅对普通能力关联的自动批量允许 qualified call_skill 图；递归核唯一 judge、editable pin 与 source frozen pin 一致、精确 published batch、无额外 child/knowledge/model/external 依赖。源 frozen 授权删除，只记录源 judge 身份供审计。批量独立 bundle 不在此范围，明确拒绝，不漏文件。既有独立 pilot 门禁保留。 |
| `_serialize_release/preflight_content_release/export_content_release` | 自动闭包与显式重复选择去重，身份/版本冲突拒绝；summary 展示依赖和精确来源。预检可更新当前 KB 集合，但不跟随新批量版本；导出重算 desired_state_hash 和完整 manifest_hash，配置、原文、绑定、provenance 变动都要求重新预检。已导出的 ZIP 保持封存。 |
| `general_skill_release_codec.py/content_release_contract.py` | 新增有界批量内容投影及 ZIP 内层复核；核 batch hash、唯一 judge、逻辑依赖、源 pin 与 general payload 对应，不能仅相信 summary 或外层 checksums。宿主白名单补齐实时 skills 行中的 ACL/归档字段，作为源宿主字段排除，不成为目标授权。 |
| `offline_manifest.json` | 在文件末尾追加新默认组 `内容发布普通能力PR2精确版本导出与闭包`，无私有资料依赖。 |

POST 和下载 URL 未变，API request 的 general_skill Literal 已由 PR1 提供。本次不改前端、候选列表、目标 capability 广告、目标安装或启用 owner。目标没有完整生命周期 capability 时仍拒绝新包。

**DDL：无。** 没有新增表/列检查或热路径 DDL。隔离 PG 测试用 `init_db → init_pg_tables` 的 #805 统一启动 owner 初始化已有 schema。

内容边界：版本 row 是完整业务配置主源；snapshot 仅覆盖 source/compiled 中已有字段，二者通过内容投影比较。`snapshot_fields` 与 `configuration_source` 明确记录这个限制。源绝对路径、凭据、旧 proof/approval 不随普通载荷导出；manifest 的原 bundle_root_path 去除，未改写原快照。

自动批量与单对象互有引用，直接互含完整 content_hash 会形成循环。`general_skill_judge_content_hash` 只拆除自动批量 intent/entry 与该批量 dependency；其余提示词、合同、工具、资料及 bundle 内容全部参与 judge hash。`general_batch_content/v1` 用 asset_key + judge hash 替换 graph 的已知 skill/version 槽位，单对象完整 hash 仍包含批量 hash 和回链。因此两者既能确定性封存，又不忽略真实业务变化。运输 hash 始终核完整 bytes，源 UUID 不通过正文替换。目标重绑、重新 freeze 和正式 gate 仍留 PR3/4。

## 已执行验证

最终专项：74 项，失败 0 / 错误 0 / 跳过 0，退出码 0（3.231 秒）。包含本次 33 项 serializer/隔离 PG 回归、6 项既有 service、29 项 PR1 codec、6 项既有 contract。

覆盖 default 无 bundle、deep_agent 二进制原 bytes、八项合成 PPI 形状声明/角色/证据要求保留、八份个人库原件闭包；缺 snapshot、缺/多/改 bundle、原件不可读、symlink/path escape、row-vs-snapshot 业务漂移、未发布、临床冒充、unknown false、unsupported binding、batch 未发布/错 profile/错 editable 或 frozen pin/额外嵌套 child/嵌套 external action/额外源 frozen 依赖；精确版不追新增发布行、KB 集合变动需要重新预检、完整运输字段漂移阻断、封存 ZIP 重放只读、general+batch ZIP 离线解包内层复核。

合成 PPI 形状证明 serializer 不丢字段，不代表真实 PPI 业务能力验收。未使用私有 PPI 资料、真实模型或现有业务服务。完整本机 PPI → 目标端 E2E 留 PR5。

最终平台验收：`scripts/acceptance/run_platform_acceptance.sh` 执行 1,569 项，失败 0 / 错误 0 / 跳过 0，退出码 0（425.161 秒）。最终 `scripts/test-all.sh` 退出码 0：后端 13,892 项，失败 0 / 错误 0，114 项既有条件跳过，实际执行 13,778 项（925.956 秒）；HMAC pytest 3/3、0 跳过（0.11 秒）。PR2 新增 33 项在两个门禁中均完整执行、0 跳过。

全仓跳过项不计已验证：包含显式 opt-in PG 组、私有历史资料/模型 capture、退役合同、Docker/sandbox/OS ps 元数据、未编译 Node projection 等。完整清单 `/private/tmp/content-release-pr2-full-skips.txt`。前端文件未改，npm/tsc N/A；脚本中的既有前端用例按指定 FRONTEND_TEST_NODE_MODULES 执行。

两个最终脚本均显式指定 `postgresql://postgres:postgres@127.0.0.1:5432/<本轮独立库>_test`、`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules` 与各自 `TEST_ISOLATION_REPORT_DIR`。`tests.support.test_env` 在 app 导入前开启 DB/网络隔离、mock 与独立 storage/Redis；两个连接审计日志只包含对应的本轮测试库，没有 pharmacy_review。测试固定在本分支 HEAD 加本轮未提交源码上，最终源码 SHA256 复核无漂移，`git diff --check` 通过，索引为空。

| 日志 | SHA256 |
|---|---|
| `/private/tmp/content-release-pr2-focused.log` | `362ab6f3f29c5ab5221c4d757a4a9564c6b61b8034d0e1f63343217ede8ecd38` |
| `/private/tmp/content-release-pr2-acceptance-final.log` | `417ef61fbca40af4fdbb938e3887e04796008a22154fb597cf6b60ecc135fe9b` |
| `/private/tmp/content-release-pr2-full-final.log` | `dd8c75674637d80fc8197261649abfc16dd6e66a26f2bfb3a7509c7d198e3159` |

源码冻结清单 `/private/tmp/content-release-pr2-source-hashes.txt`。收口前为完善精确封存而主动中断的首轮两个门禁，不计通过；上述最终门禁均完整运行结束。

## 计划外改动

1. 既有 `_portable_uploaded_knowledge` 将 resolve/read 的文件系统错误转换为 `uploaded_knowledge_source_unavailable`。隔离 PG 原件缺失实测原代码抛裸 FileNotFoundError，绕过 preflight 的结构化阻断；不修会使计划规定的个人库原件不可读反例成为 500。保留 storage boundary 与原文件 hash 校验，无新存储机制。
2. `preflight_content_release` 对 exported 状态只返回封存结果。原 owner 允许重预检已导出包并覆盖其 hash/status，会破坏“ZIP 生成后只读”的 PR2 完成条件；本次 PG 回归证明原 ZIP/hash 不受源后续变更影响。
3. `general_skill_release_codec` 和 archive contract 补充批量投影/复核及实时宿主字段 inventory。源 serializer 需要表达精确自动批量，又不能产生互递归 hash 或把源 ACL 当目标业务内容；复用 PR1 stdlib codec，确保离线和后端同规则，不引入新 runtime 或目标写路径。

## 收尾与边界

Now：PR2 精确源导出、闭包、确定性封存及规定离线检查。

Later：PR3 目标草稿与 KB 复用、PR4 proof/正式发布/重绑/启用、PR5 UI 和真实 PPI E2E。

Not needed：模型/预算/证据门变化、DDL、新服务、任意递归工作流迁移、真实模型、SSH、业务库改写或服务重启。

未 commit/push，未写 pharmacy_review，未操作原 `.codex-out/`。以下五个本轮独立测试库均已删除，并通过 pg_database 查目录确认不存在：`content_release_pr2_unit_test`、`content_release_pr2_acceptance_test`、`content_release_pr2_full_test`、`content_release_pr2_acceptance_final_test`、`content_release_pr2_full_final_test`。只删除本轮库，没有使用 FORCE 或终止业务连接。

`backend/.venv` 与 `agent-runtime/node_modules` 在复核为本轮创建、目标完全一致的软链后 unlink；主仓依赖保留，未安装依赖、未创建 frontend/node_modules 软链。业务服务未启停。

收尾发现共享本地 `origin/main` 被外部操作更新至 `5f9bf7ddab4f97f3d28839fd2ad8881d06ee4253`（#809 AI annotations PR1）；本工作区 HEAD/源码/索引未随之变化。已实读增量文件清单和两处 authoring/capability owner diff：与本轮源码无重叠，仅 offline_manifest.json 末尾各增一个独立组。当前 READY 与测试结果严格对应初始基线 `b4c834ad6` 加本轮 diff，不声称已验证 #809 组合；后续集成需同时保留两个验收组。本轮未擅自 rebase/merge 或扩到 annotations。
