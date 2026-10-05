# PPI JSON 输出恢复交付报告

## 目标与完成条件

固定目标：完整的 PPI 判断不能仅因字符串引号、换行或其他可修复 JSON 标点问题而让整张处方失败。先宿主修复；仍有 JSON 语法错误时，仅重问一次格式，不重新判断；理由展示去掉明确的模型自言自语，证据与判定规则保持原有语义。

完成条件：failed-item41 原输出离线解析成功且检查键、判定、事实、证据未改变；仓库只保留脱敏结构样例；合成测试覆盖修复、清理、一次重问及终止路径；本分支 backend 全量 0 failures / 0 errors；专用测试库与 pycache 清理；不提交。

工作位置：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson`，分支 `fix/ppi-json-recovery`。开始时 HEAD 与 origin/main 均为 `38a2d8eb10f4a9ce554108aa73d86ca3e7c2522a`；开始时仅已有 `.codex-out/` 未跟踪资料。

## 已核实的因果链

run 11、序号 41 的保存响应仅在本 worktree 内存中读取。长度 7532 字符，`truncated=false`，completion 2876 tokens。严格 JSON 解析复现 `Expecting ',' delimiter`，位置 2528。除内部未转义双引号外，同一理由还含未转义换行。

实际路径：`general_workflow_v2_executors.exec_llm → _parse_llm_output → _loads_json_object`。旧路径仅去代码围栏后直接 `json.loads`，语法错误立即成为 `workflow_llm_output_invalid`。`material_blocks/report_json.repair` 已有严格解析、逗号补全与引号修复，但字符插入预算无法处理长段污染理由。格式恢复应发生在内容/证据校验之前，而理由清理应发生在这些判定全部结束之后。

保存文本中实际有 9 个显式 `check_key`，不是 13 个。该计数与用户描述的整体 13 维度口径有差异；本任务未访问患者原始处方或生产库，不能据此证明原项的临床覆盖完整。原输出回放验证保存的全部 9 个键均保留；另用完整 13 维度合成模型验证宿主恢复不会吞检查字段。既有宿主不适用补齐、缺失检查处理与证据规则不变。

## 改动与原因

| 文件 | 改动与当前必要性 |
| --- | --- |
| `backend/app/services/material_blocks/report_json.py` | 复用原修复器，增加一次字符串/结构标点扫描：转义值内部双引号和控制字符、去完整围栏、去字符串外尾逗号、将结构位置的弯引号/全角引号转成 ASCII 引号。合法 JSON 优先直接解析。正文中的中文引号、正常转义与药物文字保持原样。保留原逗号修复后备路径。新增可选审计与 `unwrap=False`，避免 PPI 的单检查数组被误当单对象。 |
| `backend/app/services/general_workflow_v2_executors.py` | object 解析使用共用修复器，PPI 旧 `checks_json` 内层语法也先修复。仅无法修复的 JSONDecodeError 触发一次格式重问，附原输出与错误路径、位置、行列。沿用同一个模型绑定、温度与 max_tokens。普通工作流不会因此获得额外模型调用。 |
| `backend/app/services/ppi_reason_cleanup.py` | 单独集中展示清理，避免把英文语言本身当错误。只处理 `reason/recommendation`，不处理 `basis.quote`、判定或引用绑定。输出检查与处方级 `reason_cleaned=true`。 |
| `backend/app/services/table_review_result_contract.py`、`ppi_io_control.py` | 清理统一放在事实、证据、机构规则与最终判定聚合之后，旧内容与 v6 均生效。原有文本软截断移至清理后，避免一长段模型自言自语提前截掉后续中文说明。 |
| `backend/app/services/table_review_service.py`、`general_workflow_v2_runtime.py` | 调用、HTTP 次数、已知 token 与模型时长改为累计；否则重问会覆盖第一次费用，错误地继续显示一次调用。未知 usage 仍显示未知，不虚构数字。 |
| `backend/app/services/workflow_v2_iteration_store.py` | 原 `model_response` 不再被第二次格式响应覆盖；后者单独保存在同一次处方 attempt 的 `format_repair_response`。两个原响应都不进入公开处方投影、checkpoint 或 trace。没有表结构迁移。 |
| `backend/app/services/material_blocks/l7_report.py` | L7 继续调用同一个修复器，并为这条直接修复路径补充不含正文的语法修复审计。未接入新的 L7 模型重问或理由清理政策。 |

成功宿主修复记录 `json_repaired=true`、`repair_actions`。格式重问记录 `format_reasked=true`、`original_parse_error`，同时进入节点 trace 与处方 cost 的 `output_recovery`，包括重问后仍失败的情况。诊断只有固定消息、位置、长度、字符类别与路径，不含原输出片段。

### 理由清理的判定方式

采用明确的英文元指令/自言自语提示词：例如 `Let's look at the instructions`、`I will mark/output/return…`、`We need to output…`、`The prompt requires…`、`with caution?`。单纯英文长、药名或缩写不触发。识别后截掉被污染的说明后缀；在同句只有英文引入语时一并去掉；后续以中文开头的新说明段可以保留。成对引号内的提示词不触发清理；明确标为指南原文的无引号段落也受保护，避免把英文临床问句当自言自语。明确引用片段在污染说明之后仍予保留；证据原文 `basis.quote` 完全不参与清理。

