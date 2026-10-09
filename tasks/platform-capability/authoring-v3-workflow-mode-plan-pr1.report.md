# PR1：精确调用合同与显式 JSON 文本交接

状态：READY。PR1 已实施，最终离线验收完成；未提交、发布或部署。

## 冻结目标与授权

用户批准实施 `authoring-v3-workflow-mode-plan.md` 的 PR1（含 §4.4）；后续 PR 不在本轮范围。
分支 `feat/authoring-v3-workflow-mode`，开始 HEAD `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。
已读 AGENTS.md Decision and Execution Standard、最高优先级开发指南、canonical architecture、Skill 创建协议及能力事实源索引。已有用户与 Claude 技术接线确认，本轮进入实现阶段，不重新请求批准。

具体完成条件：读取精确已发布 child 合同；不混入最新版本字段；显式 `input_encoding=json_text` 才可静态通过已知 object/list → text；运行仍验证真实值、精确 child 文本输入及权限；语义 hash 纳入编码声明；完成计划测试与用户指定脚本。

原始因果链：`_v_skill` 拒绝已知 object/list → text；`exec_skill` 已对 dict/list 使用 JSON stringify，但没有显式声明；目录合同只反映 live published 选择，画布的固定 pin 没有独立输入投影。无需新 runner、schema 推断器或数据库表。

## Owner 与实现

| Owner | 实际变化 |
| --- | --- |
| `general_workflow_v2_registry.py` skill NodeSpec | 增可选 input_encoding，键须为 input_mapping 子集，值仅 json_text，最多 30 项。仍为 schema_version=1、17 节点。 |
| `general_workflow_v2_service.py:_v_skill` | 保留 required/key/source/权限/版本等原校验，只对声明项执行限定 transport 类型桥接；精确 child 目标必须投影为 text。 |
| 同文件 `DbDependencyResolver.resolve_skill` | 增精确版本 output_schema 的只读返回，不把其字段推断为新端口或 object 强类型树。 |
| 同文件 `build_workflow_v2_skill_catalog` | 保留旧目录形状与资格，兼容增加 version_label、输入 label/raw_type；不增加历史版本选择接口。 |
| `general_workflow_v2_executors.py:exec_skill` | 对声明项回核实际 child 的文本类型与真实 dict/list，复用 JSON stringify；拒绝 null/scalar/资源形状；保留列表顺序、失败项 null、原始数值与 Unicode。未声明项保持旧路径。encounter 专用 create_child 路径也只编码明确声明的文本项，资源项保持原值与原授权流程。 |
| `general_workflow_v2_studio_projection.py:read_workflow_v2_call_contract` | 先查 live discovery callable/selectable，再 exact published resolver；返回实际 pin、label、输入原始类型和投影、required、registry 公开 nullable 输出、可用 result_contract、contract_hash。拒绝响应不带版本正文或输入字段。 |
| `workflow_v2_studio.py:api_workflow_v2_call_contract` | 新只读 GET，复用 member 认证及 V2 flag。 |
| `frontend/src/lib/api.ts` | 合同 DTO、读取方法及兼容目录字段。 |
| `WorkflowV2CallContract.tsx` / Inspector | 现有画布固定 pin 读取 exact 输入；失败不回退到 latest，未知输入类型显示需核对，字段显示业务 label；防止迟到旧响应覆盖新 pin。 |

允许桥接：object、list<text/number/boolean/enum/object>、明确 ValueRef path 得到的 unknown。拒绝已知 scalar/file/artifact/encounter 及资源列表；unknown 的实际值仍须通过 runtime dict/list 与资源形状核验。保留 ValueResolver 缺路径的真实失败。

编码只生成传给 child 的文本，不修改原 RuntimeValue、element_refs/field_refs/refs；没有把上游 refs 自动升级为下游实际采用依据。现有 child remint、封存结果与 CompletionReceipt/evidence 边界未改。

## 数据、接口、DDL

- 新接口：`GET /api/v1/workflow-v2/skills/{skill_id}/versions/{version_id}/call-contract`，宿主 `ok(...)` envelope。拒绝返回 `callable=false` 与稳定 reason_code（workflow_skill_unavailable / workflow_skill_pin_invalid / external_write），无私有版本内容。
- 执行配置例：`"input_encoding": {"review_results": "json_text"}`；仅允许已映射键，不接受 native/其他编码/空值声明。无声明的已有图保持原静态和运行行为。
- input_encoding 经 normalize 保留，并进入原执行定义 hash；修改编码使旧语义 hash 变化。
- 无 DDL、无生产表/列/索引或启动检查改动。空库/已有 schema 的新增 DDL 双验证 N/A；隔离 PG fixture 用原 `pg_temp_schema` 初始化空临时 schema，测试自身的目录与版本查询。
- 不涉及用户提醒的启动期新增 DDL/多表长事务锁问题。

## 计划外改动

没有新增业务功能范围。复查发现 encounter 专用调用分支没有消费显式文本编码；新增失败测试复现附加文本仍传 list，并在原 exec_skill owner 用一处字段映射修正。只编码已通过 text 合同校验的键，encounter 资源仍原生传递；新增资源编码拒绝断言，未改其发布/权限/证据门。文件级最小补充：现有 `WorkflowV2Inspector` 的输入映射读取 selectedId 对应的最新 catalog 字段，忽略 skill_version_id。这会让新增精确合同接口仍无法保证画布旧 pin 与字段一致。增加一个只读合同面板并接入 pinned 步骤，关闭这一已证实缺口，同时落实 PR1 指定的 DOM 错误/未知字段显示验收；不改新创建入口，不提供卡片或编码 writer。其余增加的是既有 node/route 合同快照、frontend fixture 与测试命令/manifest 登记。

## 验证结果

| 检查 | 最终结果 |
| --- | --- |
| 新增 PR1 unit + 隔离 PG | 19 项通过，已纳入零跳过默认验收组 |
| 定向回归（service/runtime/registry/node snapshots/test scope/Studio projections/authoring session/service） | 331 项通过（另含 encounter contracts 回归） |
| `scripts/acceptance/run_platform_acceptance.sh` | 1,483 项；失败 0、错误 0、跳过 0；exit 0；437.210 秒 |
| `scripts/test-all.sh` | exit 0；unittest 13,819 项，失败/错误 0，既有条件跳过 113，981.635 秒；HMAC proxy pytest 3 项通过（0.14 秒） |
| `npm run test:workflow` | exit 0，包含新增合同 DOM（5 场景）及原 workflow、skill-platform、table-review 回归 |
| `tsc --noEmit --incremental false` | exit 0 |
| `git diff --check` | 通过 |

最终原始日志：`/tmp/authwf-pr1-{acceptance-final2,test-all-final2,frontend-final,tsc-final,regression-final}.log`。
平台验收 DSN `postgresql://postgres:postgres@127.0.0.1:5432/authwf_pr1_accept2_20261009_test`；全量 DSN `postgresql://postgres:postgres@127.0.0.1:5432/authwf_pr1_final_20261009_test`。两者使用各自临时数据库；PR1 的实际 PG 测试进一步使用 `tests/support/pg_temp_schema.py` 的独立 schema。
命令环境：`TEST_PG_DSN=<上述库>`、`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`、`PYTHONPYCACHEPREFIX=/tmp/authwf-pr1-pycache`。全量额外设 `RUN_PG_INTEGRATION_TESTS=1`（只在新测试库，先用原 init_db 初始化）。脚本自行开启测试隔离和 LLM_MOCK_MODE。
此前的非最终 diff 长脚本已主动中止，不计入最终通过证据；初次 `authwf_pr1_20261009_test` 与补齐 encounter 分支前的 `authwf_pr1_all_20261009_test` 库均已删除。

