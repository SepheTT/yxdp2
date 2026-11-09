# 方案 C / sol D / E2 管理员取证脚本

**E2_BLOCKED：取证脚本、分阶段 verify 和零模型拒绝保护已交付；检验稿已生成并重开未发布版本。PPI 稿被隔离资料的管理员绑定权限阻断，检验“该类全部”的保守预占超过 300 万。两类完整的试跑前闭环尚未同时成立，现在不应开启模型。**

取证截至 **2026-11-10 02:18 +08:00**，未达到 3 小时时限。工作区与分支仍为本整合 worktree / `b2/integration-20261110`，HEAD `fec3f44ae4810662193d2f35c41f5cd888585ea9`。

本轮模型调用 **0**；隔离库 `llm_call_audit=0`、`general_runs=0`，known/unknown/inflight 均为 **0**，共享剩余额度 **3,000,000**。没有使用 `manage.py --allow-models`、没有模型 SDK 请求、没有试跑启动、发布或批准登记。仅通过真实管理员 API 创建/确认隔离稿件与一个未发布版本；没有手改 skill/runtime JSON、修改产品源码、写正式业务表、启停正式服务或 git add/commit。

## 现场结果

| 检查 | 证据与结论 |
|---|---|
| J2 配置检查 | `verify.py --phase j2` exit 0，18 项检查通过，`J2_CONFIG_READY`；容量逐字段等于 final JSON，唯一 35B 路由，config_version=6 |
| 实际隔离进程 | 8111 / 3111 / 6391；backend PID 87533，models_enabled=false、mock=false；源码/依赖 SHA、HEAD、listener、cwd 与启动清单一致 |
| PPI / MC01674 | 新建 → 十题确认 → complete checkpoint → 五块保存 → candidates/preview 均已通过；勾选实际候选中的 1 个精确 PPI 名称，7 条目标 × 2 项 = **14**；声明同病历全部 56 条用药为背景范围，preview 背景 **49** 条，排除与目标重复计数 |
| PPI 版本生成 | `/prepare` 返回 **409 bridge_reference_changed**，未到 generate；没有保存版本或 run_id |
| 检验 / MC03463 | 新建 → 十题确认 → 五块保存 → preview → prepare → generate → versions 与 generation 历史重开均通过；“该类全部” **91** 条原始测次 × **2** 项 = **182**，背景 0，unknown 0 |
| 检验保存版本 | form `010a9e2f-777f-4f01-8f11-d4232015bea5`，checkpoint `a0ea973c-cc84-4856-acad-9eeecca44f4c`，version `d3513ab6-78f4-43f9-a042-e02f5e172354`，版次 1，未发布；多次演练复用同一版本 |
| 禁用模型拒绝 | 真实运行脚本的 `--domain medication --execute`，exit 2 / `models_disabled_no_preview_posted`；在作者动作/preview POST 之前拒绝，前后审计及运行均为零 |
| 脚本安全测试 | **11/11 PASS**，无 HTTP/DB/模型交通；覆盖累计额度、祖先池去重、未知与在途、显式零结算、实际超预占、串行准入相关门、阶段配置隔离、F4/引用脱敏 |
| C 清单接入 | 实际执行 `prepare_c_acceptance.py --evidence ...`，读取 6 条绑定、生成 4 条 pending 草稿；**exit 1 / approved=false**，准确报告未执行/不完整项，没有快照身份不匹配，也没有修改资格索引 |

这不是浏览器验收、模型能力通过或成员终验。流消费、F4 轮询、真实签封/引用和报告回读代码已实现，**本轮没有真实运行，不能宣称这些路径已通过**。检验可选精确名称的 CLI 已提供，本轮真实稿保持“该类全部”，未为适配额度修改范围。

## 两个实际阻断

### 1. PPI 依据副本只能由 member 绑定

最小复现：零模型栈运行 `admin_evidence.py --domain medication`，恢复 form `dc0482ec-d880-4b0f-973f-35e851340dc1`，revision 12，checkpoint `264dfa19-f611-470c-b652-beacd2a9dc83`，在 `/prepare` 稳定返回 409。

