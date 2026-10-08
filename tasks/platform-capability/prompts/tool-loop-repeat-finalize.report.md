# 重复保护转仅提交收尾与 HTTP 400/504 排查

状态：**BLOCKED（历史 HTTP 400 的具体原因缺少传输证据）；通用修复与全部要求的离线验收 READY。**

工作区：`yxdp2-wt-repeatfin`；分支：`fix/tool-loop-repeat-finalize`；HEAD：`da8ae1ebea7b2d167551c4ad5a11f3cfe3abc57f`。未 commit/push、部署、重启服务、SSH、修改模型路由或预算配置。原有 `.codex-out/` 未改动。

## 冻结目标与完成条件

逐项/表格运行在第五次相同工具调用触发重复保护后，停止检索，复用现有最多两轮的仅提交收尾；第一轮提交被合同拒绝时提供具体纠正信息，让第二轮纠正。第二、第三次相同检索提前提醒。未提交项仍由宿主填为 `not_checked` 并说明原因，引用不合格仍降级；不提高输入、时间、调用或输出上限。

验收区分：合成测试证明控制流和证据合同；真实调用诊断证明传输行为。没有把外层 `success` 当作逐项核对或临床审核成功，也没有宣称修复后真实处方已提交 8/8。

## 亲自核对的根因

读取了 AGENTS.md Decision and Execution Standard、两份优先架构文档、第四轮报告与 continuation.json，并以 PostgreSQL `default_transaction_read_only=on` 读取真实 `general_runs` 和 `llm_call_audit`。

### 1. 重复保护绕过收尾

`deep_agent_tool_runtime_service.py` 的 native loop 在收到单个工具调用后，比较工具名和 arguments 的签名。连续相同第五次，原实现抛 `DeepAgentError("工具调用陷入循环: ...")`，第五次不执行。异常进入 `interrupted_table()`，直接 `close_table('', 'tool_call_repeated')`，再封存结果，未进入循环尾部的 `loop_budget.finalize()`。

基线父运行 `d319e608-6ac2-496c-ab3c-a3777d04f5b4`、`dd532507-4363-4b19-831d-062e2dcffffd` 共 110 个成功封存子结果：29 个未完整提交，其中 28 个模型提交 0 项、1 个提交 2 项；14 个 `tool_call_repeated`，15 个 `input_cap`。重复失败的 14 个运行均为相同 `search_skill_kb` 连续请求第五次后停止、append 调用 0 次；宿主只能补未检查。

### 2. input_cap 不是“两轮都用完”，而是第一轮没发出

29 个未完成结果中的 15 个 input_cap，`tool_loop_finalize.rounds` **全部为 0**，`failure=input_cap`。例子：

| run_id | 模型已保存项 | 原收尾审计 | 原压缩审计 |
|---|---:|---|---|
| `e07eb873-8b0e-42bd-92e8-dc0551cb1fdd` | 0 | before=61,794；rounds=0 | 61,794 → 62,922 |
| `2972d837-c12b-45aa-8294-a5aecafd6bb4` | 2 | before=59,982；rounds=0 | 59,982 → 62,192 |
| `68e8e56d-2366-4254-8aa5-6ea1833b055d` | 0 | before=59,908；rounds=0 | 59,908 → 59,883；增加收尾指令后 admission 仍失败 |

这些是平台估算 tokens，不是供应商实际 usage。上限仍为 60,000。旧收尾只在第一次请求前压缩，且按“刚好不超上限”停止，没有为下一轮新增模型工具参数、拒绝回执留空间。短原文替换成 verbose 回执可能增大请求。

原文问题另有代码实证：`submission_closing=True` 时原表格 compactor 可把尚未提交的已交付原文全部变成 hash 回执；有限表格又串接 `DocumentDelivery.compact_history`，后者会继续去掉长原文。宿主保留原文不等于模型还能看到原文。不能从这 15 个零轮审计推断模型曾尝试收尾后忘记原文；这些运行根本没调用到收尾模型。

### 3. 收尾合同拒绝后，纠正轮被新增长度挡住

另查到先前批量试跑子运行 `9184f384-35bb-458d-8b39-351d20b293bd`（版本 `40797e09-fd05-4ac0-aebd-f1d1ac49b827`）：

- 收尾第一轮已发出，估算 input=59,352，append 回执 `ok=false, error=check_items_envelope_invalid, saved_rows=0, remaining_pairs=8`。
- 回执仅给 error 名、expected_columns 和 start_row，没有指出哪个 envelope 字段错误。
- 收尾审计 `rounds=1, submitted_batches=0, failure=input_cap`，第二轮没有发出。

原实现本已有 `for range(2)` 和工具回执回传，并非完全没有纠正机制；缺口是具体纠正信息不足，以及第二次 admission 前不重新压缩、第一轮没有留下纠正输入空间。此例与基线 15 个零轮运行分开计数。

