# 检索排除对象的词面核对修复

## 目标与边界

修复检查类结果把“实际查询的对象名”当成无出处实有用药的误判。完成条件：
成功且实际交付的本次检索可以支持明确的检索/排除对象名称；肯定用药陈述、未查询名称、
不完整/失败/未交付检索以及无来源日期和数值仍被拦截。只改公共证据核对与现有交付观察器，
不改技能内容、模型、检索执行、部署或已保存结果。

工作分支 `fix/exclusion-mention-literal`，基线 `7411de09e1437a7de5e929f2eb61ad16386e923d`。
解释器验证的 `app.__file__`：
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-exclmention/backend/app/__init__.py`。
已读 AGENTS.md 的 Decision and Execution Standard 以及当前开发指南。
指南引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在此基线不存在。

## 根因与真实复现

`patient_record_result_contract._check_prose` 对每个药名仅查本条已接受事实/指南原文，
没有识别“检索对象”的语义与宿主查询回执；`check_items_contract.literal_gaps` 复用同一函数，
再由 `evidence_floor_service.qualify_item` 以 `literal_claim_unverified` 降级。
本批真实保存结果是 `patient_record_report` 路径：`validate_report` 把缺词项标记为
`unreferenced_mentions/partial`，`common_result_exit_service._patient_floor` 再降级为需人工。
因此需修共享词面核对，同时接入两个既有报告入口。

MC00590 子运行 `e24a7b77-a6ca-4122-81bb-acc720014d8b` 的原句：

> 检索抗血小板、抗凝、NSAIDs、阿司匹林、氯吡格雷、华法林、激素等关键词仅命中鼻喷激素，未见长期 NSAIDs、抗血小板/抗凝药或大剂量糖皮质激素

误标药名在 `reasoning` 原始字符区间：阿司匹林 `[126,130)`、氯吡格雷 `[131,135)`、
华法林 `[136,139)`。另有真实独立缺口：`2天 [36,38)`，来自“术后第1/2天查房记录”。
对应实际查询为 step 15，tool_call_id `336bade4-ceac-4810-a0f6-6df24597de8e`，
`status=complete, ok=true`；其工具返回与实际送达条目共享 payload hash
`6cde917a406a896254ec84f4d1c9c627cb820f0472333985e7cb9d37c1a5d96b`。

只读本机库查了 C2 全部 17 个子运行；同机制 **2/17（另有 1 份）**。
第二份为 MC03867，子运行 `85ef4f60-ec43-4d2e-a1a5-c75a62f262c0`：
“均未检索到泮托拉唑/雷贝拉唑的用药目的或继续静脉原因记载”中的“雷贝拉唑”被误标；
实际限定范围查询返回 0 项，且有匹配的实际交付哈希。
其他无出处的肯定陈述未纳入此机制，也没有放宽。

## 实现与限制

- 在既有 `DeliverySet`/`DocumentDelivery` 中记录宿主搜索：同 run、成功、complete、
  无未查页、末页，记录精确 keywords、范围、资源标识、payload hash。
- 仅在返回 payload 原样进入模型实际请求后激活，记录 `search_mention_delivery`。
  未送达、被改写、失败、部分返回、其他运行均不授予豁免。
- 药名的**当前出现位置**必须处于受限的名词列举/排除语法中，并精确等于一个实际 query keyword。
  不做同类药物或别名扩展，不用全句出现“未见”来放行。仅接受中性范围前缀（含既有宿主检查项标签），拒绝前缀中的双重否定、问句或肯定用药。
- 直接“未见/未使用/没有”额外要求零命中、整份病历范围；限定范围只能描述未检索到，
  不授予整份病历不存在的事实。数字、日期、时间仍走原核对。
- 匹配标为 `search`，与 `fact/basis` 分开。它只证明查过这个名字，**不证明临床不存在**，
  不替代事实绑定、覆盖、指南核对或独立规则复核。
- 不识别的表达继续人工；此改动不追求自然语言否定理解的穷尽。

## 验证

- TDD：先新增失败测试，再实现。另以基线原函数离线运行同一复现断言，
  实得 `manual_required != issue`，证明原有行为失败。
- 原始例句“查过阿司匹林，病历中没有”和“病历中没有阿司匹林”新增前失败，修复后通过。
- 所有包含 `_check_prose/literal_gaps/literal_claim_unverified/unreferenced_mentions` 的单测模块，
  加两个交付观察器测试模块：**338 tests / OK**（最终生产代码，独立 `exclmention_literal_test`）。
- `git diff --check` 通过。
- 全量：**15378 tests / 1430.860s，failures=8，errors=15，skipped=106**，非全绿。仓库根目录，绝对 worktree PYTHONPATH；
  测试隔离使用 `exclmention_suite_test` 与私有 Redis、mock 模型；复用主仓现有前端和 agent-runtime 依赖。
  安装 Python 文件读取守卫，禁止读取 `.env` 和 secrets 数据文件（包括临时测试夹具）。

## 保存结果离线重算

工具：`scripts/diagnostics/replay_exclusion_mentions.py`，只读取已导出的运行，不连接数据库。
先逐项确认无新豁免时得到的词面 gaps 与保存结果完全相同，再加入已保存宿主执行/返回/实际送达证据，
重算共享词面核对和真实 `_patient_floor`。未调用模型，未重签或写回保存结果。
旧 trace 无完整工具 payload，回放仅从执行与交付交叉验证的元数据恢复搜索证据，保留原 hash；
它不能替代一次新运行的端到端验收。

| 病案 | 词面缺口变化 | 条目降级变化 | 整份人工状态 |
| --- | --- | --- | --- |
| MC00590 | 2天、阿司匹林、氯吡格雷、华法林 → 2天 | I1 仍需人工 | 保留 |
| MC03867 | 雷贝拉唑 → 无 | I1 需人工 → 已核对依据；I2 独立规则矛盾仍需人工 | 保留 |
| 其他 15 份 | 不变 | 不变 | 不变 |

17 份基线全部复现，4 个误标药名解除；没有整份报告被无条件放行。
完整简表与查询范围/哈希见 `offline-replay.json`，不包含完整病历或报告原文。
原始本机导出留在 `/tmp/exclmention-c2-saved.json`，不提交病历原文。

```bash
YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-exclmention/backend \
PYTHONPYCACHEPREFIX=/tmp/exclmention-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
scripts/diagnostics/replay_exclusion_mentions.py \
--saved-runs /tmp/exclmention-c2-saved.json --output /tmp/exclmention-replay-results.json
```

本机日志：`/tmp/exclmention-baseline-red.log`、`/tmp/exclmention-plain-language-red.log`、
`/tmp/exclmention-tdd-green.log`、`/tmp/exclmention-literal-related.log`、`/tmp/exclmention-full.log`。双重否定及混合肯定句的失败记录另见
`/tmp/exclmention-double-negation-red.log`、`/tmp/exclmention-mixed-assertion-red.log`。

## Now / Later / Not needed

Now：以上检索对象语义与宿主交付约束、回归和离线对比。
Later：未支持的句式若有真实复现，再按同一 fail-closed 原则扩展。
Not needed：改技能规则、调整模型、补病历事实、自动修复日期证据、生产重跑/部署。

## 文件清单

| 文件 | 作用 |
| --- | --- |
| `backend/app/services/exclusion_mention_evidence.py` | 宿主检索交付回执与有限的检索对象语法 |
| `backend/app/services/patient_record_result_contract.py` | 公共词面核对及病历报告入口 |
| `backend/app/services/check_items_contract.py` | 共用逐项 literal 接口 |
| `backend/app/services/structured_table_result_service.py` | 检查项提交传递实际检索证据 |
| `backend/app/services/material_blocks/assembly.py` | 旧交付集合内的运行级记录器 |
| `backend/app/services/material_blocks/skill_input.py` | 旧实际交付观察器及 trace |
| `backend/app/services/tool_runtime/document_delivery.py` | 当前文档交付观察器及 trace |
| `backend/tests/unit/test_exclusion_mentions.py` | 正向、伪装、无查询、失败/未交付、范围/别名边界 |
| `backend/tests/unit/test_check_items_contract.py` | 真实逐项提交入口回归 |
| `backend/tests/unit/test_patient_record_result_contract.py` | 真实病历报告入口回归 |
| `scripts/diagnostics/replay_exclusion_mentions.py` | 保存结果与旧执行/交付 trace 的只读回放 |
| `tasks/exclusion-mention-literal/acceptance.md` | 本说明与验证证据 |
| `tasks/exclusion-mention-literal/offline-replay.json` | 17 份前后对比与恢复的搜索元数据 |

## Git 交接状态

沙箱拒绝更新主仓 worktree 元数据中的 `index.lock`（Operation not permitted）。
尚未提交、push 或创建 PR。索引曾部分暂存旧版本，**不得直接提交现有索引**；
请先重新暂存上述全部 13 个任务文件，再 `git diff --cached --check`、提交、push、开 PR 到 main，不合并。
预定提交标题：`fix: verify exclusion mentions against delivered search receipts`。

全量包装器在 `/tmp/exclmention-safe-suite.py`：文件读取守卫和 unittest discover，
已加入 `if __name__ == "__main__"` 以兼容多进程测试。之前包装器缺少入口保护的那轮已停止，
该轮重复执行及连接耗尽不计入最终全量结论。

## 全量失败分类与存疑

以下计数为 unittest 的失败/错误事件（同一测试的两个失败子用例分别计数）。

| 类别 | 原始全量结果 | 已做对照 | 结论 |
| --- | --- | --- | --- |
| 读取约束阻断 | 15 errors + 2 failures | 15 个 traceback 均为文件读取守卫；两个配置 API 各记录到一次被阻断的读取并返回 500 | 17 个事件按用户约束未能验证，不放开守卫 |
| 说明书目录既有断言 | 2 failures | `7411de09e` 的全部被改生产模块用原代码加载，定点重跑同样失败 | `label_unconfirmed` 与预期 `label_catalog_identity_incomplete` 不一致；留后续 |
| Node 依赖缺失 | 3 failures | `agent-runtime` 复用主仓现有 node_modules，三个失败项定点重跑均通过 | 已解除本地验证阻断，原始全量计数保留 |
| 流式收尾锁等待 | 1 failure | 当前代码定点重跑通过；原基线代码也通过 | 全量中线程 6 秒内未结束；根因未定，不能宣称已解决 |

后三个 Node/锁等待定点当前代码测试分两次运行，共 4 项通过；相关日志：
`/tmp/exclmention-node-rerun.log`、`/tmp/exclmention-full-followup.log`。
基线对照：`/tmp/exclmention-baseline-existing.log`、`/tmp/exclmention-baseline-node.log`、
`/tmp/exclmention-baseline-lock.log`。
配置 API 的约束归因：`/tmp/exclmention-api-policy-check.log`，没有读取被保护文件内容。

15 个 guard errors 分布于 document deployment、feature flag wiring、general release packaging、
nanobot config/backup、OCR adapter deployment、offline delivery packaging、reranker deployment 测试。
两个受同一守卫影响的 failure 为 `TestNanobotConfigAPI.test_get_config_success` 和
`test_put_env_valid_returns_ok`。

存疑与限制：上述锁等待全量失败尚未解释；17 个受约束事件没有被验证通过；没有新真实模型运行，
旧 trace 回放不重建完整工具 payload 或重签来源。未支持的句式/范围仍需人工。

## 交接产物与结论

- 工作区保留最终代码、测试、离线脚本和本目录证据；`git diff --check` 通过。
- 补丁：`/tmp/exclmention-final.patch`（涵盖 11 个已跟踪/已部分暂存的任务文件；本目录两个未跟踪证据文件须另行暂存）。
- PR 描述草稿：`/tmp/exclmention-pr-description.md`，末行已按要求保留 Claude 会话链接。
- 分支：`fix/exclusion-mention-literal`；HEAD 仍为基线 `7411de09e`，没有新提交、push 或 PR。
- **verdict: BLOCKED**。本次修复的 338 项相关回归与 17 份离线重算已完成；Git 元数据写权限和全量非全绿的限制均如上保留。