新增 PR1 测试均使用合成资料，mock/宿主边界 stub 或隔离 PG；不声称模型结果或真实临床试跑已验收。
新增测试默认纳入 `scripts/acceptance/offline_manifest.json` 和 frontend `test:workflow`。

全量脚本的 113 个跳过项来自原有条件，未修改或放宽 skip 规则：私有/历史资料与可选快照 37；未开启的 PG opt-in 60；已退役合同 12；OS 进程元数据、真实 sandbox、Node 辅助投影构建条件 4。完整原因保留在 test-all-final2 原始日志中。这里只将全量默认脚本 exit 0 记为通过，不声称这些 113 项实际执行；平台验收默认组为零跳过。
新增测试覆盖精确 pin/label/原始类型/nullable 公开输出/无 result_contract/拒绝不泄漏、已发布与 ACL/ready/profile/外写限制、已知列表无声明拒绝/声明通过、非法 target/key/编码/资源类型、unknown path、runtime JSON 原值和来源不丢/非法值不派发、hash/normalize；PG 两版真实目录与 resolver/撤回/权限变化；DOM 错误/未知类型/固定版本/迟到响应/错误 pin。

复现阶段旧实现的新增 9 项单测结果：4 failures、4 errors；问题修复并补齐测试后以最终重跑为准。开发阶段纠正了合成 users fixture 缺失及新增 endpoint 的 frozen snapshot；encounter 专用文本传递新增测试在修正前失败（1 error），修正后通过；这些初始失败不算最终通过证据。

## 边界与回退

未实施 PR2–6，未调用真实模型，未写 pharmacy_review，未重启应用或服务，未 SSH、commit、push、改模型/预算/证据门。没有生产迁移/部署；新入口尚未开放。原有 `.codex-out/` 与计划稿未改动。

本轮不做 Claude 浏览器走查/1440 或 390 视觉验收；DOM 与 npm/tsc 不等于浏览器验收，也不证明真实 child 的业务正确性。

部署仍须先有兼容 reader 再开放后续 writer；回滚到不识别 input_encoding 的旧后端，已写新定义不能运行。不能将前端回退当作执行兼容性保证；必要时关新写入并保留兼容 reader，不静默删编码或用户稿。

临时资源已清理：本轮创建的五个独立测试库全部 DROP 完成，查询 pg_database 返回 0 行；backend/.venv、agent-runtime/node_modules、frontend/node_modules 三个临时软链均核对目标后 unlink，未删除主仓依赖。

最终 HEAD 仍为 `8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`，index 为空，`git diff --check` 通过。没有改动本轮范围外的 tracked 文件，也没有清理用户 `.codex-out/` 或原计划稿。

Now：PR1 完成；Later：PR2–6 与 Claude 浏览器走查；Not needed：新 runner、DDL、通用转换协议或额外模型评估。
