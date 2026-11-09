# 方案 C 第 3 步 / sol D / E3

**E3_BLOCKED / NOT READY：额度阻断已解除，检验新稿已保存未发布且准入通过；PPI 仍缺少能保留精确资料身份的合法共享迁移入口，重确认后 prepare 仍被产品权限门拒绝。当前不能开启模型。**

取证时间：2026-11-10 02:22–02:33 +08:00；用时约 11 分钟，未到 2 小时时限。工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int`，分支 `b2/integration-20261110`，HEAD `fec3f44ae4810662193d2f35c41f5cd888585ea9`。

本轮模型调用 **0**；隔离库前后 `llm_call_audit=0`、`general_runs=0`，known / unknown / inflight 全部为 **0**，共享剩余 **3,000,000**。栈始终 `models_enabled=false`、`mock=false`，没有执行 `--allow-models`。未修改产品源码，未写正式业务库、未操作正式服务、未发布/登记批准，未 git add/commit，未输出密钥或口令。隔离稿件写入全部通过真实管理员产品 API；资料探针的 PATCH 被拒绝，SQL 全部只读。

## 完成条件与现场结果

原完成条件：两类均到达“当前作者范围的新版本已保存未发布 + 按冻结单次上限准入通过”，停在发起试跑前。

| 项目 | 结果 |
|---|---|
| 新额度规则 | 已替换并验证；全隔离库 known + unknown + inflight + 当前生产 freeze 的 total_token_limit ≤ 3,000,000 |
| 单次冻结上限 | 当前批准 authoring_defaults 与检验版本生产冻结值均为 **1,000,000**；未改型号、容量、路由或配置版本 6 |
| 原 91 条检验复现 | 只读重冻原第 1 版，仍为 91 × 2 = 182；新准入 **0 + 1,000,000 ≤ 3,000,000，通过**，证明额度阻断独立解除；该旧范围不用于后续执行 |
| 新检验范围 | 5 个精确名称，各两次测量且各条有参考范围；**10 条原始测次 × 2 项 = 20**，背景 0、unknown 0 |
| 新检验版本 | 十题重确认 → 五块保存 → preview → prepare → generate → 版本及 generation 历史回读均通过；第 **2** 版未发布，准入 allowed=true，无 launch intent / run_id |
| 旧检验版本 | 原版本仍存在且未发布，generation 历史共两条；没有覆盖或删除 |
| PPI | 重走全部十题确认，当前 checkpoint 有效，7 × 2 = 14，背景 49；prepare **409 bridge_reference_changed**，无保存版本，不能伪造其版本冻结准入 |
| PPI 资料 | 实际可读 admin/member 均 true；生产绑定 predicate 与 resource resolver 均 **admin=false / member=true** |
| 验证 | **13/13 单测 PASS**；J2 配置/隔离 **18 项通过**；真实 `--execute` 在零模型门 exit 2，未 POST preview；源码/依赖仍与运行清单一致 |

检验 form `010a9e2f-777f-4f01-8f11-d4232015bea5`；新 checkpoint `66b03bf8-ace4-423a-9815-7ecaba8b1916`；新 version `3359b842-24ee-4ad9-a5f6-1cd090fd4ba9`。旧 version `d3513ab6-78f4-43f9-a042-e02f5e172354` 保留。证据：[版本回读](e3-evidence/laboratory-version-readback.json)、[作者选择](e3-evidence/laboratory-author-choice.json)、[旧范围新规则复验](e3-evidence/old-laboratory-budget-recheck.json)。

5 个名称为：`IgG型M蛋白`、`轻链Lambda型M蛋白`、`轻链Kappa型M蛋白`、`IgA型M蛋白`、`IgM型M蛋白`。均逐字匹配真实 candidates；只保存为作者内容及私有名单，没有进入平台代码。E2 的“3 组跨时检验”按 item_code 优先分组，不能当作精确名称数；本轮直接按精确名称核对，实际有 **5 名各两测次**，不需要放宽 4–6 名的要求。[名称统计](e3-evidence/laboratory-name-inventory.json) 不含测量值或患者正文。

## 唯一剩余阻断：PPI 精确依据的共享迁移

因果链仍是：隔离种子 `files.visibility_scope=user / member owner`、`kb_tier=personal` → admin 可读取却不满足文件绑定 predicate → bridge `_validate_references()` 调用 `_resolve_resources()` 拒绝 → prepare 映射为 409 `bridge_reference_changed`。这是隔离种子前置条件，不能据此放宽产品权限。

本轮已核对当前产品入口：

- `backend/app/api/v1/library.py:1749` 的 `FilePatchBody` 仅有 display_name / folder_id / lifecycle_action；`library_file_service.py:1012` 对应 owner 同样不提供 visibility 迁移。
- 管理员实际 `PATCH /api/v1/library/files/0c54cee6-2ead-48c3-973a-081b9eb6f63c`、body `{"visibility_scope":"system"}` 返回 **400 NO_CHANGES**。前后 file/doc/parse 行 hash 与所有复制资产 hash 一致，没有暗改权限。
- `upload_service.register_copied_file()` / `create_pending_kb_document()` 新建 file/doc 身份；资料上传 API 会排队 ingest。当前检视的 library/KB/内容导入 owner 没有提供将这份现有精确身份原位转为共享的操作，不能把重新上传当作“原 parse/IR 已保持”的证明。本轮没有重新上传、重解析或借文件夹移动绕门。

资料身份保持：doc `d11fb7ad-f11f-446b-a295-f939817dfc5d`，file `0c54cee6-2ead-48c3-973a-081b9eb6f63c`，parse `prun_c29d0c8d867248876ffa9d92aff2aa3e`；PDF SHA-256 `fab9244578f6537ba9a63847dcd6bf7b5f9e3798af6e697ae11ba9f5a08702d5`。生产 `load_document_ir`、实际 PDF 字节、IR hash 和 E1 回执记录的全部资产 hash 均重新核对相等。证据：[初始身份与 hash](e3-evidence/reference-before.json)、[真实权限及拒绝探针](e3-evidence/reference-blocker.json)。

### 给 Claude 的最小复现

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int
TASK_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
"$TASK_PY" tasks/b2-accept/verify.py --phase j2
"$TASK_PY" tasks/b2-accept/e3_reference_probe.py --probe-unsupported-patch
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication
```

