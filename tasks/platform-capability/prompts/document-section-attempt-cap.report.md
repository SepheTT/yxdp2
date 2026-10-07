# #764 后逐段整理调用上限诊断与修复

状态：READY。代码、合成回归、指定平台验收及仓库根全量均完成，两个指定测试库已删除。未重跑真实模型或发布。

## 目标与边界

目标：文档分段的四次调用预算能够用于实际交付；每段调用、提交及拒收可追溯；未完成的包装运行不能宣称 success，并能沿用既有 continue 重试未完成段。

完成条件：合成回放覆盖最后一次响应、空段、可修正拒收、截断、边界失败、父子审计关联和部分运行继续；指定平台离线验收全过并登记新增回归；仓库根全量零失败/错误；删除 `orgsec3_acc_test`、`orgsec3_full_test`。

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-orgsec3`。
- 分支：`fix/document-section-attempt-cap`，起始 HEAD：`f2f45b2a5813ccc4505472899a1216fd68aa3dcc`。
- 起始未跟踪 `.codex-out/` 保留；不 commit/push。
- 每次业务库连接第一条 SQL 均为 `SET default_transaction_read_only=on`，提交设置后只查数据。
- 不调用真实模型、不重启服务、不写业务库、不读取/打印 `.env`、不使用或配置禁用模型。
- 不创建或修改 Skill 资产、元数据或接线；只修复现有 `document_sections/v1` 运行路径。共享 V2 文件中的新增行为均由文档 profile/definition 分支限定，普通逐对象路径保持原有语义。

## 当前数据库与日志证据

包装：`ff230cde-08dd-48db-b0c8-e72673b68cff / 40f2a561-1a45-4119-993d-11728a856c96`。
单段：`79bbd27c-7475-4e6a-8ce6-db4132738fe3 / 15b32ffa-c1f5-4e38-bdf1-5fb6aad09e02`。
preview：`0c05a74a-de21-4160-83c2-6da208fd17a8`，2026-10-07 20:57:16 至 21:03:57 UTC，父运行 status=success。

1. 50 段全部 attempt=1，并且各有实际 `general_runs.parent_run_id` 子运行。账本 failed 36 / pending 14；pending 14 段都有已保存行，属于可继续的部分结果，并非未调度。47 段 reason=`model_attempt_cap`，另 3 个子运行确实失败；合计已保存 78 行。
2. `workflow_v2_iteration_items.child_run_id` 未写，但 `result_json.child_run.run_id` 已有子运行身份。子运行 `general_runs.trace_json.agent_trace.steps` 实际保存了工具 trace；不是完全无 trace，而是未投影到段账本、父运行查审计也无法直接关联。
3. 段账本 cost 合计 logical_calls=188、prompt_tokens=608,993、completion_tokens=68,994；按父子关系查询实际审计得到 200 次、prompt_tokens=636,802。差额为 3 个失败子运行的各四次调用，旧失败分支没有收取成本。199 次 finish_reason=`tool_calls`，1 次未记录 finish_reason；这次运行没有审计支持“大量输出截断”的判断。
4. 可解析工具 trace：append 成功 100 次、空批拒收 `no_entries_reason_required` 32 次；读取主范围被拒 `section_already_delivered` 13 次、无绑定锚点被拒 3 次，另 1 次补读成功。旧空批缺原因回执却提示修 `columns`，指向错误字段。

| 段 | 主范围字符 | 子运行 | 调用 / 输入 token | 实际工具链 | 旧结果 |
|---|---:|---|---|---|---|
| 0 | 5,805 | `48751778-facb-4a05-b9b9-7e105622a7ac` | 4 次 | 保存10行 → 再保存10行 → 空批缺原因被拒 → 第四次工具响应未执行 | partial，20行，上限停止 |
| 4 | 9 | `1d09b0a2-54f2-4c2d-b6cc-5ddc53cee233` | 4 / 10,275 | 重读主范围被拒 → 补读 → 接受无条目声明 → 第四次工具响应未执行 | failed，0行，上限停止 |
| 5 | 12 | `94e7194f-7bb5-4966-910a-0a5bdb3cef0b` | 4 / 9,148 | 重读主范围被拒 → 无条目声明 → 重复无条目声明 → 第四次工具响应未执行 | failed，0行，上限停止 |
| 7 | 9 | `1090a67a-7d45-4250-8d33-d21de6b48d6b` | 4 / 9,190 | 重读主范围被拒 → 无条目声明 → 重复无条目声明 → 第四次工具响应未执行 | failed，0行，上限停止 |

段 4/5/7 的已保存 section 都含 no_entries_reason 和一个 checked_range。无条目声明已经交上，并非没有整理结果。原始第四次参数未保存，本报告不声称知道其具体内容；能确认供应商返回工具响应，而预算检查阻止了它的执行。

三个真正失败的子运行：`3cb19cb9-2c04-46d1-935f-d58d57111ca8`（段16）、`fd9d5e4b-83c6-4796-8f84-bce4dbe7eb16`（段21）、`5c1e6692-1330-4051-adca-ebc5175d8ee1`（段30）。数据库 error_text=`tool runtime failed: 'notice'`；指定 backend.err.log 栈指向分段收尾遍历 reading_progress 的 `p['notice']`。补读错误生产者仅写 item_key/primary/complete/reason，缺少消费者要求的阅读范围字段。合成回放还验证同一记录会使 Excel 导出缺 document_name；修复生产者的完整记录，未给通用消费者加兜底掩盖错误。

## 根因与最小修复

### 最后一次响应被错误拦截

模型请求的 `reserve_attempt` 已把 attempts 增至4。工具执行前再次调用 `stop_reason`，把“不能再发第五次请求”当成“不能执行第四次已生成工具”。分段每次返回工具调用时，第四次响应都被拒执行，实际最多三个工具轮次。

修复只在分段路径区分模型请求准入与已生成工具落地：四次模型/HTTP尝试上限不变，第四次响应中的受限读/提交正常执行，不新增第五次通用收尾。时间与取消检查仍有效。包含传输重试的合成测试验证两次逻辑调用、四次物理尝试仍能保存最后一批。

### 读取与结束协议浪费轮次

- 首轮前仍通过真实 reader、授权及 receipt 一次交付全部主范围，保留实际发送观察器与引用核验。
- 模型侧读取 schema 改为显式 supplemental=true 的边界/引用补读；去掉 document_name/page_no/section_path 等整节导航参数，说明主范围已给出、通常直接提交。仍允许有必要的补读，不改变其授权与有界范围。
- 仅文档分段工具开放 `complete`：最后一批可同时设置 complete=true；已有保存行可空批 complete=true 收尾。无需模型再输出一次确认；旧 append 后文本确认和直接 JSON 路径继续兼容。
- 空段必须有 no_entries_reason 及全部 checked_ranges；合格声明同轮结束。缺失/过长原因和未覆盖范围分别给准确字段、准确修法，拒收不会自动完成。
- 宿主最终仍验证实际交付、依据及边界。complete 是模型的结束声明，不绕过原文/依据/结构缺口检查，也不宣称条目穷尽性已获证明。

### 可观测性与成本

- 子运行保存 `section_model_call`：轮次、传输尝试数、工具名、finish_reason、供应商 token usage、每个提交的 ok/保存行数/拒收代码与精简 issues。协议异常也保存 finish_reason 和 usage。未知 usage 保持 null，不伪造 token 数。
- 段账本 result_json.child_run.trace 与 attempts_json 中保留精简 trace；不保存原始模型推理或重复整行/整段正文。issues 最多8项、修法最多400字并保留总数。
- 成功和失败都收取子运行审计，保存每次传输的 logical_call_id、retry_index、finish_reason、token、错误类别；失败成本也入 cost_json。
- 文档子调用的 `llm_call_audit.run_id` 指向父运行，`source_id` 和实际模型解析上下文的 `general_run_id` 仍指向子运行；audit_metadata 的 segment_index/batch_id 指向冻结段。无需 schema 迁移。
- 段账本 child_run_id 在子运行实际存在后填入，遵守外键；创建前的预分配身份继续放 JSON。历史尝试保留对应子运行及诊断，不影响并发 CAS。

### 父运行状态与 continue

包装完整走完输出步骤不代表内容全部完成。只有汇总 completion=complete 才返回 success；否则使用既有 failed 状态及 `error_stage=document_sections_incomplete`，保存部分表格、Excel 和原因，提示继续整理。

这次 pending14 是已执行但部分完成，无需改调度器。既有 continue 仍按冻结版本/原文身份复核、最多3次段尝试、跳过 success 段。36页 V2 回归验证第一次有两个不完整段时父运行 failed，继续只执行这两段，第二次完整后 success，已完成段无额外模型调用。未新增状态枚举、基础设施或通用逐对象协议。

## 验证

- 集中回归：25 项，通过，失败0/错误0，8.810秒。
- 新增 `backend/tests/unit/test_document_section_attempt_cap.py`：9项，已登记 `scripts/acceptance/offline_manifest.json`。
- 覆盖第四次保存+同轮完成、无条目范围拒收后修正、已有行空批确认、一次拒收两轮修正、四次传输预算、文本截断记录、工具参数截断后两轮恢复、无绑定补读锚点不崩溃、未完成父状态保留产物。
- 既有36页端到端回归同步验证 failed→continue→success、子运行身份及精简trace落库；其他既有分段栏目、引用、边界、预算和取消回归继续执行。
- 平台验收：722 项，失败0/错误0/跳过0，104.620秒，退出码0。日志 `/tmp/orgsec3-acceptance-final.log`。
- 仓库根全量：13,455 项，失败0/错误0，既有跳过114，636.931秒，退出码0。日志 `/tmp/orgsec3-full-final.log`。跳过不计作已执行通过。
- 两个测试库：在维护库 postgres 查询确认活动连接为空后，执行 `DROP DATABASE orgsec3_acc_test`、`DROP DATABASE orgsec3_full_test`；随后查询 pg_database，确认两库均不存在。
- 最终 `git diff --check` 通过，HEAD 仍为 `f2f45b2a5813ccc4505472899a1216fd68aa3dcc`；index 未新增内容，未 commit/push。开始已有的 `.codex-out/` 未改动。

执行命令（均在仓库根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgsec3_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/orgsec3_full_test \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

## Now / Later / Not needed

- Now：上述运行根因、段诊断、父状态和指定离线验证。
- Later：部署后真实模型交付率、实际成本与原文完整性对照；本次禁止真实模型，不宣称历史失败运行或真实整书已重跑成功。
- Not needed：提高普通段调用上限、修改模型路由、修改 Skill 资产、新 runtime/服务/schema、大型 benchmark、业务库修数、重启、commit/push。
