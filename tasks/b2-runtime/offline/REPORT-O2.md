# 第 2 轮 sol D：C＋O2

**O2_C_BLOCKED。目录身份、精确选择门、pending 记录和取证工具已实现；目录定向测试 33/33 通过。O2 覆盖 55/55 输入、83/83 材料版本，执行异常 0；未闭合关键根因从 2 减至 1。普通 member 的真实保存入口还被目录外旧 admin 门拦截，且真实资料/模型运行验收证据未到位，不能签收 C。**

本轮模型调用 0、业务库写入 0、git add/commit 0；未跑后端全量 discover。仅在 `yxdp2_b2_runtime_test` 新建独立合成 schema。运行侧、桥接及数据库定义文件未由我修改。测试中的 passed 仅为进程内合成验收夹具，正式新增记录全部 pending。

基线 HEAD：`a23c979d06167f747a32f19d16140b90d3222d35`。共享工作区存在用户和 sol A/Claude 的并发改动；已有 `normalize_runtime_declarations` 的源码定位参数修复保持原样，不归本轮实现。证据进程的源码漂移为 0，产品导入路径全部属于本工作区；完整 hash 和交接边界见 `O2-DELIVERY.json`。

## C：实现与实际 member 路径

新增的是 v2 合同/材料身份，不创建业务技能、material template 或新执行器，不复用旧模板变体：

| entry | version / variant | binding | 声明位置 |
|---|---|---|---|
| input.record_source_rows | check_items/v1 / per_check_packet_v2 | input.record_source_rows:per_check_packet/v2 | output_schema.result_contract.object_collection |
| guarantee.per_check_packet | 2 / per_check_packet_v2 | guarantee.per_check_packet:per_check_packet/v2 | packet_execution |
| material.record.fact_preparation | 1 / per_check_packet_v2 | material.record.fact_preparation:per_check_packet/v2 | material_plan.fact_preparation.columns |
| material.record.background_source_rows | 1 / per_check_packet_v2 | material.record.background_source_rows:per_check_packet/v2 | material_plan.fact_preparation.source_sets |

目录按精确 entry/version/variant/binding 校验；栏目和背景只在实际声明时要求，不冒称未使用分支已验。pending 的四项对 member 隐藏且不可选，admin/dev 可取证；完整真实证据的测试夹具通过后，可见可选。共享 `material.record.original_pages:material_plan` 仍须独立通过，不随新轨自动开放；encounter、资源权限、真实路由和容量门继续由各 owner 检查。依赖指纹补入 packet v2、整理、来源描述和桥接的实际实现，旧审批没有移植为新绑定。

生产修改限于两个目录 owner、验收/身份元数据，以及元数据生成器的四条来源决策；同步生成器是为保证 policy 可重建。既有目录测试仅更新一处新增来源覆盖断言，另加 v2 定向测试文件。旧模板的选择约束和旧版本运行路径未改，完整历史审批仍沿现行 stale 规则保留开放资格。正式 acceptance 文件只新增/刷新本轮四条未审批 pending；历史记录逐条保留。

`assert_packet_v2_catalog_selection()` 已在目录服务提供同一判定函数。**尚缺运行侧 owner 的三行调用接入**：`material_blocks/templates.py:129` 仍把 `material_plan != None && template == None` 的 member 无条件拒绝。真实调用链是：

- 版本保存：`skill_service.py:2027` 先调用旧模板门，再到 `:2135` 的新声明目录门；预览版本保存另在 `:2630/:2645` 经过两门。
- 试跑：`skill_run_service.py:679` 在 `studio_eval` 调用同一旧模板门。
- 目录选择：`validate_catalog_selection()` 已对 v2 使用精确合同绑定，不要求借用 `check_one_record` 旧模板；其他轨保持原模板要求。

最小接入补丁和归属在 [REQUEST-A-CATALOG.md](REQUEST-A-CATALOG.md)。按本轮文件所有权约定，我未修改该运行侧文件；已发出协调请求，没有用测试 monkey patch 隐藏这个阻断。

隔离 PG 的结果见 [C-member-path.json](C-member-path.json)，保留 schema `b2_o2_c_373ef2f8d349428c9dd94c9cbeacd399`：

