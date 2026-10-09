# PACK-PR1 实现报告

状态：PARTIAL。实现及最终离线验证已完成；精确草稿验收与最新 main 基线仍有下述缺口。范围限于方案 §10 PR1，依据 v1 的 §2.1、§3.1–3.2、§6.1 和 §14 确认。没有执行器、检索接线、v2 依据角色消费、创建助手 UI 或手机适配。

## 目标与基线

使显式 packet 声明及逐项内容能经过现有 DTO、整理、brief、Apply、保存和内部 run 冻结；没有声明时保持旧路径。声明不代表可执行；PR1 的执行入口明确返回 `packet_executor_not_available`，不调用模型。

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-packpr1`。
- 分支：`feat/per-check-packet-pr1-contract`。
- 初始 HEAD / origin/main：`93711c8586cbe001ac2f252b8825132f6aa02cae`。
- 期间 origin/main 更新，本任务分支更新到 `a9c9a1871b818bf61b2ecdae990f2f0f14c5235d`。没有创建提交；主仓文件未修改。
- 已读 AGENTS Decision and Execution Standard、两份优先文档、创建协议与能力来源索引、完整方案和 §14。§14 与本次用户指令已提供实施授权，无再次要求确认。

实时库存只 GET 查询：products 11、method types 13、capabilities 23、skills 3868、packages 79、KB documents 25、规则集合 7；runtime catalog 为 v2，84 entries / 2 templates / 17 nodes。API 来自正在运行的服务，不宣称它已部署本工作区的新合同。复用现有 tool_runtime_v1、v1 清单/marker、保存 normalizer 和 fingerprint；新建纯 packet owner；执行/检索/文书角色接线为后续缺口。硬判/非硬判 N/A：PR1 不执行判断、不授予依据资格。

验证期间 origin/main 又推进到 `70afce4ac0dbbe585adeafb4c461611e7d3cf4b0`（含 #848–#852）。已只读核对交叉点、在 /tmp 准备合并结果；两次实际 `--ff-only` 均因沙箱禁止创建 task worktree 的 `ORIG_HEAD.lock` 失败，未绕过限制。所有文件均恢复到受测 a9c9 基线和本 PR 改动，13 个受测文件 hash 一致。当前结果只证明 a9c9 基线，不能冒充已追齐 70afce4。

## 接线与边界

| 内容 | 实际 owner / 行为 |
|---|---|
| 纯合同 | 新 `per_check_packet_contract.py`：严格 spec、可选字段结构、角色/关联/selector 校验、freeze、hash、身份验证和只读预览；无 DDL、执行器或检索调用 |
| 项级字段 | `local_instructions / focus_fields / references / local_rule_ids / aspects / input_scope / basis_policy`；缺省不补键，显式空 references 与继承不同 |
| 技能级内容 | `packet_execution / shared_instructions / local_rules`；DTO、material normalizer、Apply、skill_service 保存保留 |
| 清单与 brief | 复用 check_items v1 和 `table_check_declaration`；整理步骤保留新字段，ID/角色继续宿主分配，原文校验仍由原 owner 执行 |
| 内部冻结 | 两条 launch API 共用 `freeze_packet_run_options`；同步新建入口也冻结，已有 run 使用原内部快照，不从 live 草稿补声明 |
| 冻结内容 | 精确版本、现有 version_fingerprint、业务文字、packet spec、共用说明、规则、checks、输入 schema / 字段目录、ACL 核准 doc IDs；原文交付、parse/projection 的检索冻结由 PR3 完成 |
| 公开数据 | 只投影模式、不可执行状态、项 ID/label、限额与 hash；内部 `_packet_execution` 不进入公开 inputs |
| 关闭与拒绝 | 队列、流式、同步在模型前阻止 packet；外部/嵌套 options 不能写内部冻结；托管 external_operations 一律拒绝，写工具及委派也拒绝，避免把不可信 operation ID 当只读授权 |
| v1 / 待消费政策 | v1 角色及证据门原样；local_rule_ids/basis_policy 只校验、保存、参与 hash 和冻结，不授予来源角色、不做裁决、不构成已批准规则 |

`patient_record_publish_service.version_fingerprint` 已覆盖 output_schema、skill_config 和 bundle bytes，本 PR 复用其原算法，没有另造审计或改变现有预算。发布入口补纯声明复核；运行始终关闭。

selector 的字段成员资格必须由真实宿主目录提供，不能由模型或声明者自授。用药字段目录复用现有 owner；表格在尚无实际字段目录时不能声明任意对象字段并进入冻结。PR1 不实现表格字段值读取或文书 adapter。只读预览标为 `structural_only` / `input_delivery=not_prepared`，不冒充完整原文包或医学正确性证明。

## 离线验证

| 最终检查（同一冻结版本） | 实际结果 |
|---|---|
| 新合同 + 指定四组回归 + 两项 Node 包装复验 | 141 项，失败 0、错误 0、跳过 0；14.014 秒。新合同 25 项，指定四组 114 项，包装复验 2 项 |
| `scripts/acceptance/run_platform_acceptance.sh` | 2398 项，失败 0、错误 0、跳过 0；497.930 秒 |
| `scripts/test-all.sh` 后端发现测试 | unittest：Ran 14563，OK (skipped=114)；936.193 秒，无失败/错误 |
| test-all HMAC proxy | pytest：3 passed；0.08 秒；完整脚本退出码 0 |
| 文件与 Git | 13 个生产/验证文件 SHA-256 与测试前冻结一致；`git diff --check` 通过；index 空 |
| manifest | 原分组、顺序和模块全部保留；只在末尾追加 PACK-PR1 的 5 个模块 |

本任务测试串行；每次启动先数 pg_stat_activity，达到 45 就每 60 秒重查。最后三套独立测试库分别为 `packpr1_09637103874c_test`、`packpr1_fbf3a525435b_test`、`packpr1_3de408af41fe_test`，均删除并核对 `cleanup_database_remaining=0`；之前失败/中断轮次的自有测试库也已清理。保留原有基础测试库，没有删除其他数据库。仅隔离测试有 DDL 和合成 API 写入，没有生产技能或生产数据写入。

test-all 的 114 个跳过事件包括 84 个用例级、30 个类/模块级事件；按 unittest 原统计呈现，不计作通过：

| 跳过范围 | 事件数 | 原因 |
|---|---:|---|
| PG / 独立库集成 | 61 | 未开启相应显式 opt-in：通用 PG、KB、repair、模型切换、asset import、temp-table、Library、liveness、regression 等；含独立库专用保护 |
| 私有数据 / 捕获包 | 37 | 本地真实 sanity、历史病历录制、两份病历夹具、模型捕获包、L7 snapshot 或私有证据缺失 |
| 已退休接口 | 12 | 旧 Python Default Agent chat 及旧直接 Skill 创建/编辑/eval 合同已退休 |
| 进程绑定证明 | 2 | 沙箱不提供 OS ps lstart |
| 真实 sandbox smoke | 1 | 未开启 opt-in，未提供所需 Docker image/daemon 验收环境 |
| 可选 Node projector | 1 | 未配置独立编译投影 |

没有开启这些额外验收或补造私有输入；平台验收和本 PR 新合同均零跳过。

环境准备：本工作区最初缺 frontend 的 tsx 和 agent-runtime 的 ajv；仅安装工作区依赖。Node 测试采用仓库固定 22.19.0；Python 包装断言要求 spec 输出，因此只在测试子进程设 spec reporter。未更改 Node 生产代码、测试断言、全局模型或配置。Python 复用主仓现有 `.venv` 解释器，源码从本工作区加载；测试 guard 禁用真实模型/非本机外呼。

已复现并修正两条合同问题：

1. 省略配置重存 packet 草稿时，原 v1 marker 未随声明继承，返回 `422 mismatched_check_items_contract`。仅对 packet 版本一起继承 marker；普通旧保存默认保持原样。测试夹具原有非日期 `created_at=fixture` 会排在 ISO 日期后，已只在该测试中规范日期，未改生产排序。
2. 新基类 strict 配置传入旧 DTO，改变 tuple 角色序列规范化。与 HEAD 原 DTO 对照复现后，两个旧 DTO 保留原设置，packet 纯合同仍严格；新增兼容性回归通过。

早期失败、中断及修正前通过轮次均未充作最终结果。一次临时脚本分支错误误启动 test-all，另一次发现 DTO 兼容性问题后主动停止自有 test-all；都清理了独立库，最终版本已完整复跑。旧 run 不会采用后来出现的 live packet，PG 回归已验证。

日志与冻结证据在本机 `/tmp/packpr1-focused.log`、`/tmp/packpr1-platform.log`、`/tmp/packpr1-all.log`、`/tmp/packpr1-validation-hashes.json`、`/tmp/packpr1-final-validation-summary.json`；不把原始日志或私有数据复制进提交范围。

## 只读真实资产预览

尚未收到用户指定的两个精确草稿 ID。下表是明确未发布版本的候选预览，不把候选选取当成资产确认。只 GET 版本 API；本工作区调用纯合同在内存作声明校验/预览，不新增服务 API，不修改技能、不调模型、不检索病例。两份 API 内容前后 hash 相同。

| 候选 | 固定版本 | 所见与校验结果 |
|---|---|---|
| PPI处方点评（通用逐项版）（3bf06e57-fdab-41a1-9e67-190650b90d08） | `788e6ba5-a850-417d-b99e-0d3fc08552c0` | deep_agent + tool_runtime_v1；8 项；`packet_input_scope_required`；未准备原文交付 |
| 病历质控（af133efc-37fd-49d5-92a6-927d77c7686d） | `b06d6f49-d552-4be8-b42d-ef1bcd166c24` | default + code_block_v1；0 项；`packet_requires_evidence_tool_runtime`；未准备原文交付 |

PPI 候选的 8 项均缺 input_scope，现有 source_quote 保留；病历候选无 check_items/v1，不能仅加 mode 就迁移。没有填造原文、字段、规则或阈值，也没有自动迁移/发布。

预览内容及汇总保存在本机 `/tmp/packpr1-preview-<version_id>.json` 和 `/tmp/packpr1-readonly-preview-summary.json`；本报告不复制技能原文或患者内容。

## Now / Later / Not needed

Now：只实现并验证 PR1 的内容合同和冻结。Later：PR2–PR5 接线及精确资产迁移。Not needed：新表/服务、模型或预算改动、医学政策新裁决、手机 UI。

## 未完成与后续

- 当前权限下未能追齐验证期间新增的 main 提交；交叉点已查，但未在生产工作区应用上游增量，不能把预备合并计作完成。
- 需要锁定用户实际指定的两份草稿，才能将候选预览计为方案要求的精确资产验收。
- PR2 才实现执行、对象包矩阵/ledger、取消/恢复与一次纠正；PR3 才准备资料；PR4 才消费规则角色/政策与文书对象；PR5 才接创建助手 UI。均未实施。
- 没有模型/预算/证据政策改变、服务重启、SSH、commit、push 或发布。原有 `.codex-out/` 保留，未 stage 文件。
- 初次读取 AGENTS 时工具输出包含该文档的示例连接串；未读取凭据文件或输出实际环境凭据。后续源码/日志读取过滤敏感行。
