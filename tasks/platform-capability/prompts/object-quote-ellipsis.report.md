# 审核对象省略引用修复

状态：READY。分支 `fix/object-quote-ellipsis`，基线及结束 HEAD 均为 `b01daa41d6db3d752343f486916c6ff6d586b15a`（开始核对与 `origin/main` 相同）。没有暂存、commit 或 push。

## 目标与完成条件

本次审核对象原文及实际交付资料中的省略引用，按每段匹配、原文身份与顺序核对；不适用/范围外判断进入通用逐项底线；单次用户原文与表格对象具有相同 record 依据语义。伪造段、错误数字、反序、跨对象/跨文档/跨交付窗口仍拒绝，现有 `require=source_text` 不放宽。

完成条件：合成回归通过；登记新增平台验收；指定两库分别完成平台离线验收和仓库根全量，零失败/错误；删除两库。无真实模型、服务重启、业务库写入、commit/push、skill 资产修改、`.env` 读取或打印。

## 当前证据与根因

使用独立 psycopg 连接业务库，连接后第一条语句为 `SET default_transaction_read_only=on`，随后 `SHOW` 确认为 `on`；只查指定运行、迭代结果、版本依据配置。

- 批量 `b6c4c89e-2dfd-4340-ac47-5973770d67a6`：查得 50 个迭代对象，`result_json.result.verdict` 为 12 不合理、38 需人工；38 条需人工结果均含“不适用”。逐项 review reasons 中 `basis_missing` 文案出现 110 次，`summary_unsupported` 17 次，`item_manual` 109 次。这些是逐项次数，不是对象数。
- 单次 `d812f254-e2ec-4461-b0f0-d23ff809f5ec`：输入为 9 行处方文字；持久化 floor 的 `original_output` 含药品省略引用及诊断引用。原 floor 未生成两条“不适用”结论的 finding，却把后续说明拆成无依据判断，总体出现 `summary_unsupported`。
- 只读原文重放：单次示例的省略依据行现得到 5 个 record basis、0 拒绝；38 个人工子运行共 4 行显式对象省略依据，最终 4 行均可核对。中间版仅 2 行通过；另 2 行包含跨输入多行的字段标签、剂量/频次和补充医嘱，促使保留宿主原始输入段落。该重放仅核对依据行，不重算业务结论、不写回历史结果。
- 对应审核者版本 `9755b8b4-ed2c-4114-8d78-8a8560e6095b` 的 `skill_config_json` 未声明 evidence_requirements、conclusion_terms 或 conclusion_format。没有修改该版本或其专业口径。

因果链有三个环节：

1. `record_basis` 排除独立依据行；保留的其他行也只找最长字面片段，未校验显式对象引用的所有段，真实药名可掩盖伪造后段。
2. `_quote_supported` 把省略符当普通字符；`child_basis` 虽按省略号拆段，却各段独立寻找，缺少顺序约束。仅调整字符相似度无法修复身份与顺序问题。
3. 单次输入已通过 `original_records` 进入底线，并非输入丢失；`_judgement` 不识别不适用，`_sections` 将含判断词的理由/说明另拆成检查，造成有原文的真实检查未被核对。

## 实现

- 共享 `_quote_spans` 按 `…`、`……`、`...` 拆非空段，逐段在前段结束之后匹配。每段保留既有排版归一化、至少 90% 字符匹配与数字核对；短段只准精确匹配。数字核对限定在该段匹配跨度内。
- 显式“审核对象原文”引用全部校验；任一引用/段失败，record basis 为空并登记 `record_quote_not_in_input`，不再回退到真实药名片段。同一冻结行的字段可按原顺序组合；跨行引用只用 `original_records` 保留的本次输入原文段落或同一冻结对象。嵌套对象、对象列表及文字中的嵌套 JSON 各保留独立段落，绝不将展平后的不同对象 rows 拼起来。已有段落在重复通过出口时保留；补充材料 rows 不会被自动并入原始输入段落。
- 资料引用整条交给同一 matcher；只允许单一 excerpt，或宿主已经记录的同一交付窗口中同文档、同页的连续单元。窗口跨单元仍只准逐字匹配，不新增跨单元模糊匹配。
- 将“不适用、范围外、超出审核范围”加入底线判断词；检查项的依据、理由和说明留在本检查内，仍隔离不同检查的依据。
- 通用文字出口和表格原有校验入口均保留拒绝记录；`qualify_basis` 与现有 `source_text` 要求未变。不适用遇到已声明资料要求时同样不能用 record 替代。

