# S3 大病历预算与报告收尾修复

结论：**READY**。平台离线验收与冻结版根目录全量测试均通过，零失败、零错误；可交由 Claude 部署后进行真实 s1/s4 复跑。

工作树：`yxdp2-wt-s3budget`；分支：`fix/s3-record-budget-report`；基线：`4a8b302d6a36f115288e4cbb1137b9af3fe558ce`。
本次直接修复现有 `deep_agent/tool_runtime_v1 + skill_loop_v1`，不改 skill 内容、发布资产或接线。用户已明确授权实现；没有创建新 skill 或新执行轨。

## 完成条件与证据

目标：大材料包不能挤掉同一循环的补读空间；收尾格式失败不能交付空白；已交付、真实原文的引用底线不变；旧版本路径不变。以离线预算回放、格式/引用回归、平台验收和根目录全量测试作为本次交付条件。真实模型复跑由 Claude 部署后执行。

只读核查业务库，每次连接先 `SET default_transaction_read_only=on`、提交后确认只读，再查询。没有调用业务执行器、写业务库或真实模型。

版本 `f0f88c90-baaa-42c7-84ad-582da74d57c4` 的冻结配置确认：`max_prompt_tokens=48000`、`max_outer_model_attempts=5`、`max_model_attempts_total=12`、`max_total_prompt_tokens=360000`。宿主默认输入上限 60000，被材料计划取最小值压为 48000。

| 历史运行 | 首轮实际输入 | 收尾实际输入/输出 | 收尾上限/结束原因 | 宿主停止原因 |
|---|---:|---:|---|---|
| s1 `9bce3982-1ca1-4a21-a1c2-9587eb92fae7` | 41608 | 44126 / 6270 | 16384 / stop | input_cap |
| s4 `ea97d172-ec0c-4a2f-b693-46171185b2ce` | 29642 | 38015 / 3486 | 16384 / stop | model_attempt_cap |

上述实际 token 来自 `llm_call_audit`，不同于宿主按字符估算的预算。s1 trace 的收尾估算值为 47716；去掉工具 schema 的收尾请求尚能发出，含 schema 的下一轮请求已经超限。

默认包占用的证据：s1 首次请求已经有 41608 个实际输入 token；`material_model_delivery` 的 35 次原文区间交付只涉及 19 个唯一 source_ref，对应原文计重复为 22955 字符、按 source_ref 去重为 5703 字符。包中存在重复交付同一原文。历史没有保存完整请求或默认包 JSON，不能精确拆分默认包、提示和 schema 各自的 token；本次增加默认包字符数和首轮输入估算 trace。

工具原本已有字符分页：搜索和原文单次各不超过 8000 字符，并不是返回 100 条就必然全量塞入。本次数据库审计中，s1 的搜索后输入增量仅 669 token，读页后增量 1849 token；主要根因是初始请求太满、历史重复发送，以及 s4 使用旧流程的五次调用额度。

两次最终响应均非空、`finish_reason=stop`，不是长度截断。严格 JSON 解析在 char 0 拒绝非 JSON 首字符，随后整次失败。原文未保存，无法再确定到底是围栏、前置说明还是其他包装；不能把猜测写成已证实根因。

## 修复

