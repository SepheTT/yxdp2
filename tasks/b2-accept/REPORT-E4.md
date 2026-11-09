# 方案 C / sol D / E4

**E4_READY：已按业务库原始范围原位修正隔离种子；管理员、成员的生产绑定 predicate 和 resource resolver 均为 true；PPI 经 prepare → generate 保存未发布版本，准入通过，停在试跑前。**

本轮模型调用 **0**，隔离库前后 `llm_call_audit=0 / general_runs=0`，known / unknown / inflight 均为 **0**。后端 PID **87533** 保持不变，`models_enabled=false / mock=false`。未停止隔离栈，未改产品代码，未写业务库，未操作正式服务，未发布、登记批准或 git add/commit，未输出患者正文、密钥或口令，未使用禁用模型。

执行时间：2026-11-10 02:34 起，约 10 分钟完成主要取证，低于 1.5 小时时限。工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int`，分支 `b2/integration-20261110`，HEAD `fec3f44ae4810662193d2f35c41f5cd888585ea9`。

## 原始范围：file 系统可见，KB 仍是管理员私有

业务连接建立即强制 `default_transaction_read_only=on`；查询使用 `REPEATABLE READ READ ONLY`，最后 rollback。仅查看精确资料、owner 角色、归属和 hash 元数据。

| 字段 | 业务库原始值 | 隔离库修正后 |
|---|---|---|
| file owner / uploaded_by | 同一管理员 `0e4039da-86f6-4705-8017-c33d7a84a8d7` | 映射为隔离管理员 `admin` |
| file.visibility_scope | `system` | `system` |
| file.folder_id / department_id | NULL / NULL | NULL / NULL |
| KB owner | 同一管理员 | 隔离管理员 `admin` |
| KB visibility_scope / kb_tier | **`user / personal`** | **`user / personal`** |
| KB department_id | NULL | NULL |
| 文档归属 | `documents.owner_kind=knowledge`；无 folder、无关联 rule collection | 原身份及层级保留；未复制业务集合 |
| 检索行 scope | `user`、原管理员 owner、无 folder | 行完全不改，hash 保持 |

因此不能将整份 KB 文档描述成“原本系统共享”。本轮恢复了原始的 **file/KB 不同层级**，没有把 `personal` 提升为 `system`。owner 角色映射保持“管理员拥有”，没有复制真实用户或口令。

证据：[原始权限与 owner](e4-evidence/source-scope-inspection.json)、[文档与归属](e4-evidence/source-affiliation-inspection.json)、[检索行范围](e4-evidence/source-retrieval-scope.json)、[实时范围及角色映射](e4-evidence/source-scope.json)。

## 修正方式与不可变材料

选择**原位修正**，没有另种同 hash 副本：E3 checkpoint 已绑定精确 file/doc/parse，新建身份会引入不必要的重绑定。新增环境脚本 [e4_reference_seed.py](e4_reference_seed.py)，默认只读；本轮仅执行一次 `--apply`。写连接检查受限角色和数据库均为 `yxdp2_b2_accept`，只允许精确两行的范围字段，并在同一事务内核对生产 resolver 和内容完整性；失败回滚。

实际发生变化的字段只有：`files.owner_user_id / uploaded_by / visibility_scope`，`kb_documents.owner_user_id`。没有改 binding predicate、产品 API、KB tier、文件夹、PDF、IR、解析、投影或检索行。

| 身份或材料 | 本轮保持值 |
|---|---|
| doc | `d11fb7ad-f11f-446b-a295-f939817dfc5d` |
| file | `0c54cee6-2ead-48c3-973a-081b9eb6f63c` |
| parse | `prun_c29d0c8d867248876ffa9d92aff2aa3e` |
| projection | `drp_4ca57281b1b16170545104ba97ca0573` |
| PDF SHA-256 | `fab9244578f6537ba9a63847dcd6bf7b5f9e3798af6e697ae11ba9f5a08702d5` |
| IR hash | `sha256:bdf3c9ffada76869c17423fd1628d087f265a7ca48f0b0204cae42495dc4cee1` |
| active projection hash | `sha256:7be2655b134ef92cccbe06ebc49b62dc85a51c73aa25512e7598986ee3b432ea` |

生产 `document_ir_repository_service.load_document_ir:253` 在修正前、事务内修正后、提交后均通过。**11 个复制资产逐字节 hash 相等，17 个非 scope 表的精确资料行 hash 全部相等**；包含 parse/projection 整行、137 blocks、240 cells、449 coverage units、181 KB chunks 和 181 retrieval chunks。另核对当前业务库 parse/projection 的全部 `*_hash` 字段与隔离库一致；file/KB 两行除上述范围字段外的 hash 一致。

证据：[原位写入回执](e4-evidence/reference-seed-apply.json)、[提交后只读复核](e4-evidence/reference-seed-verify.json)。未重解析、未重新 ingest、未调用向量服务；没有宣称向量检索已通过。

## 生产绑定与 KB 可读性分别核验

| 角色 | `bindable_file_where` | `_resolve_resources(role=reference)` | `resolve_readable_doc_ids` |
|---|---:|---:|---:|
| admin | true | true | true |
| member | true | true | **false** |

绑定使用现有 `general_authoring_service.py:143 / :160` 和 `visibility_policy.py:78`；KB 读取使用 `library_access_service.py:49 / :91`。成员 KB 不可读是原始 `personal + 管理员 owner` 的实际结果，源库等价非 owner 成员探针同样 false。**本轮要求的双角色绑定条件已满足；不把它签成成员完整检索/试跑通过。** 后续成员 PPI 终验须单独处理或确认这个真实前提，不能为验收擅自扩大范围。

隔离检查脚本 [verify.py](verify.py) 已按 E4 原始范围回执同时核对 scope 字段和两角色 ACL；没有删除权限检查或伪造 member-readable。病历样本自身的成员 ACL 仍均为 true。J2 **18 项检查全部通过**，35B 配置和路由保持 version **6**。[J2 回执](e4-evidence/j2-final.json)

## PPI prepare → generate 与准入

本轮接线方案直接沿用用户已授权的 E3 PPI 稿、现有 `deep_agent` 执行轨和 `freeze_packet_run_options` owner，不新造规则或产品机制。已读取创建协议和能力来源索引；实时 capability catalog、skills、KB inventory API 均可访问，精确依据另外以 DB/生产 owner 核验。[库存取证](e4-evidence/live-inventory.json)

复用 E3 有效十题 checkpoint，不调用旧 `/complete`，不重写问题答案。真实管理员 HTTP 完成 bridge/候选回读、现有五块选择核对、source-only preview、**prepare → generate**、版本列表和 generation 历史回读；正文规则未进入平台代码。`authoring_runtime_bridge.py:571` 的原生产引用验证现已通过。

| 项目 | 结果 |
|---|---|
| form / revision | `dc0482ec-d880-4b0f-973f-35e851340dc1` / **23** |
| checkpoint | `d1de66a0-76de-4d09-9695-f47ffb3426ba`，valid=true，10 条 core rules |
| 输入分母 | **7 条 PPI × 2 项 = 14**；背景 49，unknown 0 |
| skill | `08243a80-56c6-496c-8a7f-c8a59cb4c428`，status=draft |
| 保存版本 | `ad6e3525-db13-4fc4-8a15-b93df74f7ebd`；is_published=0，generation 历史可回读 |
| 生产冻结单次上限 | **1,000,000**，叙述容量阻断数 0 |
| 新规则准入 | **known 0 + unknown 0 + inflight 0 + 1,000,000 ≤ 3,000,000**；allowed=true |
| 停止位置 | 无 launch intent、run_id=NULL；未 POST 试跑 preview-stream |
| 原检验稿 | `3359b842-24ee-4ad9-a5f6-1cd090fd4ba9` 保留未发布；E4 前后私有状态完全相同 |

证据：[版本、checkpoint、资料绑定及冻结读回](e4-evidence/medication-version-readback.json)、[零模型前后账目](e4-evidence/zero-model-receipt.json)。13/13 现有 harness 单测通过；三份改动 Python 脚本语法检查通过；环境修正另有真实 DB/生产 resolver/API 验证，不用单测冒充真实运行。[测试回执](e4-evidence/harness-tests.json)

单次上限不保证完整完成。没有执行材料交付、封签、模型判断或成员终验；[C 清单](e4-evidence/admin-evidence.json) 保留缺少 run/report/seal 等实际运行证据的错误，不能登记批准。

## 当前边界和命令

sol A 在本轮并行修改了 `backend/app/services/authoring_form_service.py`，当前进程未加载该新文件。E4 证明的是**仍在运行的隔离进程**完成本次资料绑定及保存；没有验证 sol A 的 `/complete` 回归，也没有冒充最新源码已部署。本轮没有为此停栈。[进程与源码差异](e4-evidence/runtime-after.json)

当前只读复核命令及 Claude 后续串行执行/结算命令已更新到 [RUNBOOK.md 的 E4 段](RUNBOOK.md#e4原始范围种子已恢复停在试跑前)，所有新作者证据使用 `--evidence-dir tasks/b2-accept/e4-evidence`，E3 原证据不改签。当前可执行：

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-b2-int
TASK_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
"$TASK_PY" tasks/b2-accept/e4_reference_seed.py
"$TASK_PY" tasks/b2-accept/verify.py --phase j2
```

Now：本轮环境修正、双角色绑定、PPI 未发布保存和准入均已完成，停止于试跑前。Later：Claude 在 sol A 完成并审核后核对实际加载身份，再按后续授权串行取证；成员完整 PPI 运行另须核对原始 KB personal 读取限制。Not needed：产品权限变更、新资料身份、重解析、扩大 KB 范围、改模型/容量/额度、新服务或额外评测。

verdict: E4_READY
