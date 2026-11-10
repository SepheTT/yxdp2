# C：packet v2 两阶段真实验收

## C2 补充：本机业务范围（2026-11-10）

用户新增授权 `user:2026-11-10:local-business`，与隔离授权 `user:2026-11-10:plan-C` 并列。允许 `environment=local_business`，精确绑定 `main`、主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`、回环 PostgreSQL 的 `pharmacy_review`（host/port 也绑定）及实际 `storage_root`。中间机、验证机和其他工作区不在此范围。下文原始 I3 流程中“只限隔离、main 另行办理”的描述仅对应隔离授权；C2 的业务授权按本节办理。

两种范围各自取证、各自由 Claude 代审写回执；业务清单额外必须带精确 `approval_scope` 和业务 `authorization_ref`，隔离证据或回执不能用于业务登记。审批主键为 `(record_id, 完整 approval_scope)`；同一主键已有审批拒绝覆盖，不同范围的五条记录可以并存。不改写旧隔离批准，不新增全局无范围批准。仅历史未审批、无范围的 pending 占位记录可由一次完整审批填充范围。

业务取证优先复用已通过真实管理员 `POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream` 发起的运行。`tasks/b2-bizacc/collect_admin_evidence.py --scope ... --run-id medication=... --run-id laboratory=...` 只收指定现有 run 及其子运行，使用原管理员会话 GET API 回读和只读数据库查证；不发起新运行、不写库、不生成审核回执。检查 `studio_eval`、`_source=skill_studio_preview`、原管理员身份和冻结 v2 内容；复用原取证器的请求 manifest、整理签封、采纳和报告核验。API 成功但证据核对失败时清单状态为 `evidence_incomplete`，不能登记。缺少一类运行时可收部分证据，但清单仍不完整。

目录继续逐字段比较完整 scope；任一不同或身份不可读都不授予该记录的成员终验资格。指纹过期仍按既有规则提示，不扩张 scope。登记仍是离线零网络、零数据库、零模型工具；`--scope tasks/b2-bizacc/local-business-scope.json` 仅在主工作区 main 登记，详情和准确命令见 `tasks/b2-bizacc/REPORT-C2.md`。C2 只实现取证和登记路径，不代表业务审批或成员终验已完成。

目标：普通 member 从两类完整 B1 稿创建、保存、选择、试跑并回读报告，来源、整理、资料和分母可追。沿用 `deep_agent + tool_runtime_v1 + per_check_packet/v2`；不创建业务技能或新执行轨，不签临床正确性。

依据：2026-11-10 用户决定采用方案 C，授权 Claude 在**本机隔离环境**代审能力验收，登记审核人统一为“Claude 代审”；汇合二累计额度上限 300 万，管理员取证和成员终验共用这一余额。授权不是已经审核通过。本轮 I3 不调用模型、不产生真实运行证据；绑定集合及依赖变化，原四条 real_data 批准恢复 pending，并新增原文页 v2 的第五条 pending，须重新取证和代审。

已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力索引；本次为用户明确批准的既有平台门与取证流程修复，不新增或接线业务 skill，不重复请求批准。实例技能、包、资料和账号库存由隔离环境实测阶段查询；I1 未读业务库，记 `inventory_unavailable`。

## 精确绑定

| entry | version / variant | binding | 实际 owner |
|---|---|---|---|
| input.record_source_rows | check_items/v1 / per_check_packet_v2 | input.record_source_rows:per_check_packet/v2 | patient_record_snapshots.enumerate_source_rows → TableRowAccumulator.bind_items |
| guarantee.per_check_packet | 2 / per_check_packet_v2 | guarantee.per_check_packet:per_check_packet/v2 | per_check_packet_service._run_v2、packet_v2_contract/codec/layered_evidence |
| material.record.fact_preparation | 1 / per_check_packet_v2 | material.record.fact_preparation:per_check_packet/v2 | packet_v2_input.prepare → packet_narrative_runtime.prepare |
| material.record.background_source_rows | 1 / per_check_packet_v2 | material.record.background_source_rows:per_check_packet/v2 | packet_fact_preparation.prepare_sets、packet_v2_input.prepare/read_source_rows |
| material.record.original_pages | 1 / per_check_packet_v2（绑定变体；复用原 entry） | material.record.original_pages:per_check_packet/v2 | packet_v2_input.prepare → per_check_packet_record_context.RecordContext.prepare(full_scope=True) / document → 病历读取宿主 |

没有声明的栏目或背景不要求其绑定，也不宣称已验收。`input.encounter` 及实际使用的资料、权限、路由仍有独立门；不能借五条 v2 绑定绕过。原文页复用既有 entry，按 binding.variant 区分验收；旧 `material.record.original_pages:material_plan` 保持 pending 和原条件，不借 v2 的原文/续读证据。新绑定不向 tools/templates/material_blocks 兼容列表新增工具或开放旧轨。旧轨未被全面取代，保留其原条件。

## 阶段一：管理员取证 → 独立审核 → 成员终验资格

1. 用受追踪工具 `tasks/b2-runtime/offline/prepare_c_acceptance.py` 冻结当前 Git revision、dirty 状态、目录 revision、七条相关绑定（五条 v2、旧原文页、一次就诊）和代码/依赖 SHA。无证据时仅生成 pending 草稿。`--register-pending` 只能刷新这五条未审批记录，不更新历史记录或已有批准。
2. 隔离环境管理员/dev 使用真实认证、完整 FastAPI、非 mock 的获准 35B 路由，在同一 300 万额度内为用药、检验两类稿各收集真实运行证据。管理员证据的实际 `actor_role` 必须如实标为 admin/dev。不用 member 证据作此阶段前置条件。
3. “Claude 代审”独立回读原始运行、请求、审计及持久化结果，核对当前代码/依赖、精确绑定、样本/资料权限、冻结配置/容量、来源交付、分母、签封、引用隔离、首答/补问/采纳及历史回读。API 200、离线 PASS 或管理员成功本身都不足以批准。必要失败/停止证据与成功证据同时审阅；合法 partial 只证明停止/部分完成语义。
4. 审核者亲自形成回执，记录审核人、带时区时间、批准依据、证据文件/hash、snapshot_hash、授权依据 `user:2026-11-10:plan-C`、决定 `approve_member_validation` 和精确 scope。取证脚本不生成审核人或时间，不代签。
5. 维护者用工具的 `--register-approved` 核验完整管理员清单和审核回执后登记。`status=passed` 在此仅表示**批准普通成员进入终验的目录资格**；`metrics.acceptance_stage=member_validation_authorized`、`member_final_acceptance=pending`。不能据此宣称汇合二完成。

scope 必须是 `environment=local_isolated`、分支 `b2/integration-20261110`、本整合 worktree、回环 DB `yxdp2_b2_accept`（host/port 也精确绑定）及隔离 `storage_root`。记录带 `approval_scope`；目录逐次核当前 Git 分支、worktree、DB 和 storage，任一不匹配或无法读取即不授予此资格。因此合到 main、复制到别的工作区/库或打包成无 Git 的部署都不能继承本次批准。历史无 scope 记录维持原有语义；本次不扩大历史审批范围。

## 阶段二：普通成员终验

使用独立且真实 role=member 的会话，从两类完整 B1 稿各自新建开始，确认 → 确定性生成未发布版本 → 保存/重开 → 实际 preview-stream → run_id → 结果 → 刷新/历史回读。管理员不得冒充 member。阶段一证据不能替代这两条成员闭环。

逐路径核来源 snapshot/parse/structure/hash、精确资料版本/ACL/交付、父子运行/调用 ID、配置身份、整理签封/请求 manifest、原行×检查项分母、背景不扩分母、正常/问题/主动人工/宿主不适用/未完成的区分。已采纳首答不重问，仅一次规定补问。患者正文、凭据及原始模型消息只留受控私有存储；Git 清单仅放脱敏身份、hash、计数和安全相对指针。

`--phase member --evidence ...` 另验成员清单；它只报告清单完整性，不改变审批、不把阶段一变成终验通过。两类真实成员路径及独立回读均完成才可在最终验收报告标 READY。任一未完成、partial、证据不齐或身份漂移，保留事实并标 NOT READY。后续 main/正式环境批准、发布和部署另行办理。

## 工具与文件合同

使用后端 Python 环境，从本工作区根目录运行；工具隔绝 .env、DB 和网络，无模型入口。默认输出 `tasks/b2-int/c-acceptance/`，患者资料不得放这里。

```sh
python tasks/b2-runtime/offline/prepare_c_acceptance.py --register-pending
python tasks/b2-runtime/offline/prepare_c_acceptance.py --evidence tasks/b2-int/admin-evidence.json
python tasks/b2-runtime/offline/prepare_c_acceptance.py --evidence tasks/b2-int/admin-evidence.json --review-receipt tasks/b2-int/claude-review.json --scope tasks/b2-int/local-scope.json --register-approved
python tasks/b2-runtime/offline/prepare_c_acceptance.py --phase member --evidence tasks/b2-int/member-evidence.json
```

前两条不能生成 passed；第三条只能在本整合分支、清单和本轮授权回执均有效时更新五条 pending 记录，拒绝覆盖已有审批。机械核验不证明清单真实性，审核者必须独立核原始证据。

清单顶层带 `phase=admin|member`，与 binding-snapshot 完全相同的 `code_revision/dependencies/bindings/snapshot_hash`，以及安全 `dataset_ref` 和 `runs`。每条 run 带 `domain=medication|laboratory`、实际 actor_role、正整数 model_calls、三个明确 false 的 `mock/test_only/transport_stub`、status=success、相同且正整数的 expected_pairs/completed_pairs，以及工具 `RUN_FIELDS` 列出的身份/hash。`evidence_refs` 按 `CATEGORIES` 覆盖 ACL、编译/保存/回读、来源、资料、路由容量、请求、整理、采纳/报告回读，每项为 `{path,sha256}`；必须是存在、hash 匹配、无路径穿越或外逃符号链接的仓库相对脱敏文件。

审核回执字段：`decision/approved_by/approved_at/review_basis/scope/snapshot_hash/evidence_ref/evidence_hash/authorization_ref`，具体约束见工具常量及验证函数。代码/依赖或绑定集合漂移后重取 snapshot 和证据，不移植旧证明。I3 按用户明确授权将原四条批准重置为 pending：清空 approved_by/approved_at，移除 approval_scope 及旧 dataset/ref/hash，metrics.acceptance_stage 回到 admin_evidence_pending；新增第五条 pending。工具仍拒绝覆盖已有审批，后续必须以新 snapshot 重新取证，由 Claude 代审回执后一次登记五条。最终成员报告引用阶段一回执和自身证据，保持两阶段的事实区分。

Now：修复顺序、可追踪安全工具、scope 门及合成回归。Later：隔离真实取证、Claude 代审、普通成员终验。Not needed：新增审批服务、全平台重验、临床规则、手改 passed。