预期：探针 shared_binding_ready=false，PATCH 400 NO_CHANGES；最后命令 exit 2 / `http_409:bridge_reference_changed`。当前 PPI form `dc0482ec-d880-4b0f-973f-35e851340dc1`、revision **23**、checkpoint `d1de66a0-76de-4d09-9695-f47ffb3426ba`；10 个当前确认齐全、checkpoint valid=true。[重确认回执](e3-evidence/medication-reconfirmation.json)。

需要 Claude 处理的最小缺口：找到产品 owner 支持的精确资料合法共享迁移；若确需新增产品实现，另行审核该最小变更。本轮按“若必须改产品，写最小复现交 Claude”停止在此，不直改可见性 SQL、不冒充 member、不改绑定 predicate、不改文件/解析/IR/PDF。

解除后验收必须同时满足：原 file/doc/parse 身份与全部内容 hash 保持；真实 admin/member 的绑定 predicate 和 resolver 都 true；PPI 重确认并经 prepare→generate 保存未发布版本，再生产 freeze 准入通过。当前这些条件尚未成立。

## 脚本改动与验证边界

`admin_evidence.py:145` 的准入现在使用全隔离库占用加本次生产冻结上限；`preflight():345` 不再用“每对象一页 × 两答”的完整完成理论界。unknown/inflight 仍足额计入，缺失计费见证、活动运行、配置漂移及串行次序继续阻断；检验启动仍要求 PPI full_success 且结算。全库历史、祖先 attempt 去重、实际超预占完整计费均保留。叙述 plan 只验证来源容量，不冒充真实交付/封签。

没有把准入通过当作完整完成保证：预检明确 full_completion_guaranteed=false；单次 cap 命中后的 partial 保留实际 completion / stop_reason，full_success=false，不启动下一域。现有 collect 只有 expected_pairs=resolved_pairs、无 stop_reason、身份/封签及费用等条件通过才标完整成功。该真实运行路径本轮未调用模型，**没有宣称已实测 cap-hit partial、流、封签或临床结果**。

新增 `--reconfirm` 经真实十题 API 强制重确认；保存版本历史、保留旧版本。演练若预算拒绝会直接失败。当前输出改到 `e3-evidence/`，E2 报告和原证据不改签；隔离私有状态保留在原位置，并保存 E3 前副本。新增 `e3_reference_probe.py` 给出受回环网络约束的最小复现，所有 SQL READ ONLY，不含共享权限写操作。

测试覆盖：300 万恰好等于/超一 token；known+unknown+inflight 三项累加；缺失/零/负/布尔/非整数冻结上限拒绝；历史调用、祖先池去重、实际超预占、活动运行与缺失费用；零模型拒绝、引用脱敏、阶段配置边界。单测无 HTTP/DB/模型交通。[13 项结果](e3-evidence/harness-tests.json)、[零模型真实拒绝](e3-evidence/disabled-execute.json)、[J2 核验](e3-evidence/j2-final.json)、[前用量](e3-evidence/usage-before.json)、[后用量](e3-evidence/usage-after.json)、[最终零模型证明](e3-evidence/zero-model-receipt.json)。

## Claude 后续执行命令

完整命令已更新在 [RUNBOOK.md 的 E3 段](RUNBOOK.md#e3零模型闭环与-claude-后续执行)。当前禁止执行启用步骤。先解除资料阻断，再在零模型栈运行两类演练，必须均保存未发布且 allowed=true。

之后才执行以下步骤；每一块的条件未满足就停止新调用：

```sh
# 前置：PPI 合法共享、两类零模型演练均已通过；不重复 seed/apply。
"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start --allow-models
"$TASK_PY" tasks/b2-accept/verify.py --phase j2 --expect-models enabled

# 先 PPI，仅启动一次，随后读同一运行并核算整个隔离库。
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication --execute
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain medication --collect

# 仅第一份 full_success、终态且费用结清后继续；重新扫全库并准入。
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain laboratory --execute
"$TASK_PY" tasks/b2-accept/admin_evidence.py --domain laboratory --collect
```

断流或 partial/失败后禁止重发 execute；取消并等待既有运行终态，只 collect 结算。结束时先保留终态核算证据，再恢复零模型，成功或失败都保留全部账目、配置和版本：

```sh
"$TASK_PY" tasks/b2-accept/manage.py stop
"$TASK_PY" tasks/b2-accept/manage.py start
"$TASK_PY" tasks/b2-accept/verify.py --phase j2
```

Now：仅剩 PPI 精确资料的合法共享迁移及其保存/准入复验。Later：Claude 串行两次真实管理员取证、独立代审、成员终验，共扣同一 300 万。Not needed：扩大产品读取/绑定权限、调整模型或额度、新服务、大批评测、直改业务表或填 passed。当前 [C 清单](e3-evidence/admin-evidence.json) 如实保持未执行/不完整，不能登记批准。

verdict：E3_BLOCKED