| 两类实际 compiler 输出 | pending member 保存/试跑 | 合成完整验收后目录 | 合成完整验收后真实保存 |
|---|---|---|---|
| 用药 | 422 / 422；到模型边界 0 次 | 错误为空，可见可选 | 422：material_blocks_trial_admin_required |
| 检验 | 422 / 422；到模型边界 0 次 | 错误为空，可见可选 | 422：material_blocks_trial_admin_required |

两项隔离探测方法执行成功，**不是 member 全链通过 2/2**；`member_path_passed=false`。通过后的真实试跑/结果回读因保存被拒未执行。根技能及前置版本由合成夹具预置；本轮不声称验证空白 B1 页面、真实账号 ACL、真实资料或模型容量。

目录测试 [C-catalog-tests.json](C-catalog-tests.json)：33/33，失败/异常/跳过均 0。覆盖 member pending 拒绝、精确证明后可见可选、逐绑定缺失、错版本/变体/binding、offline 不能转正、未审批/依赖不全不能转正、可选材料不误报使用、flag/角色仍生效、旧模板路径不受影响。生产 policy 的 `--check` 通过。

## C：真实验收取证流程

已交付可执行 [prepare_c_acceptance.py](prepare_c_acceptance.py)、[C-ACCEPTANCE-PROTOCOL.md](C-ACCEPTANCE-PROTOCOL.md)、[C-binding-snapshot.json](C-binding-snapshot.json)、[C-registration-draft.json](C-registration-draft.json)。复用既有 `AcceptanceRef` 和人工审核流程，没有另建审批服务。

1. C 固定精确绑定、目录 revision、implementation_hash、依赖 hash、代码 revision/dirty 状态。脚本零 DB/模型，仅生成 pending 草稿；`--register-pending` 只能新增/刷新本轮四条未审批 pending，拒绝覆盖已有审批及其他历史记录。
2. R/L 在获准真实批次提供两类 member 路径的部署/进程代码、完整 B1/编译输出、保存重开、来源 snapshot/parse/structure、精确资料版本/权限和实际交付、真实路由/容量、父子运行/调用、整理签封、请求 manifest、分母/采纳/补问和最终报告回读证据。正文留仓库外，仓库仅放脱敏身份/hash/计数和安全指针。
3. C 独立回读原始证据；用户 Ryan 或本轮明确授权的独立审核者审核并留下身份、时间、授权依据和限制。历史“Claude 代审”标签不自动沿用。本轮没有此审核，也没有写 approved_by。
4. 获授权维护者按既有流程登记 real_data passed，C 再验证普通 member 可见、可选、保存、试跑、回读。离线检查、替身、TEST_ONLY 路由、合法 partial 和 HTTP 200 均不替代完整真实验收。

脚本 `--evidence <仓库相对JSON>` 实现取证清单完整性/文件 hash 检查，格式和必需字段见协议；检查通过仍输出 pending，不自动签 passed。当前 [C-evidence-check.json](C-evidence-check.json) 为 `real_evidence_not_supplied`。另有 [C-evidence-format-tests.json](C-evidence-format-tests.json) 的 10 项机械检查通过，包含 mock/TEST_ONLY/替身、缺绑定、旧依赖、文件 hash 和 partial 拒绝；完整的合成格式清单仍不产生审批。六个实际使用绑定快照含共享 original_pages 和 encounter；这两项及真实资料/路由也不得被四条新记录掩盖。

## O2：实际编译器与同一差异账

先用当前 `compile_bridge` 重编译两份交付 example，规范化比较其 SourceRows 和 FactPreparation，与已有 prepared candidate 一致。随后用**现场来源 owner** `authoring_bridge_sources()` 的已核描述重编译用药/检验两稿，没有手改编译后 JSON。结果见 `O2-compiled-medication.json`、`O2-compiled-laboratory.json`。

55 例迁移对拍另外通过同一个 compiler 生成“保留既有精确名”的确认稿：原确认值和 alias 字面取在冻结样例中实际存在的名称，作为精确选项，不增加新名字、不自动模糊匹配、不生成途径条件。它与“全选”输出同时保留；两者不能混称同一范围。此处仅验证来源合同；两个 B1 示例的检查方面不是旧 PPI 规则，不能冒称整份任务/判断标签等价。

