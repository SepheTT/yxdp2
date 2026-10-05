# L7 material blocks 与共享 KB 交付限额调整

日期：2026-10-05。分支 `fix/limits-l7-kb`，启动时冻结基线 `origin/main = 32f9c4f35a47287cf1e993d4a7ebce48335343e2`。未提交、未调用真实模型、未改 `.env`、模型路由、重试次数或证据门。起始用户未跟踪的 `tasks/platform-capability/limits/` 原有文件保持不变。

目标：减少实测输入/累计预算导致的原文丢失，避免报告 8192 token 截断，并让 KB 引用的可用范围精确等于实际交付原文。完成条件是定向测试通过、全量逐 test id 对照新增失败为 0，以及离线合成回放体重原文进入交付或有具名缺口；真实临床效果由后续真实运行验证。

## 改动与依据

| 路径 / 项目 | 原值 → 新值 | 为什么 |
|---|---|---|
| `material_blocks/run_budget.py` 单次估算输入 | 30000 → 48000 token | 用户 qwen3.8-27b 探针在实际 56643 token 正确、113242 错误；48000 估算约 41k 实际，保留余量。估算器仍为 `ceil(JSON字符数×0.5)+512`，不降低估算安全系数。 |
| 累计输入 | 120000 → 360000 token | 审计 24/113 命中累计保护；覆盖多轮材料、QA、纠错及既有重试，次数上限保持。 |
| 总运行 / 停止补充 | 300/240 → 900/720 秒 | 输出实测 9133 token 完整正确耗时 111 秒，16k 输出约 205 秒再加 prefill；为多次既有调用留余量。 |
| `deep_agent_tool_runtime_service.py` 病历报告输出 | 8192 → 16384 token | 351 次调用有 3 次 length；只在绑定病历的运行取 `max(版本配置,16384)`。 |
| `general_task_service.py` 病历 HTTP 请求 | 通用配置（默认90秒） → `max(配置,360)` | 16k 输出 + prefill 的单次兜底。每个 transport attempt 仍限制为运行剩余时间，连接等待仍 ≤10 秒。通用非病历请求不变。 |
| `chat.py` 已绑定病历运行的空闲恢复 | 默认300秒 → 至少900秒 | 避免 Chat 恢复机制先把合法长病历运行标成失败；以 `encounter_run_bindings` 宿主绑定判定。非病历运行保持原策略。 |
| `material_blocks/runtime.py` 首轮及后续重装 | 先删全部非用药材料 → 先删可选项 | 每种基础信息保留首项；作者声明 terms/profile/focus 的重点检验有 `required_fact_ids`。重复基础项、可选块、附件扩展、非必需药品元数据先删，再动必需事实及药品原文。删掉必需事实时保存字段名、fact_id、原因，移除相应原文范围；无法交付的药品原文仍有既有 `record_evidence_missing`。 |
| `material_blocks/assembly.py` 块内缺口 | 笼统 pending → 必需字段具名缺口 | 不可装入或没有 record_refs 的必需事实，记录 `required_fact_not_delivered`；重复同字段遗漏合并计数。最终报告增加“必需事实未交付：字段名”。导航 ID 不会激活事实或可引用原文。 |
| 共享 `kb_delivery.py` / `search_skill_kb_tool.py` | 命中静默500/800字 → 原段落，最多4000字原文 | 只有一个共享逐 chunk 紧急保护值。超过时显示 `（已截断）`，携带 `truncated/original_chars/delivered_start/delivered_end`。top_k、visible 数量和搜索次数不变。 |
| Receipt 与 Evidence Token | receipt 可接收未交付完整 hit；excerpt 最多600字 → 仅交付原文前缀，最多4000字 | 宿主 doc/chunk/version/scope/hash 原样保留，检索 hit 不被改写；只在传给 minter 的副本中把 text/chunk_text 换成交付前缀。标记文字和尾文都不进入可引用 excerpt/token。 |
| L7 topic_search | 下游再次截500字 → 保留共享交付文本和范围元数据 | `DeliverySet.kb_content` 只登记实际原文；引用审计继续比较 receipt 与交付共同范围。知识块容量6000→42000，可容纳既有最多3查询×3命中×4000字及封装。显式较小块预算仍生效并写缺口。 |
| PPI / V2 retrieval | 下游 excerpt 再截600字 → 保留实际交付原文 | 12个既有命中不扩张；跨段落封装12000→60000字，容纳12×4000与 JSON 元数据。PPI 渲染截断段有独立 `delivery_notice`，binding/quote 仍只检查原文 excerpt。 |

取消 L7 首轮按“每主题1200 token、每命中500字”预留未知 KB 内容的固定扣额。现在报告轮按**真实已返回** KB 包重新准入和裁剪，必需事实优先规则在每轮相同；避免先为猜测长度删除病历原文。没有增加补充轮或请求重试。

## 核实过的预算与超时链

