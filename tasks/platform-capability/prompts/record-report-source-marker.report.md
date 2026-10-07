# 病历报告引用标记小修

状态：READY。平台离线验收和仓库根全量均通过，两个测试库已删除。

## 目标与范围

目标：新病历报告路径中，引用格式差异不得把有已核实患者事实的问题整条移除；正式依据仍只能来自本运行合格且实际交付的回执。

worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordmarker`；分支：`fix/record-report-source-marker`；基线/当前 HEAD：`040a24ff9174b6be43ecf29fda25b3072b77ed93`。开始时仅有已有未跟踪 `.codex-out/`，未改动。

## 真实证据与根因修正

业务库每次连接后第一条语句均为 `SET default_transaction_read_only=on`，随后确认 `SHOW default_transaction_read_only = on`。

- skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`；版本：`bf5d7eac-a532-4f0f-8fd6-24c0ad575862`。
- s4：`a9fe06de-7141-430b-ab35-8e2879fe1c5f`，快照为 `bound_document_v1`。正式 `issues=0`；`gaps.removed_issue` 保留一条问题；拒绝为 `issues[0] / issue_invalid_placeholder_or_text`。问题正文有四处 `[[source:...]]`，两条 `basis_refs` 无拒绝记录。
- 同版本 s1：`2403c2d0-f2d1-451d-9ca6-f4d8bc000f28`，同样为 `bound_document_v1`，正式 `issues=2`，报告 `rejections=[]`。

**实际直接触发拒绝的不是双中括号标记，而是 reasoning 中的 `参考 {basis:src1-ef275f5da19f, src2-ef275f5da19f}`。** 当前 `TOKEN` 只接受一个不含空白的 ref；合并写法残留大括号，`_issue_text` 返回 False。原 problem（含标记）、trigger、recommendation 均返回 True。`skill_defined_scope` 分支因该结构错误把整个 issue 移到 gap。

指令冲突也成立：

1. #740（提交 `c586633c74`，合并 `09f95d30c`）在 `_build_tool_runtime_prompt` 的无沙箱分支增加“每个判断附标题、页码、逐字原文及 `[[source:...]]`”规则；只有表格报告排除条件，没有病历报告条件。
2. `_append_generic_kb_marker_prompt` 还追加同类句尾标记规则；此指令早于 #740 已存在（`a47409f334`），也未排除病历报告。
3. 病历自身 JSON 合同要求 `fact_ids/basis_refs`，新路径还要求 issues 不重复摘录原文。两套表达指令进入同一模型请求。现有落库 trace 不能证明模型生成合并占位符的内部原因；代码可以确定其收到的规则存在冲突。

## 最小修复与依据边界

- `deep_agent_tool_runtime_service.py`：按结果合同 `patient_record_report` 或 encounter 输入声明识别病历报告，在两处提示拼接点排除文字引用规则。报告继续遵守自身 JSON 合同。
- `patient_record_result_contract.py`：仅在既有 `skill_defined_scope=True` 新路径、问题 shape 校验后归一引用。复用已有 `extract_source_markers` 剥离正文标记，将去重 ref 加为该问题的 `basis_refs` 待核验 claim；合并 `{basis:ref1, ref2}` 仅在每个 ref 都已声明且满足单 ref 语法时拆为两个现有占位符。
- 所有 claim 仍通过原 `_delivered_basis`：同 run、registry、scope、owner、channel、实际交付原文及参考附件资格均不放宽。伪 ref、患者原文 ref、跨运行或未交付 ref 被原门禁剔除，并沿用“问题保留、依据未核实、需人工”的语义。未知/残缺占位符、未核实患者事实仍被拒绝。
- 不创建第二套依据验证；不修改 Skill/版本数据、旧报告解析、旧 reader 路由或 L7 路径。旧合同不执行新增归一化。病历类别的冲突提示统一隔离。
- 归一化不修改传入 draft，并在 `audit.reference_normalizations` 记录字段路径；已有业务运行结果不回写、不修复历史数据。

只屏蔽提示无法关闭 s4 已观察到的合并占位符失败，所以加上上述窄范围语法归一；通用 JSON 修复、推测引用和临床规则变更均不需要。

## 验证

新增 `backend/tests/unit/test_record_report_source_marker.py`，登记于 `scripts/acceptance/offline_manifest.json` 的病历验收组。

- 新增回归：8 项通过。覆盖四个正文字段剥离/合并/去重、正确文档页码与交付原文、s4 合并引用、伪造/跨运行/患者原文/未交付引用、无效患者事实、未知或残缺占位符、旧合同行为及两处提示隔离。使用合成患者内容，真实测试库 SQL 与宿主回执/交付/合同逻辑，不调用真实模型。
- 修复前已复现：新回归观察到提示冲突、标记未剥离及合并占位符导致 issues 为空。
- 真实 s4 的只读语法重放：通过 AST 加载上述纯函数，避免启动应用或读 `.env`。原四字段检查为 `True/True/False/True`；归一后均 True，原两条 `basis_refs` 不变，正文标记移除。此验证只证明原问题的语法移除原因已关闭；完整资格/交付门禁由合成回归覆盖，未重跑真实业务或模型。
- 平台离线验收：**511 项，失败 0，错误 0，跳过 0**（64.458 秒）。日志：`/tmp/record-marker-acceptance.log`。
- 仓库根全量：**13,265 项，失败 0，错误 0，跳过 114**（595.133 秒），进程退出码 0。日志：`/tmp/record-marker-full.log`。新增 8 项无跳过。
- `git diff --check` 通过；分支、HEAD 未变，未暂存或提交。

执行命令（均从仓库根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/marker_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/marker_full_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-recordmarker/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

收尾：两个测试进程均成功结束后，从维护库 DROP `marker_acc_test`、`marker_full_test`；执行前连接数均为 0，执行后 `pg_database` 查询两库均不存在。未调用真实模型，未重启服务，未写业务库，未读取/打印 `.env`，未使用或配置 MiniMax，未 commit/push。
