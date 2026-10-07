# 表格逐对象 skill 依据核验修复

状态：READY。原始复现、伪引用负例、协调器持久化与仓库根全量均通过。

目标：在 `user_table_review/v1` 的 `call_skill` 模式中，让本对象原始事实与本对象子运行工具交付资料均可支持 finding；逐 finding 分配出处；伪引用仍需人工。

范围：通用结果核验与新 record 依据显示。未修改审核者 skill、业务规则、模型路由、服务或历史运行数据库。没有真实模型调用、服务重启、commit/push，也未读取/打印 `.env`。

基线：`fix/table-basis-record-evidence`，HEAD `b83912a6d0d45a9cf1f93e8441b939f1ac96924f`（含 #713）。原有未跟踪 `.codex-out/` 保留。

## 原因与修复

1. 旧 `_child_basis` 在没有肯定资料引用时回退到全部 `source_refs`。现在只匹配 finding 出现的资料标题/文件名、页码、真实 source 编号或原文片段。带原文时进一步筛选真正包含原文的回执，不再把同页无关切片一起挂入。
2. 旧不合理门禁仅接受工具资料。现在额外对 finding 的事实叙述与本对象冻结 `rows[].fields` 作字面/数值匹配，生成 `{kind:record,row,column_name,value,quote}`；`value` 保留单元格完整原值。不使用其他对象、模型记忆、当前库内容或计算结果补造原始事实。
3. “未能真实返回某资料”“某资料需补查”等是资料缺口描述，不是声称引用该资料；旧代码会误拒。现在按局部语句区分缺口与肯定引用。未知文件、未交付页码/原文、跨对象编号仍拒绝；record 依据不能豁免伪引用。
4. 保留子输出“总体结论”的解析与聚合规则：子结论为不合理时，至少一条对应不合理 finding 依据成立才能保留；无支持、子运行失败、输入缺口、结论缺失/冲突或伪引用则需人工。合理/需人工的子总体结论不由 finding 擅自改写。
5. 单元格数值匹配不把序号或裸数字作为依据；数值字段须出现列名。文本支持原值及多事实单元格中的连续片段，缩写匹配不做医学同义词或单位换算。资料原文匹配只容许空白、显式省略号和 PDF 参考文献上标格式差异；保留其他文字、数值。

## 当前证据与回放

真实运行：`b2caef69-060d-4597-adff-b810090702ae`。只读连接 `pharmacy_review` 后首先执行 `SET default_transaction_read_only=on`，读取 `workflow_v2_iteration_items` 的 `item_index,status,frozen_input_json,result_json`，并按保存的 `child_run.run_id` 读取 `general_runs.output,status`。没有 UPDATE/INSERT/DDL。50 对象中 46 成功、4 失败；46 个子输出与持久化 `result.child_output` 全部逐字一致。

夹具：`backend/tests/fixtures/table-basis-record-replay.json.gz`。数据为用户确认可入仓库的合成虚构处方。保留全部 50 个对象的原始冻结输入、完整持久化 result_json、子输出和状态，gzip 仅压缩存储。

SHA-256：`a0428b2d1b1d8ad5c55126f397f3844449c3d514336bdc590dbd6ea6d9c0e747`。

| 对象/判定 | 修改前 | 修改后 | 依据分配 |
| --- | --- | --- | --- |
| item 0 总体 / 重复用药 | 需人工 / 需人工 | 不合理 / 不合理 | 药名：第5行奥美拉唑肠溶胶囊、第6行泮托拉唑钠肠溶片；第4–7行诊断/临床补充中的同日同时执行原文。该 finding 无 KB basis |
| item 0 适应证 | 合理，33条 KB basis | 合理，0条 KB basis | 只绑定本对象诊断原值 |
| item 1 总体 / 适应证 | 需人工 / 需人工 | 不合理 / 不合理 | 第8–10行诊断原值、第10行兰索拉唑药名；仅本 finding 实际引用的咽喉反流共识第5、10页各一条回执 |