| 层 | 当前值 / 行为 | 是否会提前结束整个 L7 |
|---|---|---|
| RunBudget | 输入48000、累计360000、outer attempts5、total attempts12、QA attempts6 | 输入/次数仍是防失控准入保护；无法准入公开缺口。 |
| 补充 / KB | 2轮、4调用、每轮2；QA1、KB总3；720秒停止新增补充 | 保持次数；停止补充可转最终报告，不是900秒总截止。 |
| Prefetch | 45秒、128包、准备字符1000000 | 只约束预取，未放宽；不是外层900秒截止。 |
| 报告 HTTP | 至少360秒；`min(请求超时,RunBudget.remaining())`；connect≤10秒 | 单次保护与总预算配合；format repair、schema fallback 沿用同一16384输出参数和 transport。 |
| KB检索gateway | 单查询默认deadline=3.5秒；Default Agent双层路径另有8秒上限 | 单查询失败/降级，不是L7外层总截止；保留并公开检索失败。 |
| nested QA HTTP (`llm/client.py`) | 原通用配置（默认90秒），同时≤运行剩余时间 | 单个 QA 请求，不是外层任务时限；保持。 |
| QA 自身 engine (`patient_record_qa_service.py`) | 300秒；tool catalog QA timeout_ms=360000，其他病历工具30000 | 独立补充操作预算，不覆盖整个 material blocks 运行；保持。 |
| General task | ThreadPoolExecutor / `asyncio.to_thread`，无更短 total wait_for | 无900秒之前的外层总截止。 |
| 普通 worker / scheduled worker | job_timeout=1800秒 | General task 普通交互运行不走这些 arq jobs；scheduled 分支1800>900。M4 patient_record_worker 的预算不是 L7 报告路径。 |
| Sandbox | 通用120秒或版本 timeout_override | material blocks 是宿主 Python 分支；LazySandbox 未启动时不建立 sandbox，也不对这段宿主调用计时。未改全局 sandbox 策略。 |
| 通用 execution budget | shadow resolution | 病历报告走独立 run_record_agent，不进入通用工具模型循环的限制。 |
| Chat | keepalive + 等待 future.done；heartbeat15秒；病历空闲恢复≥900 | 已修正原300秒空闲恢复；没有额外300/600秒 total wait。 |
| Skill run SSE | StreamingResponse；deep_agent 在 `asyncio.to_thread` 中执行 | 未发现宿主 SSE 总时长硬截止。 |
| 前端 UnifiedSkillRunPage | 非终态每2500ms继续轮询；失败4000ms后再查；fetch 无总等待截止 | 不因运行超过300/600秒终止轮询。 |
| General janitor | 默认2小时、活动检查 | >900；保持。 |
| 版本 / registry 输出 | L7 caller 最终 `max(llm_config.max_tokens,16384)`；HTTP resolver 不下压 max_tokens | 未发现 registry 或版本输出参数压回8192；修复轮复制同一参数。V2 registry/PPI 的8192是另外的模型调用路径，未改。 |

**Git基线：** 验证期间共享 `origin/main` 前进到 `e5bf1fe8beae103902a74be5a2095b5920d911f6`，本分支HEAD仍是上述冻结SHA。导出所有tracked blob与冻结SHA逐一核对，无漂移或缺失；本工作树被测代码/测试hash也保持。未自动rebase、合并或扩大到他人的改动，最新main的集成资格不由本报告证明。

**版本语义：** `validate_plan` 仍接受显式更低限额，并将其与平台 LIMITS 合并；不可变旧版本若保存了30000/120000/300/240，仍使用这些显式值。仓库开发包 `tasks/patient-record-platform/skills/inpatient-medication-review/skill.pkg.json` 确有这组旧值。本任务不改 Skill 包、数据库版本或部署状态；新默认生效需不带这些旧值的计划/新版本。离线回放明确清除副本里的 limits 来检验新平台默认，原包不改。

## 引用正确性核实

- 共享检索先选择既有 visible hits，再渲染；receipt minter 接收宿主身份与交付原文副本。检索来源的 full evidence hash 保持，不能把截断前缀 hash 冒充 chunk 身份 hash。
- Receipt 的4000字存储仍做既有空白归一；原始交付先裁前4000字，归一不会扩大范围。Evidence Token 保存该原文前缀。`parent_context` 仍是最多800字的导航上下文，明确不可作为证据，不进入这些 excerpt/token。
- PPI `render_guideline_passages → bind_guideline_delivery` 要求本运行、registry、文档白名单、canonical parse/projection/page 身份有效，且交付文本在 receipt 内；最终 judge 再检查段落 JSON 实际出现在 prompt 后绑定。basis.quote 必须在本项实际绑定的 delivered_text 中；第800字以后的已交付 quote 可通过，第4000字以后的未交付 quote 与“（已截断）”均降为需人工。
- L7 只激活实际模型收到的材料及补充；原文引用通过 DeliverySet 的绝对范围校验。KB basis 取 receipt 和实际交付文本的共同范围。数字审计仅对这一范围进行匹配：已交付29mg是 matched/verified；尾文97mg为 unreferenced_mentions/partial。保持原有“prose未核实标partial”的语义，没有把它改成整运行失败，也没有将 source_verified 等同于所有分析均verified。