## 通用修复

| 文件 | 改动与必要性 |
|---|---|
| `backend/app/services/deep_agent_tool_runtime_service.py` | 有表格 accumulator 且存在 append 工具时，第五次重复设置 `budget_stop_reason=tool_call_repeated` 并退出读取循环，进入同一仅提交 finalizer。第二、第三次相同读取后加通用提醒和 trace；第五次读取不 dispatch。没有提交能力的运行保留原异常行为。 |
| `backend/app/services/structured_table_result_service.py` | envelope 拒绝增加 `issues.field/expected/fix`，指出 columns、rows、start_row 等具体问题。压缩保留每个未提交来源的最新原文，只有更小的回执才替换短文本；有限表格使用这一 compactor，实际交付 observer 和宿主原文记录继续保留。 |
| `backend/app/services/tool_loop_budget.py` | 保持最多两轮。两次 admission 前均按同一硬上限重新整理历史，第一轮预留纠正输入空间；相同成功读取结果保留一份原文，旧重复结果指向保留的工具回执，协议对仍完整。必要时只保留真实原文前缀，不生成摘要；拒绝回执和已保存有限检查的合法调用参数不被去重。第一轮被拒后明确提示只剩一次纠正机会，禁止检索或重写已保存项。 |

空间预留目标为原输入上限减去 `min(final_output_tokens+1024, max_input/4)`；它不是新上限。实际完整 transport admission、时间和累计/attempt 预算仍可拒绝请求。即便没有足够空间/时间纠正，也不越过原硬上限，不编造提交。未提交项保持宿主补缺，身份错误与取消仍原样 fail closed。

## HTTP 400/504：已知与无法恢复的证据

### 历史 400

父运行 `39ee56b9-cfeb-4348-966d-68e375dff7f0` 的审计共 **154 次请求：138 次 200、16 次 400**，16 个子运行各一次 400，无 400 重试。400 耗时 **260–575 ms**，均为 `HTTPStatusError`，上游摘要：

```text
provider_http_error; http_status=400; provider_code=400; provider_type=BadRequestError
```

实际模型 `qwen3.8-27b`、配置 57；max_tokens=4000、temperature=0.1、top_p=0.9、stream=true、top-level enable_thinking=false。9 个子运行首请求就 400；另 7 个此前分别成功 1/2/10 次。因此无法把所有 400 归为工具提交失败或多轮 tool 消息格式问题。该批此前成功请求的已观测 prompt 最多 24,190 tokens；基线成功审计曾接受 58,288 prompt tokens。这些只是成功请求的 usage，不能替代失败请求的大小。

**历史失败请求的精确大小、error.message、原始响应 body 均未保存。** `llm_call_audit` 只有 request_hash、usage 和生成参数；400 的 usage 为空，不能当作 0。当前错误审计有意只保留 provider code/type，避免响应回显患者材料。模型 registry 也没有存上下文长度字段。不能从 SHA256 反推出请求内容或长度，不能事后确认 400 属于请求过大、max_tokens/参数冲突还是供应商拒绝。没有证据支持放宽输入预算或静默改参数。

### 历史 504 与本次真实诊断

正式单对象复查 `033a5cbd-0382-4516-9cc1-c1fcc054f0b3` 三次同一 request_hash，retry_index=0/1/2；耗时分别 **60,260 / 60,174 / 60,365 ms**：

```text
provider_http_error; http_status=504; provider_code=bad_response_status_code; provider_type=upstream_error
```

对代表 400 子运行 `ab59ce10-c79c-4da8-b9a4-8126f65f8ffe`，使用保存的输入、绑定、版本、原模型配置，在只读连接中重建首轮，再在实际 HTTP 边界拦截：JSON UTF-8 **40,646 bytes**（紧凑序列化，不是 TLS/wire 字节），序列化字符 **23,536**；三个工具为 append_table_rows/search_skill_kb/read_skill_kb_section；参数与上述一致。

重建 hash `78ac4d37c058fd02177b6a2ab29b30cdf6d279e87245cbfb0fb7adcdb036b008` 与历史失败 hash `8c1da9a16f58d49675757861364b405a08bda02dad2d897ee28a1a35c307e039` **不相同**。所以这个大小只描述本次重建请求，不冒充历史 400 的精确请求大小。

真实诊断共三个请求，未执行模型返回的工具：两个 max_tokens=1 请求 HTTP 200，分别约 3.4/3.2 秒（usage 未提供）；同一重建请求保留原 max_tokens=4000，经正常模型解析与 per-attempt audit 路径调用一次，**60,301 ms 后 HTTP 504 / upstream_error**，无重试。审计 ID：`llma_bc19affb0b60421ebd1b6089f64d569e`，source_kind=`admin_test`。响应没有上下文超限或参数非法的可识别信息，未保存任何患者或凭证文本。

