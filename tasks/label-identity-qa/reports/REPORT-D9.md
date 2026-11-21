# 里程碑 D9 · 统一识别引用编号

D18 定向验收第 6 题原先漏掉“（S40）”“（S5）”，发布为 insufficient。现在两个编号都能签发，程序回填同版原文，结果为 answered。D15–D18 回放只出现三次变化，均来自这条编号归一规则。

## 改动

基线为 `fix/label-identity-d9` 的 `45d93255e`。唯一改动的生产文件是 `backend/app/services/source_qa_partitions.py`。删除曾经只为 selection_only 加的圆括号特例。两类分项的正文进入解析前都经同一个函数。它识别成对的 `[]`、`【】`、`()`、`（）`，括号内允许单号、列表、区间及其组合。列表分隔符为 `、，,；;`，区间为 `-–—`，随后复用原解析器的列表、区间展开和核验。

已有 `[S1,P2]` 和带“注”的格式仍走原校验。归一前保留会触发现有正文长度或 Markdown 链接校验的输入。紧跟引用的普通圆括注与引用分开，避免转换后被识别成链接。未知或未送达编号走 D7 已有的纠正和最小丢弃规则。

普通分项使用规范化的可点击编号，跨分项出处照原规则标记实际资料。只选引用分项仍通过 `_selection_refs` 检查本分项版次，由程序回填原文。显式 citations 保持其选材优先级。开关关闭的无分区路径沿用原字节与解析逻辑。该旧路径按 R40 复核另立项。

## 回放覆盖

D15、D16、D17 使用磁盘上的完整冻结件。D18 存档是摘要，从验证机按这 8 条 turn_id 只读补取完整冻结件，核对分区、目标、策略和冻结件哈希，并沿用原始模型输出、送达单元和读取轨迹。改前取 `45d93255e` 的解析和渲染函数，改后取本工作区。发布执行真实 `finish` 二次渲染校验，持久化和即时数据库重查使用夹具。真实模型调用 0 次。

| 批次 | 冻结件 | 尝试记录 | 非空原始输出 | 变化 |
| --- | ---: | ---: | ---: | ---: |
| D15 | 18 | 28 | 27 | 0 |
| D16 | 52 | 61 | 61 | 2 |
| D17 | 54 | 56 | 55 | 0 |
| D18 | 8 | 7 | 6 | 1 |
| 合计 | 132 | 152 | 149 | 3 |

另有 D15 第 22 行和 D18 定向第 2 题各一条无模型冻结件。两条均以空分项直接渲染并过 `finish`，结果一致。模型尝试里的 3 条空输出、D17 的 2 条原有解析错误、D15 的 2 条补查请求均保持原状。三处变更外，解析结果、正文、引用、分项、missing 和丢弃记录逐项一致。

### 三处变化

| 冻结键和尝试 | 改前 | 改后 |
| --- | --- | --- |
| D16 `new-partial\|57\|0` 第 1 次 | D1 选择并发布 S114、S115、S112。 | “（S109-S123）”展开，D1 选择 S109 至 S123，最终发布 S111 至 S123。S109、S110 仍未通过原有完整回填校验。状态仍为 partial。 |
| D16 `new-partial\|57\|0` 第 2 次 | D1 选择并发布 S114、S115、S112。 | 同一圆括号区间展开后，D1 选择 S109 至 S123，最终发布 S111 至 S123。S109、S110 仍未通过原有完整回填校验。状态仍为 partial。 |
| D18 `directed\|6\|2` 第 1 次（D17 题单第 38 行） | D1 未选到编号，insufficient，0 引用。 | 选中 S40、S5。回填两处原文及上下文，完整保留“应用强心苷期间禁止静注本品”，状态 answered。签发的上下文编号依次为 S37、S38、S39、S40、S3、S4、S5，二次校验通过。 |

### 格式出现与裸编号

149 个非空原始输出中，139 个含标准单号，共 787 处。16 个含方括号列表或区间，共 28 组。新增归一范围命中 3 个输出、4 组，均在只选引用分项。普通分项的新写法用单测覆盖。

- D17 `new-full\|39\|0` 首次输出有一处裸写的 `S65-S72`。该输出原有 JSON 解析错误，首稿未发布。后续已发布正文未出现这串编号。
- D18 `directed\|7\|1` 的 D1、D2 各一处 `S16/S47`。两处均随普通正文原样显示，未计为引用，改前改后一致。
- Later：让生成侧避免将内部编号写入普通说明文字。用 D18 第 7 题的这两处做回放验收，保留已核实事实和正常引用。

## 测试与纪律

测试使用主仓 venv 和 `PYTHONPATH=$PWD/backend`，已断言加载 D9 工作区。上一轮门禁按主会话停止，最终口径另开回执目录重跑。所有定向 unittest 和 test-affected 均经 `~/.yxdp2/ops/locks/with-tests-lock.sh`。验证机仅只读取数。回退可撤销本批生产改动。

    ~/.yxdp2/ops/locks/with-tests-lock.sh backend/.venv/bin/python -m unittest backend.tests.unit.test_source_qa_contract backend.tests.unit.test_source_qa_field_identity backend.tests.unit.test_source_qa_partitions
    PYTHONPATH="$PWD/backend" backend/.venv/bin/python test-results/milestone-D9/replay.py
    ~/.yxdp2/ops/locks/with-tests-lock.sh scripts/dev/test-affected.sh origin/main --workers 4 --timeout 3000 --report-dir "$PWD/test-results/milestone-D9/affected-final"

定向 119 项通过。回归含四种括号、五种列表分隔符、三种区间连字符、普通与只选引用分项、未知及未送达编号、跨分项和旧版编号、页码和注、外链、裸编号和旧路径。测试含医保计价、检查规程两类通用资料，真实回放含用药。

最终 test-affected 通过。选择 1,162 个后端模块，4 组，有效测试 16,044 项通过、119 项跳过。隔离项单独执行，2 项通过，1 项已登记错误，1 项已登记失败，符合既有记录。总耗时 813.086 秒。回执为 `test-results/milestone-D9/affected-final/summary.json`。

本轮和上一轮终止的选测隔离库及相关连接余量为零。三个临时依赖链接与 D18 完整冻结件副本已清理。复跑 D18 时可用 `test-results/milestone-D9/export_d18.py` 在验证机只读导出后，再运行回放脚本。

MILESTONE_D9_READY