因果链：E1 `copy_reference.py` 将精确依据副本设为 **member owner / visibility_scope=user / kb_tier=personal** → 十题的 METHOD 读取能取得同一 file/parse/hash → bridge `_validate_references()` 调用 `_resolve_resources()` → `bindable_file_where()` 使用 `visibility_where_for_files()`，管理员并无跨用户私有文件绑定权限 → 资源解析拒绝，被桥接映射为 `bridge_reference_changed`。

已只读核对：检查点的 file_id、document_id、version、file_hash、parse_run_id 与当前资料全部一致；文件 active、library_upload、guideline。对同一生产绑定 predicate，**admin=false，member=true**。所以不能把它描述成“资料版本真的变了”，也不能把管理员读取成功当成管理员可绑定。

相关 owner：`tasks/b2-accept/copy_reference.py` 的私有副本归属设置；`backend/app/services/general_authoring_service.py:bindable_file_where/_resolve_resources`；`backend/app/services/visibility_policy.py:visibility_where_for_files`；`backend/app/services/authoring_runtime_bridge.py:_validate_references`。脱敏复现见 [blockers.json](e2-evidence/blockers.json)。

分类为**隔离环境前置权限缺口**，尚不能据此要求放宽产品权限。交 Claude 安排最小修复：为这份精确依赖提供管理员与成员均合法可绑定的隔离资料身份/共享范围，再重走确认及版本生成；保留原文件、parse/IR/PDF hash 与 ACL 证据，不冒充 member、不跳过绑定门。本轮没有修改权限或种子。

### 2. 检验“全部”不能在当前最坏预占规则下准入

直接使用保存版本及生产 freeze owner 的当前获准配置，不使用旧 27B 或旧草案参数：判断 `input_budget=180000`、`output_reserve_tokens=32768`，两阶段均 thinking=enabled，max_tokens=16384；单 run 池为 1,000,000。

零模型物理范围计划得到整理 1 段，预占 **60,280**。按协议对判断采用每对象一页、首答加一次补问的保守界：

```text
判断：2 × 91 × (180000 + 32768) = 38,723,776
本次：60,280 + 38,723,776       = 38,784,056
累计已用/未知/在途             = 0
共享授权                      = 3,000,000
准入                          = 拒绝，session_budget_insufficient
```

这不是实际消耗预测或临床问题；实际可能更低，但不能据此越过用户要求的最坏预检。100 万 run 池可能导致合法 partial，也不能替代本轮完整成功条件或重置共享余额。32768 是批准的**工程预留**，没有被本脚本升级成网关物理输出保证。

PPI 尚无保存版本，因此未伪造其完整预检。仅判断部分按相同当前配置的保守界就达 2,978,752，留给整理及历史费用的空间很小；不能假定解除资料权限后就一定有预算。

交 Claude/作者决定：保留 300 万时，只有实际 B1 允许的勾选范围才可显式重新确认，再重算预算；坚持 91 条全部时须另行决定预算/验收范围。脚本默认不删对象、不换参数、不提高 cap、不借旧池。

## 脚本与证据合同

[admin_evidence.py](admin_evidence.py) 通过现有表单/十题/complete/bridge/prepare/generate API 工作；答案复用 `backend/tests/support/authoring_bridge.py:answers`，按真实样例调整，PPI 明确绑定精确依据，检验逐原始测次处理。型号、容量和来源字段均由生产 owner 读取，未把合成夹具的模型/预算带入版本。

每次真实启动前只读扫描**整个隔离库**历史审计及池：`known_actual + unknown_reserved + inflight_reserved`；祖先镜像按 attempt_id 去重，普通历史调用也计费。未知审计不能按零处理；只有明确 settled-zero 的拒绝才按零结算；prompt+completion 计一次，reasoning 不另加。全局文件锁阻止本脚本并发准入；成员终验及其他执行人仍必须遵守同一串行纪律，不能把该锁当作新平台共享费用服务。