## 验证

最终专用库全量逐test id对照：**新增失败0**。两边都不是全绿，未把既有失败隐去。

| 代码 | tests | failures | errors | skipped | 耗时 |
|---|---:|---:|---:|---:|---:|
| 冻结基线32f9c4f3的干净导出 | 11884 | 91 | 295 | 66 | 358.490秒 |
| 本worktree最终代码 | 11893 | 90 | 294 | 66 | 356.100秒 |

逐ID比较含setUpClass/import失败；基线367个唯一失败test/class id，修改版365个，新增0。新增9个回归test全通过；3个旧测试因新的语义而重命名。另有2个既有失败在本轮通过，不将其宣称为本次修复成果。

从各自的 `backend/` 目录串行运行（主仓库venv只是解释器，应用导入来自各自工作树）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7kb_limits_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-l7kb \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

`-v` 用于逐test id对照；没有改用主仓库代码。日志 `/tmp/l7kb-isolated-main-tests.log`、`/tmp/l7kb-isolated-after-tests.log`；完整ID对照 `/tmp/l7kb-isolated-comparison.json`，摘要 `/tmp/l7kb-isolated-comparison-summary.json`。导出完整性 `/tmp/l7kb-baseline-export-integrity.json`、被测文件SHA256 `/tmp/l7kb-tested-hashes.json` 均核对无漂移；`git diff --check` 通过。修改版首个全量尝试因最终具名缺口补全而中断，不作为验证结果。

默认测试库的一组完整对照：基线11884 tests，91 failures/304 errors/66 skipped；修改版11883 tests，95 failures/296 errors/66 skipped。按唯一 test/class id 有7个新增失败：5个旧边界断言（601字符视为非法、receipt必须截600、模板30001越界、基础块必须先删、PPI第500字后不得交付）已更新为新边界；其余2个明确是PostgreSQL DeadlockDetected（DualSkillSchema setUpClass与LibraryLifecycle归档）。原始日志与逐ID比较保留在 `/tmp/l7kb-{main,after-final}-tests.log`、`/tmp/l7kb-default-comparison.json`。这些失败不能直接称为本次功能回归通过。

为排除共享库干扰，使用新建的 `pharmacy_review_l7kb_limits_test` 测试数据库，基线与修改版串行重新执行完整discover；没有改生产数据库。测试启动器不能捕获不存在数据库的初始连接错误，专用库由标准CREATE DATABASE预先建立，之后仍使用原测试启动器。

- 新回归先在未修复代码上运行：4个test，5个失败断言（包括子场景），复现体重被先删、未交付不具名以及共享KB截断。
- 最终定向：256 tests，全部通过，日志 `/tmp/l7kb-focused-final-tests.log`。覆盖新增9项测试、既有material blocks、搜索builder、PPI S1–S4、receipt、Chat及Evidence Token。
- 更新上述5个旧断言后，相关4个模块71 tests全部通过，日志 `/tmp/l7kb-updated-tests.log`。与原256项定向组无重叠，共327项执行通过。
- 请求 mock 验证16384确实送到HTTP JSON；默认请求read timeout=360，运行剩余20秒时read timeout=20；次数上限和累计计数继续有效。未调用真实模型。
- 合成压力回放：同一12项材料，origin/main 输入上限30000时删除4项、体重事实及原文均未交付；修改版48000时删除0项，体重及药品原文均实际激活，输入估算37538。同样小预算下的确定性测试也保证先删可选材料，证明不是只靠增大数值。
- 现有 `tests/support/material_blocks_replay.py` 对 s1/s4/s5 冻结快照离线回放：分别20/8/12项用药材料，前后均删除0项，无 first_input_budget。三个快照只含 medication_order 投影，没有 basic_info；因此体重仍为具名 field_not_found。这组录制材料不能证明真实病历体重恢复，不作临床验收证据。
- 回放脚本/只含数量与布尔的结果：`/tmp/l7kb-pressure-replay.py`、`/tmp/l7kb-pressure-{main,after}.json`、`/tmp/l7kb-replay.py`、`/tmp/l7kb-replay-{main,after}.json`。不把病例原文写入报告或任务目录。

## 风险与边界

Now：交付放宽、必需事实优先、具名缺口、交付引用范围以及离线回归。

Later：Claude 使用实际模型检查完成度、临床质量与新增较长KB输入的效果；保存新显式预算版本并部署。可靠输入56k是用户单次合成探针的正确点，不是所有临床输入的质量保证。16384输出也不是承诺所有调用都会完整成功。

Not needed：扩大top_k/visible次数、改重试或模型路由、取消证据门、自动迁移旧版本、增加基础设施或大规模benchmark。

输入、token、时长仍是防失控兜底。增加预算会提高单次/累计成本和尾部等待；输入准入可能仍裁剪必需材料，但必须公开具名缺口。httpx timeout 是 transport 等待限制，RunBudget 总时间在准入边界检查，不是可强杀线程的精确墙钟计时器；未引入新线程终止机制。保留旧版本较低预算和较小块配置的可审计语义。

READY
