# C：packet v2 精确绑定真实验收

目标：普通 member 创建、保存、选择并试跑原始行病历技能，来源、整理、资料、分母和回读可追。输入为完整 B1 检查稿和获授权病历/资料；输出为带精确版本/变体/绑定的验收记录。判断型临床硬判/非硬判：N/A，本验收检查平台合同，不签临床正确性。主轨沿用 `deep_agent + tool_runtime_v1 + per_check_packet/v2`。不创建业务技能、执行器、资料库或发布事实。

本轮用户已授权 C/O2 范围。已按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 读能力索引、现场目录/编译器/运行 owner 和既有 `tasks/platform-capability/acceptance/catalog-verify.protocol.md`。实例技能、包、真实知识文档与账号库存本轮不查询业务库，状态为 `inventory_unavailable`；不据此断言实例不存在。

## 接线与身份

| entry | version / variant | binding | 实际调用点 |
|---|---|---|---|
| input.record_source_rows | check_items/v1 / per_check_packet_v2 | input.record_source_rows:per_check_packet/v2 | patient_record_snapshots.enumerate_source_rows → TableRowAccumulator.bind_items |
| guarantee.per_check_packet | 2 / per_check_packet_v2 | guarantee.per_check_packet:per_check_packet/v2 | per_check_packet_service.run → _run_v2；packet_v2_contract/codec/layered_evidence |
| material.record.fact_preparation | 1 / per_check_packet_v2 | material.record.fact_preparation:per_check_packet/v2 | packet_v2_input.prepare → packet_narrative_runtime.prepare |
| material.record.background_source_rows | 1 / per_check_packet_v2 | material.record.background_source_rows:per_check_packet/v2 | packet_fact_preparation.prepare_sets → packet_v2_input.prepare/read_source_rows |

栏目或背景没有声明时不要求其绑定，也不得宣称验收曾用到。共享 `material.record.original_pages / 1 / 无变体 / :material_plan` 仍独立要求目录资格，不能借新轨绕过；encounter、实际使用的资料工具、KB 精确文档、权限和路由门仍按各 owner 执行。四个新 entry 不冒用旧模板。它们是合同/材料保证，不是可调用工具或 material template，因此不注入旧 tools/templates/material_blocks 兼容列表。

无真实证据时四条 real_data 记录保持 pending；离线合同测试放在报告，不转写 real_data passed。旧模板和旧版本运行路径保持原条件，非 v2 不进入新目录门。旧轨没有被全面取代，本次不移除。

## 取证步骤和责任

1. **C 取证人**运行 `prepare_c_acceptance.py`，固定目录 revision、精确 entry/version/variant/binding、implementation_hash、依赖 SHA、Git revision 和 dirty 状态。脚本不连接 DB、不调用模型，只生成 pending 草稿；仅 `--register-pending` 可新增/刷新这四条尚无审批的 pending 行，不能更新其他旧记录、已有审批或生成 passed。
2. **R/L 运行 owner**在获准真实批次执行时复用同一证据：真实部署代码/进程与依赖指纹、两类完整 B1 稿与 compiler 版本/输出 hash、保存后重开 hash、真实来源 snapshot/parse/structure/hash、资料精确版本与授权/实际交付 hash、配置与路由 identity/容量证据、父/子运行及每次调用 ID、整理签封与请求 manifest/hash、逐对象每项的分母、首答/补问/采纳与最终报告回读。不得以 TEST_ONLY 路由、mock、合成 transport 或旧运行代替。病历正文仅留仓库外，仓库只存脱敏身份/hash/计数和安全相对指针。
3. **C 独立核查人**逐绑定核对成功与必要失败。用药、检验各至少一条真实路径，不能只验 API 200。核对 member 实际角色与权限，背景不作答/不扩分母，栏目只读核准目录类型，原行/原文 hash 不变，引用不跨病历/对象，正常/问题/主动人工/未完成/宿主不适用可区分。合法 partial 只证明失败语义，不能充完整成功。资料没用到的分支写未验证，不扩大验收范围。
4. **用户 Ryan 或本轮明确授权的独立审核者**审阅上述证据及限制，形成带审核人、时间、批准依据指针的审核回执。历史“Claude 代审”标签不自动授权本轮。取证人或脚本不能自填 approved_by。没有本轮授权或证据缺失，保持 pending。
5. **获授权维护者**按既有流程登记真实 `AcceptanceRef`。C 复核精确匹配、文件 hash、完整依赖及证据归属后，重跑普通 member 的可见/可选/保存/试跑/回读路径。业务库模型调用不属于本 O2；不因这一轮测试替身通过就宣布 C 完成。发布/部署另行授权。

## 记录格式和机械核验

目录仍使用现有 `AcceptanceRef`：record_id、kind=real_data、精确 entry_ref、binding_ref、status、code_revision、implementation_hash、dependencies、dataset_ref、protocol_ref、result_ref/result_hash、metrics、limitations、approved_by/approved_at。四条样式见 `C-registration-draft.json`。result_ref/result_hash 对应审核报告的实际文件，dataset_ref 为脱敏冻结数据集摘要；不放患者正文或密钥。

`prepare_c_acceptance.py --evidence <仓库相对JSON路径>` 核验取证清单的基本完整性和安全相对文件 hash：`bindings` 必须覆盖当前实际选用绑定，`runs` 含两类真实 member 路径，含运行/版本/来源/资料/配置/路由/分母/签封/回读引用；每个引用须存在且 hash 相符。代码/依赖须与快照一致，真实运行不得标 mock/test_only/transport_stub。机械核验通过仍只生成 pending 草稿，不能证明清单真实性，必须独立回读原始运行与审核。

当验收前后源码漂移时重取快照并说明差异；不把旧通过移植为新绑定。当前普通 member 真实可用、真实路由容量、真实资料闭环均为待验。

## 验证和边界

Now：四条身份、精确门、pending 记录、取证清单、离线 member 门测试和隔离 schema 的真实保存/运行链（模型边界替身）。Later：获准真实批次和审核后登记及普通 member 最终验收。Not needed：全平台重验、新服务/新审批系统、临床规则 DSL、扩大准确率评测、手改 passed。