来源预检是完整声明范围的物理来源计划，使用生产 `packet_narrative_preparation.plan`；没有声称已执行依赖真实 run binding 的 `packet_v2_input.prepare`，更没有制造发送回执/整理签封。实际 prepare、请求交付、封签、首答采纳和补问证据只从真实运行台账回读，Claude 必须独立复核。

执行时先持久化 launch intent，再单次 POST generate 返回的真实 preview-stream；取 X-Run-Id、消费流、轮询 F4、两次 API 与数据库报告比较，并保存内容无关的请求/签封/引用身份、逐调用用量和全库累计。`completed_pairs` 明确映射生产 `completion.resolved_pairs`，不把 addressed_pairs 当完成。partial、来源/版本/路由/分母不一致、费用未知或签封失败均不能标完整成功。用药未完整结算前不能启动检验。

中断后 `--collect` 恢复既有 generation/run；出现过 launch intent 就不能重新 `--execute`。当前清单如实保留空 run_id/报告/签封及 completeness_errors，不补造审核人、时间或批准。

- 脱敏清单：[e2-evidence/admin-evidence.json](e2-evidence/admin-evidence.json)，含八类 evidence_refs 的文件 hash。
- 零模型和进程证明：[zero-model-receipt.json](e2-evidence/zero-model-receipt.json)、[evidence-j2-config.json](evidence-j2-config.json)。
- 清单消费结果：[evidence-check.json](../b2-int/e2-c-check/evidence-check.json)；当前 complete_manifest=false / approval=pending。
- 安全测试：[test_admin_evidence.py](test_admin_evidence.py)、[harness-tests.txt](e2-evidence/harness-tests.txt)。
- 完整执行、停止与恢复命令：[RUNBOOK.md](RUNBOOK.md) 的 E2 段。私有状态/逐 API hash 在 `.private/admin-evidence/`，不输出凭据、患者正文或原始模型消息。

`verify.py` 已拆为 `--phase e1`（配置前空容量/空路由/零调用）与 `--phase j2`（配置后获准容量/路由及持续累计）。J2 允许显式检查 enabled 模式，但不会启用模型。J2 最终版只从私库查询后端连接元数据；早期复用旧检查时只读查询过源库权限和 pg_stat_activity，未写源库，现已移除此依赖。E1 历史报告没有被改签。

## Claude 执行顺序

**先解除上述两项前置阻断并完成零模型预检；当前不要执行下面的启用步骤。** 通过后在宿主普通终端操作，后台调用与代审仍由 Claude 负责：

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int
TASK_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python

"$TASK_PY" tasks/b2-accept/verify.py --phase j2
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain laboratory
# 若真实 B1 已确认勾选，检验命令另加 --laboratory-names-file 私有精确名单文件。

"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start --allow-models
"$TASK_PY" tasks/b2-accept/verify.py --phase j2 --expect-models enabled

"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication --execute
# 第一份完整成功且已结算，再启动第二份；脚本重新读全库累计并准入。
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain laboratory --execute
```

任何首份 partial/失败、未知/在途费用、身份漂移、分母/引用隔离错误或输出硬界失真，停止新调用/下一份。按既有 cancel endpoint 取消并等终态，使用 `--domain 对应域 --collect` 回读结算；不能盲重发。实际超预占完整计入，不把历史 overrun 标记单独当成永久封池，也不能忽略路由硬界失真。

两类证据完整后，先运行无登记的清单检查。Claude 代审独立回读原始台账/请求/签封、来源 ACL 和报告，亲自出具回执，才按 C 协议另行登记成员终验资格；不在此脚本代签。此后两次 member 终验继续扣同一 300 万累计余额。

结束时先终态结算，再恢复零模型，**保留容量/路由/全部账目**：

```sh
"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start
"$TASK_PY" tasks/b2-accept/verify.py --phase j2
```

Now：隔离资料绑定权限与真实稿范围/预算决策；Later：Claude 两次管理员真实取证、代审、两次成员终验；Not needed：产品权限补丁、全局模型调整、新服务、大批评测或手填 passed。

verdict：E2_BLOCKED