为什么如此：真实失败是模型把“该如何回答”的过程塞进药师理由。按英文占比或长度删除会误伤 PPI、GERD、NSAIDs、H.pylori、英文药名与指南原文。采用正向提示词减少误伤；不能可靠区分的英文保留。清理后的理由即使为空，也只记录清理标记，不再调用校验器、不改判定、不新添需人工状态。患者事实与证据仍由既有规则校验，不能靠清理规避。

## 规则必要性审查

| 新增/复用规则 | 防范的实际风险与例子 | 是否已有更简单手段 | 违反时的行为 |
| --- | --- | --- | --- |
| 合法 JSON 先严格解析；只在失败后修改标点 | 合法英文引号或指南原文被“修复”改变 | `json.loads` 已能覆盖合法输出，优先使用 | 合法输出不变、不记修复 |
| 判断引号是键、值结束还是值内部文字 | 英文引号后逗号出现在 prose 内，或漏逗号后的下一个 key 被吞进 reason | 单看下一个字符不够；同时检查后续 key/colon 或数组 token，仍用严格解析验证 | 不确定或语法仍坏则交给一次重问，不凭空补判断 |
| 沿用唯一键解析，不选择重复键中的判定 | 同对象两个 verdict 分别为合理与不合理，默认 json.loads 会静默选最后一个 | 判定内容不能靠标点算法选择；已有 unique_pairs 直接复用 | 结构歧义保持 invalid，不让格式重问选一个医学结论。相同值重复键的合并可单独缩减这项保守限制，但不为本失败样本扩展实现 |
| 不补全截断输出，不发明 key/value | 缺少后半段检查/证据，补括号会伪装完整 | 重问原文格式比宿主发明字段简单；原临床缺项处理仍保留 | 宿主不补；语法错误允许一次格式重问，随后仍坏才 invalid |
| 沿用 200k 修复输入预算、32 次后备严格解析、16 次后备字符插入 | 已有分支搜索可能反复复制/解析很长输出，扩大 CPU/内存消耗 | 新增标点扫描一次完成多引号修复，真实样本不依赖后备插入次数 | 这些仅限制宿主修复工作量，不是患者结果长度门禁；超出交一次格式重问，不直接判整项失败。减少/移除旧后备搜索可另行收敛，不新增更严限制 |
| 只允许一次格式重问 | 反复调用既增加费用又可能漂移临床判断 | 宿主修复优先，正常或修复成功输出无需调用 | 第二次仍语法错误才 invalid；网络、费用、取消/存储失败保持其本来的错误码，不误报 JSON 错误 |
| 沿用冻结模型路由与 generation 设置 | 格式修复偷偷换模型或缩小预算造成判断漂移/截断 | 复用 ctx.llm_invoke 和节点 config | 不新设模型、token、秒数门禁；原运行取消与预算仍生效 |
| 明确自言自语提示词与引用保护 | 清理误伤英文临床说明，或自言自语残留 | 只针对两个展示字段，不做英语比例/字数门禁 | 仅清理并标记；可疑但无提示词的英文保留；不降级 |
| 沿用 2000 字符展示软截断 | 失控重复撑大结果展示 | 先清理，再用已有带“已截断”标记的软截断 | 不拒绝、不降级；原响应在私有 attempt 保存 |
| 原/重问响应隔离公开投影，沿用 attempt CAS 与私有响应软截断 | 审计被覆盖、迟到响应写入新 attempt，或患者正文进入公共 trace | 现有 ledger 与 CAS 直接复用，不加表/服务 | 原/重问正文只存私有 ledger；响应存储失败继续用原存储失败码，不伪造成功 |
| 原事实/证据/机构判定校验 | 未交付的指南引用或没有证据的不合理判断进入结果 | 已有绑定/校验可覆盖，无需新增门禁 | 依原内容版本处理，未放宽证据安全 |

成本：成功解析或宿主修复成功为 0 次额外调用。仅仍有 JSON 语法错误时多 1 次调用，输入为原响应加错误位置与简短格式指令，输出为重排后的 JSON；费用与耗时按实际 usage 累计。没有真实模型实验，不能提供货币费用或线上延迟估计。

## 验证

