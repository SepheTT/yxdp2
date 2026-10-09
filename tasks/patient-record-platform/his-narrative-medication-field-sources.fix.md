# HIS full 叙述用药字段来源修复

## 目标与范围

分支 `fix/his-narrative-medication-field-sources`，基线 `42d93975e4174f68dea43685781cb2d4665d10d0`（含 #802）。

完成条件：同一冻结 generation 中结构化医嘱与叙述用药可共同生成清单，通过原有字段来源校验；来源可定位到快照原文单元；缺来源或篡改仍拒绝；指定离线验收全部通过。

Now：修复 HIS 用药投影的分类字段来源，补 full 混合数据及三个消费入口的离线回归。Later：合并后由 Claude 在本机重新运行已发布能力。Not needed：重抽事实、修改模型/能力、放宽校验、重启或部署。

## 只读现场复现

连接本机 `pharmacy_review`，连接选项 `default_transaction_read_only=on`，事务执行：

```sql
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
```

实际 `SHOW`：`transaction_isolation=repeatable read`、`transaction_read_only=on`、`default_transaction_read_only=on`。结束显式 rollback。未初始化业务库、更新记录或调用模型。

通过 `general_runs` 与 `encounter_run_bindings` 找到用户指定的两次运行，使用其冻结 context 构造 `MedicationScope`，调用 `load_medication_snapshot`、`medication_list_for_scope` 与现有 `validate_medication_list`。仅为列出全部缺口，在独立诊断计算中临时截获验证前结果，正式验证调用没有绕过校验。

| 冻结输入 | 用药事实 | 清单总条目（含未确定/排除项） | 修复前 | 修复后只读复查 |
|---|---:|---:|---|---|
| 成功运行 `79813e00…`，readable_only | 70 | 96 | 通过 | 通过 |
| 失败运行 `ff13d030…`，full | 77 | 103 | medication_field_source_missing | 通过，缺口 0 |

条目序号按 `items → unresolved_items → excluded_items` 连续编号；均只输出结构信息：

| 条目序号 | 清单桶 | 缺来源字段 | 来源角色 | 已有原文来源数 |
|---|---|---|---|---:|
| 41、42 | items | order_type | narrative_mention | 各 1 |
| 99、100、101、102、103 | unresolved_items | order_type | narrative_mention | 各 1 |

没有输出、保存病历正文、药名或患者身份。本次复查只证明确定性清单生成和校验恢复；数据库中失败运行的状态没有修改，也没有重新执行真实能力。

## 根因与修改

`patient_record_facts.py` 的 `CLASSIFICATIONS` 将 `medication_order.order_type` 定义为固定枚举分类，而非逐字转录值。`validate_fact` 保留合法分类，但从 `field_spans` 排除分类字段。该规则同时适用于 PDF 与 HIS 叙述抽取。

`patient_record_his_mapping.py:project_medications` 将叙述 fact 的全部字段复制到清单，却为每个字段仅从 `field_spans` 查找来源。因此合法的 `order_type` 值被复制，其来源必为空，触发 `patient_record_medication_contract.py` 的拒绝。7 条新叙述用药全部命中同一错误。

修复仅为叙述 `order_type` 绑定该 fact 已校验的原文上下文来源，标记 `rule=fact_context_classification`，与 PDF 投影中上下文语义字段有值时绑定原文的规则对齐。药名、剂量、单位、途径、频次、assertion 等字段仍从逐字 `field_spans` 绑定，不以整段上下文补临床字段缺口。

未修改 `validate_medication_list`。`narrative_mention` 仍为 `reference_only`、`needs_review`，导航来源仍不可直接授权引用，也不变成结构化医嘱或实际给药证据。

HIS 清单 `projection_version` 升为 `mda-medication-treatment/v2`，`list_id` 纳入该版本，避免修复后的来源投影沿用旧清单身份。抽取 `MAPPING_VERSION`、generation 与 PDF 的清单身份算法保持原有定义。重新生成 HIS 清单的 entry_id 随 list_id 更新；历史持久化事实/报告没有重写。

## full 消费方检查

