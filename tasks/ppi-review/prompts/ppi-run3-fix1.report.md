# PPI run-3 fix1：质量与完整性优先，取消按判定限字

日期：2026-10-05。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir3`；分支：`fix/ppi-run3-regression`。本报告对应当前未提交修复，包含本分支先前的 run-3 修复。

## 目标与现场根因

落实用户新原则：质量与完整性优先，速度只需适当快；文本大小只能通过提示指导和带可见标记的宿主截断处理，不能因为超字数让单项失败。本次不设字符数或秒数的验收门槛。

现场已有修复仍在共享 schema 中设置 reason 120、recommendation 40，以及合理/not_applicable 的 reason 30、recommendation 0；宿主忽略 reason 的 maxLength 后按最终判定截为 30/120，但 recommendation 仍可能触发技术失败，合理项建议还会被直接清空。旧 `checks_json` 的 120000 字符上限也可能让超长解释在到达字段处理前被整项拒绝。因果链是生成指导压缩必要内容、schema/host 按判定限制文本、过长建议或旧包装被拒绝；这属于输出呈现策略问题，不需要改变临床或证据规则。

完成条件：native/legacy schema 均无上述文本 maxLength；reason/recommendation 使用同一个宽松的 2000 字符保护，超出只截断并标记；保留有效建议和可核实解释；8192 预算不变；本分支适用性、药品覆盖、诊断与证据规则保留；重放两批存储响应，并从两侧 `backend/` 完整运行 suite、对照 origin/main。

初始 HEAD、本地 origin/main、现场 `git ls-remote origin refs/heads/main` 均为 `32f9c4f35a47287cf1e993d4a7ebce48335343e2`。基线为现有真实 detached Git 检出 `/private/tmp/ppi-run3-main`，同一 SHA、测试前干净。本工作树初始已有三个生产文件、三个测试文件的 tracked 改动和未跟踪回归/报告/prompt/log；这些先前工作保留。

## 接线与复用

已读仓库最高优先级开发指南、架构规范、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及能力来源索引。本次复用现有 `general_workflow_v2` 的 `table_prepare → iteration(knowledge_retrieval → llm → table_review_result) → output`，没有新建 skill、package、runtime 或发布资产。现场 owner 为 `ppi_review_workflow.fixed_definition`、`exec_llm`、`exec_table_review_result` 和 `validate_table_review_result`。具体接线修改已由用户本次 Change 1–4 和测试指令明确授权，继续在该范围内实施。

知识/规则资产库存为 N/A：本次不增加或修改绑定、不导入生产资产，复用冻结回放包的知识范围；没有用目录资产推断生产库存。硬判范围、事实/指南证据要求和药师批准边界保持原合同。精确版本导入、mock 预览及发布证明由隔离 PG 的已有回归验证，不能据此宣称生产已发布。

## 本次修改

### 共享 schema 与提示

修改 `backend/app/services/table_review_result_contract.py`：

- `reason`、`recommendation` 仅保留 string 类型，没有 maxLength；移除合理/not_applicable 的条件长度分支。legacy/native 使用同一文本策略。
- 提示明确“质量与完整性优先”，reason 要清晰、不重复，说明所用处方事实、已交付证据与结论之间的关系。不合理和需人工须提供足够细节供药师核实问题、推理、依据或缺口，不得为简短牺牲必要内容。
- recommendation 按核实/处理需要填写，没有建议可省略或为空；合理/not_applicable 也可返回有效建议。省略无内容字段仍是语义指导，不强制清空内容。
- 2000 字符只作为宽松防失控指引，明确宿主仅带“（已截断）”标记截断，不因长度拒绝该项。没有恢复 30/120/40/0，也没有新增时间限额。
- 保留逐维度主动发现不合理、必要药名绑定、事实覆盖和 quote 的充分原文要求。quote 的提示为足以支持判断的必要子串；实际原文校验不变，没有裁剪 quote。

### 宿主呈现处理

在全部事实、指南、缺口和判定检查完成后，对 reason 和 recommendation 分别使用 `TEXT_RUNAWAY_GUARD_CHARS=2000`。仅当长度大于 2000 时保留前 1995 字符并加五字符“（已截断）”，最终长度 2000，分别记录 `reason_truncated=true` / `recommendation_truncated=true`。等于 2000 不截断；不按 verdict 选择不同门槛，不再清空合理项建议。

移除旧 `checks_json` 120000 字符拒绝，保证长字段经过原 JSON 解码、真实契约和上述软处理；这不是用截断修补 JSON。畸形/不完整 JSON、错误字段类型、重复维度、错误身份仍按原技术失败语义处理。语法诊断的 reason 专用 maxLength 豁免参数也随无长度 schema 删除，其他诊断结构保持 code/path、不暴露患者内容。

处理不修改输入模型对象或原始 attempts，不改变 verdict、assessability、basis、fact_refs、证据缺口及聚合规则。`gap_reason`、事实单元格和指南 quote 不是本次按判定限字的解释/建议字段，不引入新的长度拒绝或裁剪，避免影响真实缺口及证据匹配。

### 保留本分支其他修改

`ppi_review_content.py` 的宿主非注射/成人不适用、药物字典识别，以及 `general_workflow_v2_executors.py` 的调用前不适用和必需事实编号提示未改；与本分支先前冻结 SHA-256 完全一致。已有氯吡格雷必要伙伴覆盖继续复用，重复/ddi_other/适用溶媒继续要求全部必要药名事实。`test_ppi_citation_linkage.py` 也与先前冻结版本相同。

指南必须来自本 run/item 的真实 HostReceiptRegistry、允许的文档范围、canonical 层、合法 parse/projection/page，且引用只能匹配本项实际交付原文。非法编号、跨项引用、未交付文本、依据缺失继续降需人工；不合理不能没有已核实依据。没有扩大医学判断权限。

## 8192 token 容量：实测数字与边界

现场 registry 的 V2 `llm.generation.max_tokens.maximum` 为 **8192**，固定 PPI judge 为 **8192**，执行器按 generation 原样传递。没有修改 registry/service/workflow 的预算文件或全局模型策略；已有实际调用和 mock 预览回归继续核实传入值。

以下读取冻结包全部 120 个 attempts 的持久化 `cost.completion_tokens`，不是按字符估算 token。每批 60 项、每项 1 次调用，token 用量缺失为 0。P95 使用排序后第 57 个值（0-based index `int((n-1)*0.95)`）。

| 批次 | 最小 | 中位数 | P95 | 最大 | ≥6000 | ≥7000 | 达到8192 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| run 2 | 3657 | 4713 | 8017 | 8192 | 18/60 | 9/60 | 3/60 |
| run 3 | 874 | 1136.5 | 1596 | 1745 | 0/60 | 0/60 | 0/60 |

**放开内容后存在再次超出 8192 的实际风险，尤其 run 2 所示输出风格。** run 2 的 item_index 11、20、34（均为零起始编号）恰好耗尽 8192，原始 JSON 均不完整；这三项原存储内容分别为 14243、13741、13325 字符。最长可解析成功响应为 8017 token，仅余 **175 token（预算的 2.14%）**；增加约 **2.18%** 的该项输出就可能触达预算。run 3 最大 1745，约占预算 21.30%，有 6447 token 余量，但当前响应遵循旧紧凑提示，不能保证新提示下仍有相同余量。

run 2/3 的 `model_response.truncated` 均为 false，说明存储捕获未再裁剪响应，不能据此说模型生成没有截断；run 2 用满预算且 JSON 不完整，符合生成预算截断。离线包未提供 provider finish_reason，因此不把其缺失当成已直接核实该字段。

可解析响应中，run 2 reason 最大 49、recommendation 最大 34（57 项、741 条检查）；run 3 reason 最大 61、recommendation 最大 26（60 项、587 条检查）。没有一个实际字段达到 2000，因此两批本次回放的软截断计数均为 0。run 2 的总输出远大于 run 3，说明预算还受旧格式/引用与其他结构内容影响，不能把全部 token 差异归因于解释长度。

宿主截断发生在模型输出之后，不会减少生成 token，也无法使已经截断的 JSON 变完整。完整解析后的长解释不因字符数失败；实际生成预算耗尽导致的畸形 JSON仍不能伪造修复。这是保留 8192 的运行限制，不是重新引入字符硬限制。未来新提示实际输出是否超过预算尚未验证，本次按授权不调用真实模型，也不通过缩减必要内容补偿该风险。

## 离线回放

输入为此前只读获取、保留在 `/private/tmp/ppi-run3-analysis/` 的冻结包，本次直接读取，不重查或写入生产 DB。run 3 ID 为 `169a6d34-9857-4966-a05e-a41649a92c05`，run 2 ID 为 `8abc8c4f-eff2-44fc-b13a-2b5afc9f7561`。回放过程禁止网络，启用测试/mock 环境并忽略 `.env`；不改模型 verdict/assessability/事实编号/引用原文，不拼接不完整 JSON。

基线加载真实 origin/main 检出的合同；修复加载当前合同。成功项使用精确持久化 deliveries、已存 basis 身份或冻结文档范围内唯一 chunk。未能还原身份为 0。run 3 的 5 个原失败项没有存储 result/deliveries，仍仅用原 trace 可见的前缀：48 条、前 10 个候选/每条最多 400 字，不补尾文或不可见的 G11/G12。候选 hit_count/source_ref_count 与既有交付链一致，所有恢复引用均在可验证前缀范围内，未验证引用计数为 0。

| 批次／合同 | 合理 | 不合理 | 需人工 | 技术失败 | 总项 |
| --- | ---: | ---: | ---: | ---: | ---: |
| run 2 存储 | 2 | 10 | 45 | 3 | 60 |
| run 2 origin/main 回放 | 2 | 10 | 45 | 3 | 60 |
| run 2 fix1 回放 | 2 | 10 | 45 | 3 | 60 |
| run 3 存储 | 0 | 2 | 53 | 5 | 60 |
| run 3 origin/main 回放 | 0 | 2 | 53 | 5 | 60 |
| run 3 fix1 回放 | 1 | 2 | 57 | 0 | 60 |

main 与存储处方 verdict 差异两批均为 0。run 3 五项原长度失败恢复为需人工；run 2 三项 JSON 不完整继续技术失败。fix1 的分布与本分支先前 run-3 修复一致，没有为提高合理比例补造事实或改变模型判断。

run 3 原成功项的药名缺口从 59 次降至 2 次（适用溶媒 1、ddi_other 1）；run 2 剩 ddi_other 1。这是保留先前适用性/伙伴覆盖修复的结果，本次取消文字限制没有新增证据豁免。run 3 宿主非注射溶媒不适用仍为 58、成人儿童检查不适用仍为 59。真实引用未匹配、事实缺口、指南冲突和模型原需人工继续保留。

run 2 基线与存储的 22 个检查 gap 差异属于 origin/main 已有的宿主伙伴不适用修复，并未改变处方分布；不是 fix1 新增偏差。run 2 原完整响应 12 个负面检查、最终 10 个不合理处方；run 3 原响应 2 个负面检查、最终 2 个不合理处方仍全部保留。没有真实模型重跑，不能声称新提示已恢复临床完整性或与人工标签一致。

## 回归验证

更新三个已有测试文件并扩展未提交的 `test_ppi_run3_regression.py`。合成回归覆盖：

- native/legacy schema 无文本上限；合理、不合理、需人工、模型 not_applicable 都接受长解释及建议。
- 原 30/120/40 边界和 2000 前后边界；超过 2000/6000 字时有可见 marker 与字段标志，原模型对象不变，证据/缺口/判定与短文本版本一致。
- 旧 checks_json 超过 120000 字符仍进入软处理并成功，不再包装层失败。
- 合理/模型 not_applicable 有效建议保留；缺依据的不合理仍需人工，前置“依据未核实”与真实 gap 保留，超长不能掩盖证据缺口。
- 先前宿主年龄/途径、药物覆盖、错误引用、真实 receipt/交付、导入、完整 mock 预览、发布证明及 8192 registry/compiler/调用回归继续执行。

首轮执行原定向 180 项时有 1 个旧断言仍期待 31 字 reason 被拒绝；直接更新该旧规格断言后，最终定向加入 registry/service 测试为 **297 项，4.975 秒，OK**。首轮不计入最终通过结果。

最终定向从本工作树 `backend/` 执行：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-run3-fix1-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-fix1-focused-final-isolation \
.venv/bin/python -m unittest \
  tests.unit.test_ppi_run3_regression tests.unit.test_ppi_applicability \
  tests.unit.test_ppi_review_s1s2 tests.unit.test_ppi_review_s3s4 \
  tests.unit.test_ppi_review_s5 tests.unit.test_ppi_studio_preview_pg \
  tests.unit.test_ppi_verdict_rules tests.unit.test_ppi_citation_linkage \
  tests.unit.test_ppi_result_contract_diagnostics \
  tests.unit.test_workflow_v2_publish_proof \
  tests.unit.test_general_workflow_v2_registry \
  tests.unit.test_general_workflow_v2_service -v
```