- failed-item41 真实保存输出离线回放：解析恢复成功；全部显式检查键与判定保留；清理前后非 reason/recommendation 的事实、证据与其他字段完全一致；清理 1 条理由，从 4778 字符到 632 字符。原文没有复制到仓库测试或报告正文。
- 回归 fixture `backend/tests/fixtures/ppi_json_recovery_sanitized.json`：只保留引号/换行等语法拓扑，以及用户已经提供的英文思考提示词；原临床中文、英文词、数字和标识符全部替换。测试不依赖 `.codex-out/failed-item41-attempts.json`。
- 合成覆盖：逗号旁内部双引号、冒号旁内部双引号、数组值内部引号、超过 16 处引号修复、合法转义、围栏、尾逗号、全角结构引号、裸换行/tab、漏逗号、拒绝截断补全与重复键选择、13 维度保持、L7 共用修复审计、临床英文及原文引用保护、reason 与 recommendation 清理、清理后空串不降级、清理先于软截断、一次重问成功/失败、旧内层 JSON、shape 不重新判断、provider/取消错误保持、PG 累计费用/双响应保存/公开投影隔离。
- 定向回归：174 tests，11.264s，OK，0 failures / 0 errors。后追加的 L7 共用修复测试由全量运行覆盖。
- 首轮分支全量：12339 tests，398.886s，OK (skipped=114)，0 failures / 0 errors。随后补充英文引用保护边界，16 条 JSON 恢复测试再次全部通过。
- **最终代码全量：12339 tests，401.917s，OK (skipped=114)，0 failures / 0 errors。** 最终清理规则也再次通过原输出离线回放，清理后的理由仍为 632 字符。
- `git diff --check`：通过。未改前端，无需 tsc。

全量命令（严格在本 worktree 的 `backend/` 下）：

```bash
cd backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_json_recovery_20261005_test \
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppijson/.codex-out/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

日志与不含患者正文的回放元数据留在本 worktree `.codex-out/`。测试 bootstrap 使用隔离 Redis、mock 模型及阻止非本地网络的既有机制；没有操作生产运行，也没有重新运行 run 11。

114 项 skip 按最终 verbose 日志逐项统计，均有明确原因：

| 原因类别 | 数量 | 实际条件 |
| --- | ---: | --- |
| 专项 DB 集成显式开关/专项 fixture 条件未启用 | 61 | RUN_PG_INTEGRATION_TESTS、DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION、KB_REPAIR_PG_INTEGRATION、LLM_MODEL_SWITCH_PG_INTEGRATION、SKILL_ASSET_IMPORT_PG_INTEGRATION、RUN_DB_TESTS、LIBRARY_PR1_INTEGRATION、LIVENESS_PG_INTEGRATION、SKILL_REGRESSION_SUITE_PG_INTEGRATION、RERANKER_TEST_PG_DSN，以及 temp-table/独立 PG opt-in 条件。专用任务库实际已创建，本次 PG ledger 与费用/响应持久化用例实际执行通过。 |
| 仓库外历史/真实样本、模型 capture 或可选冻结快照缺失 | 37 | 真实病历资料、历史 PDF/OCR/答案包、原始外部模型 capture 等未随 Git 交付；本任务没有补造，也没有调用真实模型。 |
| 已退役旧 runtime/tool 合约 | 12 | 6 项旧 Python Default Agent 路径、6 项旧直接 Skill 编辑/评估工具路径；测试声明由当前路径的独立测试覆盖。 |
| 沙箱无法读取 OS ps lstart | 2 | 真实跨进程 receipt 绑定依赖宿主进程元数据。 |
| 真实 Docker sandbox smoke 未启用 | 1 | 需要 PPI_V2_SANDBOX_INTEGRATION 与 Docker daemon/image。 |
| Node 投影编译/专用入口未提供 | 1 | 需要编译并设置 NODE_REVIEW_PROJECTOR。 |

本改动没有新增 skip 或降低测试断言；skip 理由与计数（已省略真实病历标识符）保存在 `.codex-out/ppi-json-final-test-metadata.json`，报告不含患者标识或临床内容。

## 风险与范围

- 未转义引号的语法本身存在歧义；宿主采用受控启发式，严格重新解析，无法确认时请求格式重问，不保证任何任意损坏输入都可自动恢复。
- 格式重问的模型被明确要求不改判断；本任务未调用真实模型，因此没有证明线上模型一定逐字遵守。重问后的证据与内容仍走原宿主校验。
- 自言自语和英文指南没有通用无误判的文本区分算法。采用明确提示词并保留引用，可能保留没有这些提示词的元叙述；截去污染后缀也可能丢掉同段混入的有用说明。只影响展示，有原响应可审计，不据此降级。
- 既有运行/节点时间预算与 provider 可用性仍可能阻止重问完成；本任务不调整全局时限、基础设施、模型政策或证据边界。

**Now**：宿主语法修复、PPI 一次格式重问、理由清理、L7 复用与修复审计、成本/原响应配套、离线与全量验证。

**Later**：仅在出现新失败样本时扩大明确的元叙述模式或评估去掉旧后备搜索；相同值重复键的安全合并可独立收敛；线上真实重问的遵从性与成本需另行授权验证。

**Not needed**：改 content v6/Skill 资产、改判定标准、降低证据要求、新服务/依赖/表、全量模型基准、重新判断整项、改前端、提交/推送/合并、部署或主目录操作。

## 清理与交付状态

专用库 `ppi_json_recovery_20261005_test` 已执行 `DROP DATABASE` 成功；本任务 `.codex-out/pycache` 已删除。报告不含患者内容；现有原始 attempts 文件未复制、未删除。最终 `git diff --check` 通过，index 仍为空，HEAD 未变。未提交、推送、合并、部署；没有改主目录、模型配置或 content v6 资产。

READY