## 回归与验证

新增 `backend/tests/unit/test_object_quote_ellipsis.py`，使用上述真实输出形态的合成处方，不保存患者/处方标识或业务库数据，已登记平台验收“两类依据与伪引用”。覆盖三种省略符、全部段校验、数字错误、反序与重复、对象字段组合、跨对象/文档/读取窗口隔离、同窗口支持、单次文字真实 `submit_result` 出口、总结派生、范围判断、finding 隔离、资料要求与模型主动人工结论保留。

修复前新增首批 20 项：12 个失败断言（其中包含子测试），成功复现。首次定向轮次还记录 1 个实现缺陷（分字段短剂量段）和 1 个误写的测试模块名；分别修复行值组合并改用实际模块 `test_document_table_result`。中间版定向 103 项通过，失败 0、错误 0（`/tmp/object-quote-focused-final.log`）。补充跨行、嵌套对象和对象原文导出兼容验证后，新增现为 23 项；跨行版新回归、共享底线与总结一致性合计 66 项通过（`/tmp/object-quote-passages-focused.log`）。

平台首轮 562 项，失败 1、错误 0、跳过 0（`/tmp/object-quote-acceptance.log`）：原有 `test_positive_item_keeps_bullet_reason_and_record_basis_together` 的“原剂量80mg”字段描述被按整句引文拒绝。根因是无引号描述与原文引用混为一类；仅限定无引号的省略引用进入新整条校验，普通字段描述沿用原 labelled-fact 规则。新增 21 项与原总结一致性回归合计 29 项通过（`/tmp/object-quote-final-fix.log`）；中间版平台 562 项全部通过（`/tmp/object-quote-acceptance-final.log`）。其全量轮次因真实原文重放发现跨行遗漏而主动中断（`/tmp/object-quote-full.log`，KeyboardInterrupt），不计为验收；中断测试库已确认 0 连接后删除。

最终平台离线验收：**564 项，失败 0、错误 0、跳过 0，退出码 0**，69.901s（`/tmp/object-quote-acceptance-passages.log`）。

最终仓库根全量：**后端 13318 项，失败 0、错误 0、跳过 114**，599.219s；**HMAC proxy 3 passed**，0.09s；`scripts/test-all.sh` 退出码 0（`/tmp/object-quote-full-final.log`）。新增 23 项均在最终全量中通过；既有跳过保留，不将跳过描述为通过。

隔离日志：平台 2207 次连接全部为 `ellipsis_acc_test`；全量 8467 次连接全部为 `ellipsis_full_test`；两个进程的外网连接尝试日志均为 0 行。日志目录分别为 `/tmp/object-quote-acc-passages-isolation`、`/tmp/object-quote-full-final-isolation`。业务证据另由前述显式只读连接读取，不经测试进程访问业务库。

结束后，维护库先确认两测试库连接数均为 0，再分别执行 `DROP DATABASE ellipsis_acc_test`、`DROP DATABASE ellipsis_full_test`；查询 `pg_database` 确认两名称均不存在。没有强制断开业务连接或变更数据库配置。

最终 `git diff --check` 通过；原有 `.codex-out/` 保留。任务文件共 6 个：

- `backend/app/services/table_finding_evidence.py`
- `backend/app/services/evidence_floor_service.py`
- `backend/app/services/user_table_review.py`
- `backend/tests/unit/test_object_quote_ellipsis.py`
- `scripts/acceptance/offline_manifest.json`
- 本报告。

最终执行命令（均在本 worktree 根目录）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ellipsis_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/object-quote-acc-passages-isolation \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ellipsis_full_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/object-quote-full-final-isolation \
bash scripts/test-all.sh
```

## 范围与限制

Now：共享匹配、显式对象引用、单次/逐对象底线识别及离线验证。

Later：真实模型输出遵循率与临床语义准确性；本次不启动真实运行。

Not needed：更改专业规则/skill、放松 source_text、写回历史结果、部署、模型或基础设施调整。

历史输出中的模型主动“需人工”及其他无依据判断继续保留，不能将 38 条全部宣称自动转为已核对；本次证明的是引用与底线识别缺陷修复，不是临床结论正确性或历史批量结果已改写。