1. **输入上限仍为 48000。** 默认包预留 `min(12000, max_input/4)` 给补读；选择材料同时遵守宿主和计划的实际最小输入上限。被舍去对象仍留在冻结目录、覆盖台账里。
2. **搜索分页收紧，仅作用于 S3。** 默认/实际每页最多 20 条、最多 4000 字符；即使模型传 100 条也按 20 条分页，返回 `next_cursor/has_more`。保持筛选可继续读取全部结果。原文仍按既有 8000 字符分页，保留 continuation 和绝对区间。补全 `prepare_record_materials` 缺失的输出预算项，避免目录翻页直接 KeyError。
3. **只压缩已经实际交付的材料。** 输入达到上限的 80% 时压缩历史；收尾前也压缩。较长原文保留精确前 400 字、source_ref、原始范围、长度和文本哈希，明确提示关键内容不在片段时须补读。导航 snippet 保留 160 字及位置。没有模型总结、没有新证据；尚未发给模型的工具结果保持原样。宿主仍用完整原始 receipt 核验引用，压缩不能激活未交付来源。
4. **S3 的同一循环有足够调用次数。** 旧的外层五次额度调整为至少八次，但不超过 `max_model_attempts_total`；当前配置为七次正常调用加一次保留收尾。时间、累计输入上限不变。原因是 S3 的导航、翻页和补读均消耗同一个外层调用，不能继续套用旧的规划/报告分阶段额度。
5. **收尾可诊断。** 保存模型原文前 12000 字、完整长度/哈希、是否 trace 截断、max_tokens、finish_reason、usage。真实 transport 在去 think 前保存原文，仅 S3 开启；正常报告和强制收尾均有记录。trace 截断不截断解析输入。
6. **接受唯一完整 JSON 对象的包装。** 可去围栏、前后说明、完整前置 think 块，记录 warning。不开启键值、引号、逗号或括号修补；重复键、多个对象、未闭合外层 JSON/think 块仍拒绝，不能从截断报告内部捞一个对象冒充完整报告。原有字段、身份、来源和实际交付校验继续执行。
7. **格式失败交付需人工报告。** 丢弃不合格模型草稿，facts/issues 为空，gaps 明确报告格式不合格、检查未完成；每个冻结药行记 not_checked，保留全部材料覆盖。收尾为空/截断也走此出口；正常报告截断先保留一次无工具收尾机会。通用平台出口给 `status=success`（交付完成）、`verification_status=needs_manual`，不把它标成临床检查完成。原始格式拒绝保留审计。
8. **身份/证据错误继续阻断。** 假来源、未实际交付来源、跨就诊、跨版本及权限/取消错误不会被格式降级分支吞掉。没有 `record_reading_contract=skill_loop_v1` 的版本沿原执行路径和严格解析行为。

## 离线验证

新增 `tests.unit.test_s3_record_budget_report`，登记到 `scripts/acceptance/offline_manifest.json`。11 项全部通过：围栏/说明/think 包装、空输出、截断、重复键/多对象、假/未交付引用与身份拒绝、搜索全量可翻页、默认包预留、已交付历史压缩、真实六块/194 对象预算回放、实际宿主七轮补读与四类收尾、正常截断只重试一次、去 think 前原文及 trace 长度。

回放 fixture 仅保存真实 s1 trace 的结构、计数和预算元数据，正文与位置标识均为合成数据，不将真实病历提交到仓库。原始文件 `.codex-out/s3-s1-trace.json` 保持未改动。

六块/194 对象回放结果：

- 旧方式默认包＋搜索＋读页：估算 52905 token，触发 input_cap。
- 修复后七轮输入估算：34934、30649、33427、36205、34124、36902、35799；最大 36902。
- 收尾：35661 token；没有收尾失败或超限。
- 最终覆盖仍保留 194 个对象，合成压力样例为 delivered=30 / pending=164；这是补读机制和缺口保留的验证，不能解读成真实病历覆盖提高或临床审核完成。

平台验收：**332 项，失败 0、错误 0、跳过 0**。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/s3budget_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

根目录全量：**13068 项，失败 0、错误 0、跳过 114；HMAC proxy 3 项通过；脚本退出码 0**。使用另一份新建隔离库 `s3budget_final_full_test`。环境条件跳过的集成 smoke 没有计为已验证；本次平台离线验收自身没有跳过项。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/s3budget_final_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/test-all.sh
```

日志：`/tmp/s3budget-new-tests-final.log`、`/tmp/s3budget-acceptance-frozen.log`、`/tmp/s3budget-test-all-final.log`。
新增回归耗时 1.026 秒；平台验收 40.588 秒；冻结版根目录全量 597.996 秒（后端），HMAC proxy 0.11 秒。`git diff --check` 通过；分支/HEAD 保持上述基线，没有暂存或提交。
计数回放：`.codex-out/s3budget-replay-metrics.json`；只读大小核查：`.codex-out/s3budget-live-size-evidence.json`。

## 交付边界

Now：上述 S3 运行时修复、离线验收、全量检查。
Later：Claude 部署后用原 s1/s4 真实模型复跑，核对新增原文 trace、工具轮数、实际 token、coverage 和需人工状态。临床覆盖或速度提升没有通过本次离线检查获得证明。
Not needed：提高输入上限、新模型策略、新基础设施、额外 agent/新执行轨、改旧版本、改业务库。

没有读取/打印 `.env`，没有选择或配置禁用模型，没有重启服务，没有 commit/push。
