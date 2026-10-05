# PPI run 3 回归修复报告

日期：2026-10-05。工作树：`yxdp2-wt-ppir3`；分支：`fix/ppi-run3-regression`。HEAD 与现场核对的远端 main 均为 `32f9c4f35a47287cf1e993d4a7ebce48335343e2`，包含 #643。

## 目标、范围与现场因果链

目标是关闭四个已验证的宿主／生成合同问题：非注射 PPI 溶媒和成人儿童检查误投需人工；reason 超长使整处方失败；共同用药事实覆盖范围错误；紧凑提示禁止必要推理而削弱负面发现。完成条件是合成回归通过，两批原始存储响应离线回放、报告真实 verdict 分布，并从各自 `backend/` 执行完整 suite 与精确 origin/main 对照。

本次复用既有 `general_workflow_v2` 的固定 PPI 执行轨、冻结处方、原绑定知识文档、S1 术语、drug master 和宿主 receipt。现场调用点是 `ppi_review_workflow.fixed_definition → general_workflow_v2_executors.exec_llm → exec_table_review_result → table_review_result_contract.validate_table_review_result`。已读取 `SKILL_CREATION_PROTOCOL.md` 与实时能力来源索引；用户已经明确授权这四项生产修复及验证，故复用已有接线，不重复请求确认。不新建或发布 skill，不变更运行资产、知识绑定、模型路由或 token 预算。

真实 DB 读取均使用 `default_transaction_read_only=on`，现场确认事务只读。患者输入、模型响应、指南原文、临时分析脚本与中间数据仅在仓库外 `/private/tmp/ppi-run3-analysis/`；该目录权限为 700。报告只包含汇总计数、通用检查键与代码证据，不包含处方标识、诊断、患者字段、药品组合、逐项结果或真实引用原文。仓库新测试均为合成数据。

现场核对更正：run 3 的 60 项存储结果为不合理 **2**、需人工 53、技术失败 5，原始完整响应也只提出两条不合理，均为 duration。用户提供的“不合理 1”不是当前存储汇总。main 合同回放对 run 3 的 verdict 与逐检查 gap 均完全复现，因此后续比较使用该现场基线。

## 修复与依据

### 宿主适用性

`ppi_review_content.py:98` 新增统一的宿主不适用决定，`general_workflow_v2_executors.py:1091` 在调用前给模型不适用维度；`table_review_result_contract.py:322` 在结果阶段补齐并覆盖模型的 missing、负面结论或漏项。

- diluent_admin：只按本处方 PPI 行的给药途径决定。全部 PPI 为明确非注射途径时，宿主补 `not_applicable/合理`，绑定各 PPI 途径单元格，记录 `host_ppi_route` 和术语结果。混合、注射、未知及歧义途径继续保留判断。
- 复用冻结 `supply_days.terminology.route` 的 S1 概念。无法识别的旧单元格回到不可变 S1 seed；同概念括号显示必须由括号内外两个完整术语解析为同一概念，不做关键词子串提取。完整“嚼服／咀嚼服用”仅在本检查适用性边界映射到 oral 概念。没有修改 S1 全局词表、供药天数、原途径或源单元格。
- pediatric_special：完整年龄单元格明确为年且 ≥18 时，宿主补不适用并绑定年龄，记录 `host_age`。儿童、月龄／日龄、缺失及歧义年龄不自动放行。该决定仅限儿童检查，不表示妊娠或肝肾等风险不存在。
- 既有 duplicate、ddi_clopidogrel、ddi_other、gastroprotection 确实已由 #643 按本处方药品列表确定不适用，保持其判断。

run 3 的全 60 项中，宿主确定非注射溶媒不适用为 58，成人儿童检查不适用为 59。没有把注射项或唯一非成人项自动判合理。

### reason 按 verdict 限长且不再造成整项失败