## 完整 suite 对照

基线和当前修复顺序执行，共用指定 TEST_PG_DSN、同一解释器和既有隔离机制；完整 discover，不筛除任何失败模块。从各自 `backend/` 运行：

```bash
# origin/main：/private/tmp/ppi-run3-main/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/private/tmp/ppi-run3-main/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-run3-fix1-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-fix1-main-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

# 当前修复：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir3/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir3/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-run3-fix1-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-fix1-fixed-isolation \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

| 完整 suite | 测试数 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| origin/main，32f9c4f35 | 11,884 | 90 | 272 | 66 | 355.781 秒 |
| 当前未提交 fix1 | 11,896 | 90 | 272 | 66 | 360.459 秒 |

**全量不是全绿；相对 origin/main 新增失败为 0。** 两侧 362 个 failure/error 块的用例身份和类型完全一致，新增和消失失败均为 0。归一化检出路径、解释器路径、行号、对象地址、随机 UUID、临时目录及无序集合行后，共同失败的原因差异为 0；本次 `traceback-diffs.txt` 为空。没有修改无关既有失败。

测试数净增 12：当前 `test_ppi_run3_regression.py` 的 12 项全部通过（先前已有 10 项，本次再加长旧包装和模型不适用建议保留 2 项）。四个旧限字测试改名/更新规格，比较中表现为增加 16 个名称、减少 4 个名称；不是删除回归以减少失败。两侧完整命令退出码均为 1，来自上述相同既有失败，不能称 suite 全绿。

main、最终 focused、fixed 三侧隔离审计中的数据库名称唯一为 `pharmacy_review_ppi_test`，非本机网络尝试均为 0。测试 bootstrap 启用 `YXDP2_TEST_MODE`，配置 owner 据此跳过项目 `.env`；模型 mock、禁用 registry、清除 provider credentials、使用临时 storage 和私有测试 Redis，禁止真实模型网络调用。导入/preview/publish 等已有测试仅操作隔离合成 schema，不是生产导入或发布。

生产与回归文件的冻结 SHA-256 最终漂移为 0。基线检出测试后仍干净；当前 HEAD/origin/main 均仍为上述 SHA，index 为空，`git diff --check` 通过。

## 证据文件与交付边界

仓库外原始证据：`/private/tmp/ppi-run3-fix1-{main,fixed}-suite.log`、`ppi-run3-fix1-focused-final.log`、`ppi-run3-fix1-replay.log`；分析脚本/摘要位于 `/private/tmp/ppi-run3-fix1-analysis/`（`replay.py`、`replay-summary.json`、`token_analysis.py`、`token-summary.json`、`frozen-hashes.json`、`compare.py`、`fullsuite-comparison.json`、`traceback-diffs.txt`）。隔离报告目录为 `/private/tmp/ppi-run3-fix1-{main,focused-final,fixed}-isolation/`。不在仓库新增患者输入或模型原文。

- **Now**：本次文本策略修复与保留先前 run-3 修复，完成两批离线回放、定向和完整 main 对照。
- **Later**：后续另行授权的新真实运行验证解释完整性、临床质量与输出预算；run 2 已揭示 8192 风险，本次不把该风险隐去。
- **Not needed**：为节省输出强制减少必要内容、自动升级临床结论、更改证据边界、增加模型预算或服务、修改全局模型/部署政策、修复无关完整 suite 失败。

最终无 `.env` 改动、真实模型调用、生产 DB 写入、生产资产导入/发布、stage、commit、push、merge 或部署。初始用户 prompt/log 与先前报告保留。

**READY（本次授权的代码修复与离线验收）**。文本长度不再让完整可解析的项失败，解释和建议保留至统一宽松软保护，所有证据规则继续生效；两批回放与完整 main 对照完成，无新增测试失败。后续真实生成的完整性与 8192 截断风险按前述数据保留，尚未用真实模型验证。