| 全部50对象 | 原持久化结论 | 离线重算结论 |
| --- | ---: | ---: |
| 不合理 | 12 | 27 |
| 需人工 | 34 | 19 |
| 技术失败 | 4 | 4 |

15 个对象从需人工恢复为不合理；原有 12 个不合理全部保留。子总体结论“不合理”的 30 个成功对象中，27 个保留不合理；item 29、35、46 仍因未交付出处/原文或没有支持的对应 finding 而需人工。没有为了恢复数量放过伪引用。

## 验证

修改前新增回放集：6 tests，3 failures、1 error；复现 item 0/1 降级和全部出处错误分配。

最终定向验证：53 tests，全通过（9个新离线核验测试 + 20个逐对象 skill 合同/PG 协调器测试 + 24个通用表格回归）。使用独立 `table_basis_20261008_test`。包括 item 0/1、未知资料、错误页码、伪原文、跨对象编号、有原始事实仍不能放过伪引用、按原文筛选同页切片、数值匹配、无匹配不得借用回执、失败子运行、原始依据经协调器保存。

命令（仓库根）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/table_basis_20261008_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablebasis/backend \
YXDP2_TEST_MODE=1 \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_table_basis_record_evidence \
  tests.unit.test_user_table_call_skill tests.unit.test_user_table_review -v
```

仓库根全量：12920 tests，0 failures / 0 errors，114 skipped，561.049s，进程 exit 0。使用新建 `table_basis_full_20261007_test`，无业务库种子复制。测试引导禁用真实模型及 `.env`，使用私有 Redis 和临时 storage。最终代码定向53项也全部通过；全量启动后新增的回放/协调器测试由该定向集覆盖。

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/table_basis_full_20261007_test \
TEST_ISOLATION_REPORT_DIR=/tmp/table-basis-isolation \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tablebasis/backend \
YXDP2_TEST_MODE=1 \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

前端既有 `UserTableReview.dom.test.tsx` 已通过，新增断言确保 record 依据显示原表行号、列名、原值，KB 仍显示文件名/页码。复用主 checkout 已安装依赖，无 npm install、构建或服务启动；临时依赖链接验证后移除。没有浏览器实测。`git diff --check` 通过。

本机原始日志：`/tmp/table-basis-before.log`、`/tmp/table-basis-targeted-final.log`、`/tmp/table-basis-full.log`；测试隔离记录：`/tmp/table-basis-isolation/`。

## Claude 离线验证

```bash
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/replay_table_basis.py \
  backend/tests/fixtures/table-basis-record-replay.json.gz \
  --output /tmp/table-basis-recomputed.json
```

脚本只读输入 JSON/JSON.gz，输出前后统计、转换计数和逐 finding 依据到本地文件。不连接数据库、不启动模型、不读取 `.env`，也不覆盖输入夹具。支持包含相同字段的另一次只读导出及 `--result-format` 自定义结论映射。跨 child 的 receipt origin 会拒绝。

离线输入必须来自平台已捕获并验证的 child receipt ledger；脚本不持有线上 HMAC 密钥，不声称能独立重验 receipt seal。线上 `capture_child` 的回执封签、子运行身份和拒绝记录门禁保持不变，并由既有 unsealed/foreign 回归覆盖。

已完成的线上对象继续读取历史 result_json，因此不会自动改变页面统计。此任务只提供离线重算，没有历史库回写或重新执行运行。

## Now / Later / Not needed

- Now：通用依据核验、逐 finding 分配、真实持久化回放、离线脚本、必要的 record 显示和离线测试。
- Later：如需更新历史页面统计，另行授权历史结果回写/迁移；当前脚本供只读复核。
- Not needed：业务专用 PPI 判定、改 skill、模型调用、新基础设施、服务重启或部署。