| 消费方 | 检查与合成 PG 回归 | 是否另修生产代码 |
|---|---|---|
| 运行上下文 | 同版升级发布后 bind/run revalidate 固定新 generation，mode=full；默认清单只给结构化医嘱，显式 narrative_mention 分区可读参考项 | 否 |
| Source QA | 使用原文快照 fragments，不由 fact 字段生成文本；full 叙述片段可发布 pageless 引用，未交付回执拒绝，实际交付后解析到 snapshot/details 原文 | 否 |
| 逐项材料 | 默认 record.medications 保持医嘱范围并给叙述分区摘要；BoundDocumentInput 预取原文，TableRowAccumulator 绑定对象成功，来源保持原文与实际交付约束 | 否 |

这些入口未发现同类的值/field_sources 映射遗漏。新增测试覆盖真实独立 PostgreSQL 中的同版升级、发布、读取及消费链；模型与检索外部调用使用替身，不依赖私有资料。

## 回归与执行证据

新增 `test_his_narrative_medication_sources.py`：3 项，覆盖混合清单、已知/目录缺口叙述项、来源回原文单元、临床字段缺逐字绑定拒绝、清单分类/临床字段空来源拒绝、locator 身份篡改拒绝。

新增 `test_his_narrative_medication_sources_pg.py`：2 项，覆盖冻结只读清单、summary API、运行上下文、Source QA、默认材料及逐项对象绑定。两个模块加入 `offline_manifest.json` 默认组。

修复前新增单测执行 3 项，其中 2 项因同一 `medication_field_source_missing` 报错，缺临床来源的负例通过；修复后 3 项通过。新增 PG 回归最终 2 项通过。测试编写期间修正了测试导入、返回值及默认分区断言；没有据此扩大生产修改范围。

| 指定检查 | 最终执行结果 |
|---|---|
| `bash scripts/acceptance/run_platform_acceptance.sh` | 1461 项，失败 0、错误 0、跳过 0，exit 0 |
| `bash scripts/test-all.sh` 后端 discover | 13797 项，失败 0、错误 0，套件默认条件跳过 114，exit 0 |
| 同一 `test-all.sh` 的 HMAC pytest | 3 passed，无跳过；脚本整体 exit 0 |
| 前端 `npm run test:patient-records` | exit 0 |
| 前端 `./node_modules/.bin/tsc --noEmit --incremental false` | exit 0，无类型错误 |
| `git diff --check` | 通过 |

首轮完整平台验收执行 1460 项，其中 1 个新增测试模块导入错误、跳过 0；修正测试导入后重新完整执行，最终为上表 1461 项零跳过通过。全量后端的 114 项跳过来自套件自身条件，不能算作已执行通过；没有改测试跳过策略。平台验收满足本次要求的零跳过。

执行环境：`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/<本次独立库>`、`PYTHON_BIN=$PWD/backend/.venv/bin/python`、`FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`；两脚本启用既有 test_env/mock 和网络隔离。

验收日志 `/tmp/hismedfix/acceptance-final.log`，全量日志 `/tmp/hismedfix/test-all.log`，前端日志 `/tmp/hismedfix/frontend.log`、`/tmp/hismedfix/tsc.log`。最终验收及全量的隔离连接日志各只出现对应的本次测试库，非本机网络尝试均为 0。

已删除 `hismedfix_test`、`hismedfix_target_test`、`hismedfix_acceptance_test`、`hismedfix_all_test`，删除前确认无活动连接，删除后 `pg_database` 查询剩余为 0。已移除本次创建的 `backend/.venv`、`agent-runtime/node_modules`、`frontend/node_modules` 软链，主仓依赖保留。

业务库仅执行上述只读复现/复查；没有重启业务服务、真实模型调用、SSH、commit/push。HEAD 保持指定基线；原有未跟踪 `.codex-out/` 保留。当前改动仅两个生产服务文件、两个新回归模块、默认验收 manifest 和本交付文档。

## 交付判定

READY。确定性用药清单问题已闭合，指定检查已执行。按用户安排，合并后的真实病历能力运行由 Claude 在本机验证；本次没有把该真实运行记为已通过。