`table_review_result_contract.py:49` 将生成 schema 的负面／需人工 reason 上限改为 120，合理及 not_applicable 的生成约束仍为 30。宿主语法诊断仅忽略 `/checks/N/reason` 的 maxLength，其他字段类型、枚举、身份与证据错误保持原有语义。

在事实、指南与 verdict 校验结束后按最终结论限长：合理／不适用 30，其余 120。超长时宿主截短并附 `…[截短]`，记录 `reason_truncated=true`；不改变 verdict、basis、fact_refs 或建议。原始模型响应仍由现有 attempts 留存，校验不修改传入对象。缺依据的不合理仍降需人工，截短不能掩盖证据缺口。recommendation 原上限 40 不变。

5 项失败共记录 8 个 reason maxLength 诊断；原始 JSON 均完整。它们在新合同下全部执行成功，并保留需人工，未补造临床结论。

### 剩余药品事实绑定的根因

原 run 3 的 55 个成功项共 59 次 `same_prescription_drug_facts_not_bound`：

| check_key | 原次数 | 根因 | 修复后原成功项次数 |
| --- | ---: | --- | ---: |
| diluent_admin | 54 | 53 个明确非注射项仍被要求药名覆盖；另 1 个注射项确实缺事实 | 1 |
| ddi_clopidogrel | 4 | 已绑定 PPI 与氯吡格雷，却仍要求绑定 1–3 个无关伙伴药 | 0 |
| ddi_other | 1 | 只绑定 PPI，确实缺两个伙伴药的药名事实 | 1 |

`table_review_result_contract.py:256` 统一给出每个检查必需的药品集合。ddi_clopidogrel 仅要求 PPI 和宿主识别的氯吡格雷；识别复用已有 drug master 的别名及词边界。模型显式旧 medication_ids 仍核归属和必需覆盖；不能省略真正的氯吡格雷伙伴。

重复、ddi_other、适用的溶媒继续要求完整同处方药名事实覆盖。调用前宿主按同一集合生成每个维度必需的 `[F编号]` 列表，具体写明必须全部引用，解决“只选必要单元格”与共享检查覆盖规则之间的提示歧义。未知伙伴药不因不在词表而豁免 DDI。

两个真实缺绑定在旧响应回放中继续需人工。宿主没有替模型补造已检查的药名引用；后续新生成是否遵从具体编号列表，须由新真实运行确认。

### 紧凑性不压制负面发现

`table_review_result_contract.table_review_result_prompt` 明确要求逐维度主动检查，事实与本项实际交付指南明确冲突时必须判不合理，绑定事实和 basis；不得为了简短省略问题、推理与依据，或改为合理／需人工节省输出。

删除“不得复述处方事实”的绝对约束，改为保留问题、关键事实与指南依据之间的推理关系，避免重复整份处方。指南 quote 取足以支持判断的必要原文，保留限定条件。未放宽指南 receipt、交付范围、原文子串或跨项引用校验。

run 2 的原始完整响应有 12 条负面检查；新合同保留其最终 10 个不合理处方。run 3 的原始响应仅有 2 条负面检查，新合同保留最终 2 个不合理处方。两批输出差异已经发生于模型生成阶段；没有真实模型重跑，因此不能证明紧凑提示是唯一原因，也不能宣称本次已恢复与 Claude 标签的一致性。

## 离线回放

分析先通过只读 PG 取得冻结输入、完整 attempts、宿主已存结果与 deliveries，再断开并禁止所有网络调用。未修改原模型 verdict、assessability、事实编号或引用原文；旧 native 和 checks_json 格式均走现有解析路径。截断 JSON 不拼接。

成功项的 receipt 身份来自宿主已持久化 basis，或冻结知识范围内唯一对应的 retrieval chunk；本项精确交付文本来自已存 deliveries。未解析身份为 0。

