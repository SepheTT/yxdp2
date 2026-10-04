# PPI result contract 修复报告

结论：本次实现共享 shape、无正文拒绝诊断和任务级关闭 thinking。历史 run 的精确拒绝规则尚未闭环：数据库仅保留 judge 的 400 字符预览，没有完整原始响应；不能把补齐的合成尾部冒充历史输出。当前判定 **NOT READY**，原因是原始失败重放证据缺失。

## 目标与范围

- Worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix2`；branch：`fix/ppi-result-contract`。
- HEAD 与本轮 origin/main 基线均为 `a3fd6160c048d5340a6d03730b264e36563bde33`。
- 完成条件：精确重放历史响应并确认拒绝原因；模型提示与宿主校验同源；拒绝时账本及 trace 保存规则码与路径、无患者正文；PPI task 固定非 thinking；完整后端套件与基线相比无新增回归。
- 本次不改临床判定权限、知识来源、运行时主轨、已发布版本或数据库数据；不修改 `.env`，不调用真实模型，不 commit/push。
- 不创建或接线 skill；修复的是现有受控 workflow 的宿主协议及请求策略，因此没有安装、发布或迁移 skill/package。

## 历史运行现场证据

生产库连接全部使用 `options='-c default_transaction_read_only=on'`。

| 项目 | 现场事实 |
|---|---|
| Run | `cf290b88-7f94-49ce-bbae-1945f776e2f6` |
| Version | `884126de-334e-4bdb-9776-7eee3c225e3a`（已核对 general_runs.skill_version_id） |
| 父运行 | `success`；逐项账本为 `failed`，不代表处方初评成功 |
| Result 节点 | `workflow_table_result_invalid`，原错误说明仅“处方初评协议不可用” |
| Attempt / 模型调用 | attempt=1、logical_calls=1、http_attempts=1 |
| Tokens | prompt=6929、completion=3186 |
| 时间 | item duration=47209ms，model duration=46674ms；audit elapsed=46659ms |
| 模型 | `qwen3.8-27b` |
| 审计检索方式 | `source_kind='general_run' AND source_id=<run>`；该审计的 `run_id` 为 NULL，不能只按 run_id 检索 |
| 原始响应长度 | 审计 `raw_content_length=6947`；没有在审计表保存这 6947 字符正文 |
| finish_reason | `stop` |
| thinking | `qwen36_thinking_mode=disabled`、source=`system_settings`、top-level `enable_thinking=false` |
| reasoning | `reasoning_present=false`、`reasoning_length=0` |

已读取 `general_runs.workflow_trace_json`、`trace_json` 及该 run 的全部 18 条 `general_run_events`。两份 trace 的 judge `output_preview` 与 `outputs_summary.object.preview` 都只有 **400 字符**；judge 没有 `resume_outputs`。Studio 当前仅对顶层节点保存完整 resume snapshot；iteration 内 judge 因 owner 非空不保存。事件仅存节点状态及错误码，没有完整模型响应。逐项账本 `result_json=NULL`、`safe_reason=NULL`，attempt 历史仅有笼统错误码和费用。

现场 trace 副本在 `/private/tmp/ppi-workflow_trace_json.json`、`ppi-trace_json.json`、`ppi-events.json`；合成处方输入在 `/private/tmp/ppi-prescription.json`。代码 fixture `backend/tests/fixtures/ppi_result_contract_preview.json` 只保存已证实合成的预览和处方材料，并显式标明尾部缺失。

## 能确认与不能确认的拒绝原因

实际链路：`exec_llm` 解析外层对象 → 只校验浅层 `item_key/checks_json` → `exec_table_review_result` 解码 `checks_json` → `validate_table_review_result` 校验协议和引用 → 原 catch 将所有 ValueError/TypeError/KeyError 转为同一个节点错误，未记录底层规则。

预览可见的首项 `check_key=indication`、`issue_type=indication`、`assessability=checked`、`verdict=合理`、reason、recommendation 和 medication_ids 符合现有结构约定。可见理由为“诊断为胃食管反流病，奥美拉唑为PPI类药物，适用于该诊断的治疗。”。

预览里的 `\"` 是对象被序列化成 trace 字符串时的正常 JSON 转义，不证明模型重复转义。曾短暂提出 JSON 转义错误假设，核对字符与 `_summary_text` 后撤回；没有据此添加任何解析修复。

对原始 **可见字段** 解码，再显式补入合成的空 `fact_refs/basis` 尾部，交给真实 contract：协议可用、执行状态 succeeded，因证据缺失及其余维度漏项降为需人工。这个测试只能排除可见首项字段的协议错误，不能定位缺失尾部中的错误，更不能验证原始完整输出。

原校验可能技术拒绝的范围包括：外层额外/缺少字段或 item_key 不符；checks 非数组或超过20；check 非对象、额外/缺少字段；check_key 不在清单或重复；issue_type 不等于 check_key；assessability/verdict 枚举错误；reason/recommendation 非字符串或超过4000；引用/药品列表非数组或超过100；medication_id 非字符串；gap_reason 非字符串（包括 null）；conflict 非布尔。引用原文不匹配、未交付依据、漏维度等通常是降为需人工，不是这个技术错误。

**无法在现有证据下指出历史输出具体触犯哪一条。** 已请求完整响应所在路径；在获得它前，不能断言模型遵从提示，不能断言模型犯了哪种错误，也不承诺该历史输入下一次会成功。

## 已实现的最小修复