**504 已确认是上游返回的超时响应，且在本次又复现；不是本地 HTTP 客户端 TimeoutException，也不是 append 合同拒绝。** 此证据不能说明供应商内部究竟是负载、生成耗时还是其他服务故障，也不能证明历史 400 是供应商偶发。本次不增加重试/超时、换模型、修改全球策略。未在 Studio 启动更多处方验证：本地修复尚未部署，且原规模请求又复现上游超时，继续扩大调用不能验证当前补丁。

## 离线验证与清理

新增 `tests.unit.test_tool_loop_repeat_finalize` 的 7 项测试已加入 `scripts/acceptance/offline_manifest.json`：

- 重复第五次转仅提交：实际读取 4 次、收尾 2 轮，保存 1 项、宿主补缺 2 项；第 2/3 次提醒可见。
- 未提交保持 3 项 not_checked；不同查询不触发提醒或重复保护。
- envelope 具体拒绝后第二轮纠正，3 项模型保存；无依据的一项仍降级 manual_required。
- 两轮仍拒绝后宿主补未检查，无第三次调用。
- 短原文压缩不增长；重复长读取能在原输入上限内收尾，模型仍看到真实原文前缀。

原收尾测试改为检查保留的真实前缀；跨相邻单元、压缩后引用、下载 Excel 的测试改用足够长的合成背景，继续证明真正压缩后的依据解析与导出。没有新增 skip，也没有移除证据断言。无生产 PPI 专用逻辑。

定向回归：**96 项，0 失败/错误/跳过**。平台离线验收：**927 项，0 失败/错误/跳过**。完整脚本也已以 exit=0 结束。

| 检查 | 最终结果 |
|---|---|
| `scripts/acceptance/run_platform_acceptance.sh` | PASS：927 项，165.270 秒；0 failure/error/skip |
| `scripts/test-all.sh` | PASS：unittest 13,655 项，709.482 秒，114 项既有条件跳过，13,541 项通过，0 failure/error；HMAC proxy pytest 3/3，通过，0.09 秒；exit=0 |
| 独立测试库清理 | `yxdp2_repeatfin_20261008_test`、`yxdp2_repeatfin_full_20261008_test` 均无连接后正常 DROP；回查 pg_database 无这两个库，未使用 FORCE |
| agent-runtime/node_modules 临时软链 | 已核对目标为主仓依赖，随后 unlink；本工作区路径已不存在，主仓依赖保留 |
| `git diff --check` | PASS |

两个完整脚本使用不同的上述新测试库；环境为 `PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`、`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`。脚本的 test_env 隔离模型、外部网络、数据库和私有临时 Redis。完整脚本的 114 个原有 skip 为明确 PG opt-in、缺少真实/私有历史夹具、已退役入口、Docker/OS 进程元数据等条件；本任务新增 7 项均执行且通过，没有新增 skip 或放宽门禁。

最终日志 SHA256（本机 `/tmp`，不含本次真实处方请求/响应正文）：

| 日志 | SHA256 |
|---|---|
| `/tmp/repeatfin-focused-final.log` | `a50faae62a9fe0122476bdd2f225474d508d4c27c03243641a76a73e3d278cc2` |
| `/tmp/repeatfin-acceptance-final.log` | `59a6d1b5668f9124faea3f3e0d38cf66e036ce02bd4ea45af0f6e13b48eeff98` |
| `/tmp/repeatfin-test-all.log` | `5e9a49f7f1501591f220829cd75203afeebbcfda23d006ca7a1019c65241823f` |

通过验证的生产文件 SHA256：

```text
0288d15470b8295d47930895f44cb20dc443263f433167b6f4cd055949894e03  backend/app/services/deep_agent_tool_runtime_service.py
599f14504bfef267baba35d48def8b4c179d644cd37d75a47c80a6af60b53058  backend/app/services/structured_table_result_service.py
29105e4e59c639906bea452ffcbf9738526ea9e919a07424b6a4a6c5ae4ddee4  backend/app/services/tool_loop_budget.py
```

## Now / Later / Not needed

Now：本地通用收尾修复与要求的离线检查；只读故障审计和上述小规模传输诊断。

Later：经独立授权合并/部署后，使用原失败样本做小规模 Studio 验证；若必须进一步定因历史 400，需要供应商对应请求的原始错误记录，或在再次复现时获取不含患者文本的原因分类。当前不存在这些历史证据。

Not needed：PPI 特判、放宽引用合同、提高预算、扩展批量临床评测、改全局模型/重试策略、基础设施变更。离线通过不等于真实模型恢复或临床达标。