run 3 的 5 个旧失败项没有 result/deliveries；回放只接受宿主 retrieval trace 已观察到的前缀。对应 retrieval `hit_count=source_ref_count`，证明这些候选均已进入指南交付；仅还原 trace 可见的前 10 条、每条最多 400 字，不补造缺失条目、长段落尾部或未观察到的 G11/G12。48 个可见前缀均以冻结知识范围内宿主身份绑定；五项响应所有引用都在这些已观察前缀内，未验证引用计数为 0。这是保守的原存储响应合同回放，不是新检索或新模型运行。

| 批次／合同 | 合理 | 不合理 | 需人工 | 技术失败 | 总项 |
| --- | ---: | ---: | ---: | ---: | ---: |
| run 3 存储 | 0 | 2 | 53 | 5 | 60 |
| run 3 origin/main 回放 | 0 | 2 | 53 | 5 | 60 |
| run 3 修复回放 | 1 | 2 | 57 | 0 | 60 |
| run 2 存储 | 2 | 10 | 45 | 3 | 60 |
| run 2 origin/main 回放 | 2 | 10 | 45 | 3 | 60 |
| run 2 修复回放 | 2 | 10 | 45 | 3 | 60 |

run 3 原 55 个成功项变为合理 1、不合理 2、需人工 52；五项长度失败均恢复为需人工。run 2 的三项不可恢复 JSON 继续技术失败。

main 回放与两批存储最终 verdict 的差异均为 0。run 3 的逐检查 gap 差异为 0。run 2 有 22 个检查从存储 missing 变为 main 已确定的 not_applicable（duplicate 5、ddi_clopidogrel 12、gastroprotection 3、ddi_other 2），属于 #643 相比旧 run 2 的已有适用性修复，未改变处方分布；不是本次新增回归。

run 3 的最终需人工仍为 57，因为原模型本身对 indication 有 31 项需人工、conditional_indication 有 32 项需人工、duration 有 37 项需人工，另外保留真实指南冲突、事实缺口及未匹配引用。清除一个错误检查不代表整处方其他判断已满足；离线宿主不得把这些原模型结论自动升级。

## 测试与交付状态

最终定向 **178 项，3.902 秒，OK**。新增 `test_ppi_run3_regression.py` 的 10 项合成回归，覆盖非注射／重复术语显示／嚼服／吸入、注射／未知／混合途径、多个 PPI、成人与儿童／歧义年龄、宿主决定覆盖模型负面／missing／漏项、各 verdict 长度边界和 marker、native 不合理的证据保留、缺依据降级、氯吡格雷必要伙伴与无关药品、调用前明确事实编号及负面发现提示。调整已有长度与提示断言；已有跨项引用、非法编号、未交付原文、实际指南 receipt、导入／预览／发布证明等回归均执行。

定向命令从本工作树 `backend/` 执行：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-run3-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-focused-final-isolation \
.venv/bin/python -m unittest \
  tests.unit.test_ppi_run3_regression tests.unit.test_ppi_applicability \
  tests.unit.test_ppi_review_s1s2 tests.unit.test_ppi_review_s3s4 \
  tests.unit.test_ppi_review_s5 tests.unit.test_ppi_studio_preview_pg \
  tests.unit.test_ppi_verdict_rules tests.unit.test_ppi_citation_linkage \
  tests.unit.test_ppi_result_contract_diagnostics \
  tests.unit.test_workflow_v2_publish_proof -v
```

完整 suite 使用真实 detached main 检出 `/private/tmp/ppi-run3-main`（同一 SHA）和本工作树，依次从各自 `backend/` 执行，不筛除任何失败模块。两侧使用同一 Python 解释器、同一 TEST_PG_DSN 和已有测试隔离机制。

```bash
# 基线：/private/tmp/ppi-run3-main/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/private/tmp/ppi-run3-main/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-run3-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-main-final-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