1. `table_review_result_contract.py` 提供同一 `model_result_schema()`，供模型提示和语法校验消费；共享外层 RESULT_SCHEMA。字段白名单、必填项、枚举、类型和长度/数量上限由 schema 描述。引用 claim shape 同源，但仍由原证据绑定路径降级，不将无依据输出改成通过。
2. `exec_llm` 仅在受控表格 item 中追加该宿主契约。原固定 asset 的浅层 schema 与定义保持相同，既有精确 qualified_definition/hash 仍有效，避免必须改写 DB 中冻结版本。补充明确 checked 的合理结论也须依据、逐药/逐维度事实绑定、疗程输入引用、not_applicable 边界。
3. `TableReviewProtocolError.diagnostics` 只含 `{code,path}`。JSON 解析失败写 `checks_json_invalid`；schema 失败写 type/enum/required/additionalProperties/maxLength/maxItems；身份、重复 key、issue_type 不同分别写固定码。最多64条语法诊断；路径只含 schema 已知字段和数组下标，不包含未知模型键名、枚举实际值、quote、reason 或异常 message。
4. 诊断从 executor → NodeFailure → failed node trace 和 finished event → table item 的 `attempts_json[-1].rejection_diagnostics`。沿用现有账本，无 DB schema migration。成功后续 attempt 不继承旧拒绝诊断；旧 attempt 的诊断和费用继续保留。两种失败入口（返回 failure / 抛 NodeFailure）均有 PG 测试。
5. `get_effective_qwen36_thinking_mode(task_name='ppi_table_review_v1')` 在全局开关及缓存前固定返回 `disabled/ppi_table_review_required`。复用病历路径相同的共享 request options：Qwen3.6 注入 chat_template_kwargs，Qwen3.8 注入 top-level enable_thinking=false。本次运行本就关闭 thinking，这项改动防止后续全局设置漂移，不是对47秒耗时的已证实修复。
6. **没有添加 repair call、隐藏重试或确定性内容“修复”**。没有完整失败输出，无法证明任何 repair 的必要性和安全性；现有一次模型调用设计不变。新增 schema 提示会增加输入字符，未真实测量 token/延迟，不能承诺提速。

## 测试

初始新增诊断测试在修改生产文件前执行，因缺少 schema/diagnostics/task policy 出现预期失败；合成 fixtures 的既有 contract 测试仍通过。最终定向执行 111 项、全部通过（`/private/tmp/ppi-contract-targeted.log`）。覆盖：

- 已保存历史预览的可见字段（明确用合成尾部补齐）及正常 checks_json serialization；无“转义修复”。
- 错误枚举、类型、额外字段、缺必填字段、重复 check_key、issue_type 不同、null gap_reason、非法 JSON，诊断只存固定码及字段路径。
- 不交付/伪造来源、跨 run/item、原文不匹配、疗程输入、同处方全部药品等既有安全边界。
- runtime trace/event，PG attempt 账本持久化，继续后新 attempt 无旧诊断；模型每项一次调用。
- 模型收到共享 schema，asset 未被改写仍 qualified；thinking resolver 与 Qwen3.6/3.8 请求传输。
- 原有 S1/S2、S3/S4、S5、Studio preview 及 thinking settings 测试。

完整套件从各自 `backend/` 顺序执行；同一个 Python 虚拟环境（worktree 的 `.venv` 为主 checkout 的链接），同一个显式 TEST_PG_DSN。基线是独立本地 Git clone 的 detached origin/main 副本，未切换用户分支；未删除或清理用户文件。完整运行期间生产及测试源码 hash 无变化。

| 代码 | tests | failures | errors | skipped | 秒 |
|---|---:|---:|---:|---:|---:|
| origin/main a3fd6160c | 11667 | 90 | 272 | 66 | 337.401 |
| 本次修复分支 | 11679 | 90 | 272 | 66 | 337.439 |

失败事件均为362：新增失败0、消失失败0；归一化 checkout 与同一虚拟环境 Python 路径后，失败终端原因变化0。6条原始终端字符串差异只来自路径；1条集合差异只来自相同元素的显示顺序。12条新增测试全部通过、移除测试0。**全套仍失败，不得表述为全套通过。** 机器可读名单与差异见 [fullsuite-comparison](ppi-result-contract.fullsuite-comparison.json)。

执行命令（两侧只有绝对 PYTHONPATH、Python 入口路径和隔离报告目录不同）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-contract-fixed-isolation \
PYTHONPATH="$PWD" PYTHONPYCACHEPREFIX=/private/tmp/ppi-contract-pycache \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

完整日志：`/private/tmp/ppi-contract-main-suite.log`、`/private/tmp/ppi-contract-fixed-suite.log`。测试 bootstrap 禁止非 loopback 网络、禁用真实模型、隔离 Redis/storage；两份 PG 连接审计仅出现 `pharmacy_review_ppi_test`。原生产库读取在独立只读连接中进行。`git diff --check` 通过。

## Now / Later / Not needed

- Now：共享协议、无正文 diagnostics、任务级关闭 thinking 和完整套件对比已完成。
- Later（当前阻塞）：获得该合成运行完整 checks_json/响应后原样重放，决定是否需要针对实际失败的最小修复。不得把当前结构修复当成历史失败根因已闭环。
- Not needed：追加模型调用、修改临床规则、换模型/知识库、扩大 benchmark、保存完整患者响应到通用 trace、迁移或重新发布 skill。

最终判定：**NOT READY**（历史完整输出缺失，精确拒绝规则与原始失败重放未完成；完整套件无新增回归，但保留362个基线失败事件）。