| 原根因 | O2 观察 | 差异账处置 |
|---|---|---|
| O-D01 目标范围 | 实际 compiler 的目标声明不带途径或其他 field_value_sets；19 例/28 版本原有 34 次 MEDICATION 缺失恢复 32 次。MC02321、MC03997 各剩 1 次精确名字面不匹配。全选会纳入，但也扩大对象范围。 | **PARTIALLY_CLOSED，仍计 1 个关键根因。** 不能以“原因已知”或切全选清零。另有 MC03997 的 3 个同字面 V_MEDICATION 行差异保留在明细，不与2次原始 MEDICATION 口径混计。 |
| O-D02 栏目范围 | 两类 compiler 均只声明：入院记录、出院记录、日常病程记录、病案首页；与来源描述中非自由文本目录类型交集为空。原 43 例/66 版本的已知结构镜像混入降至 0；保留 8 个材料版本、10 次已知 TREATMENT_PLAN 自由文本单元。 | **CLOSED。** 不新增 source_data_types 字段，不猜自由文本 envelope。旧 O1 统计中的 TREATMENT_PLAN 按本轮已核映射认定为自由文本，不继续冒称结构镜像。 |
| I01 缺来源 envelope/header | 原文和 hash 存在，但历史冻结缺部分自由文本 envelope 及 v3 检验分组 raw header；离线沿用已知 v2 目录分组，仅复核已核类型选择。 | **确实不可比，原限制保留。** 不宣称 55 例已重新完成 v3 导入、真实整理召回或来源权限验收。 |

总结果：[semantic-o2.json](semantic-o2.json)，55/55 输入、83/83 材料版本，执行异常 0；旧 128 份实际主请求回执 hash 再核对一致。原始输入完整性检查仍为 588 文件、变化/未列入均 0。

历史分组对象合计 253；O1 逐行对象 192；新精确名 compiler 逐行对象 633。旧分组成员原始 detail 合计 667，新为 633，差额明确分解为 29 个未知 envelope、2 个 MEDICATION 名称差异、3 个 V_MEDICATION 同字面差异；新增 detail 为 0。拆组和来源类别变化必须看 detail 身份，不能按对象数直接算标签退化。全选输出合计 15,479 对象，明确不是旧任务等价分母。

唯一差异账 [difference-ledger.json](difference-ledger.json) 已更新全部 83 条材料版本；[O2-case-matrix.md](O2-case-matrix.md) 汇总全部 55 例；原 O1 差异账逐字保留在 `difference-ledger-o1.json`。O1 的其他规则/分层政策/补问/预算等结论未被两份新业务稿重验，旧证据继续按其原限制引用。

同一六类结构夹具已在当前实现重跑，6/6 通过；故意删背景、漏政策、改来源 hash、漏目标四个破坏反例均由原投影/比较器检出，见 [fixtures-o2.json](fixtures-o2.json)。没有另写枚举、分页、采纳、临床筛选或算术算法。

## 收口与交接

**Now**：运行侧 owner 接入三行目录判定并重跑 `verify_member_path.py`；范围确认人对 MC02321/MC03997 的两个未匹配原始名称给出纳入选择或明确排除依据，再用同一账复核；R/L 复用获准批次提交精确真实运行/资料/路由证据后审核登记。当前 O 尚有 1 个关键根因，C 尚未达到普通 member 的完整可用与真实验收门。

**Later**：获准真实批次、审核后目录转正、普通 member 从空白 B1 到结果的最终集成/浏览器验证。真实运行授权和测试替身是两件事，本轮没有消费模型额度。

**Not needed**：全平台目录重验、临床业务 DSL、新执行器/服务、自动扩名称或切全选追平、扩大基准、发布部署、全量 discover。

复现顺序：`run_catalog_tests.py` → `prepare_c_acceptance.py` → `verify_member_path.py`（仅私有 schema）→ `recheck_o2.py` → `recheck_o2_fixtures.py` → `update_o2_ledger.py`。上述入口统一使用 `audit_common` 隔离设置与网络/数据库守卫。

verdict：O2_C_BLOCKED