# 修复：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir3/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir3/backend \
PYTHONPYCACHEPREFIX=/private/tmp/ppi-run3-pycache \
TEST_ISOLATION_REPORT_DIR=/private/tmp/ppi-run3-fixed-final-isolation \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

| 最终对照 | 测试数 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| origin/main，32f9c4f35 | 11,884 | 90 | 272 | 66 | 343.624 秒 |
| 修复分支，最终冻结代码 | 11,894 | 90 | 272 | 66 | 354.543 秒 |

**全量不是全绿；相对 origin/main 新增失败为 0。** 两侧 362 个失败／错误块的身份与类型一致，消失失败为 0，新增测试 10，删除测试 0。归一化检出路径、同一解释器的符号链接文字、行号、随机 UUID／对象地址／临时目录和 unordered set 后，失败原因差异为 0。

最初的 traceback 文本对照有 8 项显示差异，均已直接复核：6 个旧 PPI V2 search 用例同样找不到 `backend/storage/.../ppi_review_tools.py`，仅解释器路径不同；`test_success_normal_outcome` 仅 psycopg 库路径不同；retrieval boundary 用例仅同样两个集合成员的打印顺序不同。没有修复这些无关既有失败。

中间曾用 Git archive 基线验证，发现依赖 `.git` 的用例产生额外环境错误，因此最终结果使用真实 detached 检出重新执行。中间修复 suite 还出现一次无关 readiness 用例的时间戳数字误命中；最终两侧均未出现。中间日志不作为本次最终验收结果。补齐两个必要边界回归并冻结生产文件后，又完整执行了最终 suite；表格包含全部 10 项新增测试。

最终 main／focused／fixed 三侧隔离审计的数据库名称唯一为 `pharmacy_review_ppi_test`，非本机网络尝试均为 0。测试 bootstrap 忽略项目 `.env`、禁用真实模型，使用临时 storage 和私有测试 Redis。预览／publish 回归只操作隔离合成测试 schema，不是生产发布。

证据位置均在仓库外：

- `/private/tmp/ppi-run3-main-suite.log`：真实 main 最终全量。
- `/private/tmp/ppi-run3-fixed-suite.log`：冻结修复代码最终全量。
- `/private/tmp/ppi-run3-focused.log`：最终定向 178 项。
- `/private/tmp/ppi-run3-analysis/replay.py`、`replay-summary.json`：两批原响应回放与汇总。
- 同目录 `compare.py`、`fullsuite-comparison.json`、`traceback-diffs.txt`：测试身份／原因对照与原始显示差异。
- 同目录 `frozen-hashes.json`：3 个生产文件与 4 个测试文件的冻结 SHA-256；最终漂移为 0。
- `/private/tmp/ppi-run3-{main,focused,fixed}-final-isolation/`：测试数据库及网络隔离审计。

## 最终状态与边界

- **Now（完成）**：宿主途径／年龄不适用、120／30 字及带标记截短、氯吡格雷必要药品覆盖与动态事实编号提示、明确指南支持负面发现；两批离线回放、178 项定向与完整 main 对照。
- **Later**：在后续另行授权的真实运行中确认实际负面发现、Claude 标签一致性、残余需人工、提示编号遵从及延迟。本次没有真实模型调用，离线回放无法证明这些质量指标已恢复。
- **Not needed**：为消除真实证据缺口而自动补造模型事实引用；更改临床政策、检索／rerank、8192 预算、全局模型／部署策略、新基础设施、真实 DB 写入或修复无关全量失败。

最终 `git diff --check` 通过，HEAD 和远端 main 仍为上述 SHA，index 为空；基线检出干净。初始用户 prompt/log 未编辑。没有修改 `.env`、调用真实模型、写真实 DB、导入／发布运行资产、stage、commit、push、merge 或部署。

**READY（本次授权的代码修复与离线验收）**。长度技术失败归零，错误适用性和无关药品覆盖已修正；真实缺事实继续保留需人工，临床质量恢复仍须新真实运行确认。
