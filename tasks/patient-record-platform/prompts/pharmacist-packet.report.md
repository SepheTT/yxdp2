# 药师抽查包交付报告

日期：2026-10-05（Asia/Shanghai）。结论：**READY**，本次生成与验证范围已完成。

本报告只包含实现、汇总数量、路径和验证边界，不含患者事实、问题正文或引文。

## 目标与范围

药师有空时能打开静态 HTML，逐项对照病历事实和指南原文，打印勾选意见，或填写 Excel。完成条件为：L7 对指定真实清单每个样本选一运行，导出完整问题、原文引用、逐药台账和缺口；PPI 比较器准备好并通过纯合成 60 处方验证。

仓库新增文件仅为生成器、合成单元测试和本报告。原有 `pharmacist-packet.prompt.md` 保留。没有改动生产业务、Skill、模型、数据库状态或服务；没有读取 `.env`，没有调用模型，没有提交、推送或发布。

## 实现

- `scripts/dev/pharmacist_review_packet.py`：独立生成器，子命令 `l7`、`ppi`；不导入应用配置或服务。
- `backend/tests/unit/test_pharmacist_review_packet.py`：16 项合成测试，不接真实数据库、不调用模型。

数据库连接使用固定本地 DSN，连接建立即配置 `default_transaction_read_only=on`，再显式执行 `SET default_transaction_read_only=on` 并检查。查询在 `REPEATABLE READ READ ONLY` 事务内完成，不调用应用初始化、DDL 或修复逻辑。

L7 仅读取 `general_runs.output_object_json`，按 `run_id` 参数化查询。真实清单第一列为带 `-r1` / `-r2` 后缀的样本标识，因此按该明确后缀归并；也支持同一样本重复标识两次。每组必须恰有两次运行，且两份报告的 `encounter_ref` 必须一致。问题数更多者为主运行；同数时取清单较后项，另一运行列为第二运行，不合并问题。

每个样本的 HTML 包含：问题点、触发条件、推理链路、建议，按 `fact_ids` 关联的病历事实及完整原文，指南文档名、页码、完整引文，来源及正文核实状态；另附全部事实，防止遗漏未关联事实。保留原运行的未核实提及标记。逐药台账分为已检查、未检查（含原因）、不适用三组，保留缺失台账、报告缺口和材料覆盖分块缺口。没有引用时明确显示缺失，不补造依据。

HTML 无脚本或外部资源，含内嵌 A4 打印样式。每个问题含同意 / 不同意 / 部分同意的纸面方框及评论空间。Excel 列严格为 `样本、问题编号、问题点、结论、药师意见、备注`；结论保留原建议及证据状态，药师意见提供三选一下拉，意见和备注初始为空。每个问题恰对应一行。

PPI 查询限于给定 `parent_run_id` 和 `profile='ppi_table_review/v1'` 的台账，读取 `frozen_input_json` 与宿主保存的 `result_json.result`。以冻结处方 `fields.serial` 对齐暂定标签的 `序号`，不以 `item_index` 或数组顺序猜配；检查标签完整 1–60、重复序号、条目身份一致性与跨样本匹配。无可靠序号时拒绝导出；未来实际工作流的列映射必须保留 `serial`。

PPI 每行含序号、处方编号、比较状态、Claude 判定与理由、工作流判定与各检查理由、建议、指南引用、药师意见、备注；分歧优先，其次待比较，最后一致，组内按序号排序。缺少条目、待处理及技术失败保留为待比较，不冒充合理结论。宿主保存的结果优先于未同步的台账终态；无 PPI 单列不适用。合成 fixture 模式不连接数据库，HTML 和 Excel 明示合成测试。

## 输出与保护

所有真实内容、合成输出和生成临时材料均限制在 `~/.yxdp2/pharmacist-review/`。拒绝仓库目录、越界路径和符号链接逃逸。目录为 `0700`，文件为 `0600`；每次生成独立目录，不覆盖已有药师填写内容。工作簿内容通过 stdin 传给内嵌构建器；子进程输出不转发。成功与失败的 CLI 输出均仅含数量和输出路径，异常正文不回显。

HTML 转义源文本；Excel 将危险前缀保留为文本，处方编号使用文本格式以保留前导零。超出 Excel 单元格长度上限时拒绝导出，不截断临床内容。Excel 原生冻结窗格、筛选和打印参数由 OpenXML 设置。

Excel 生成依赖 Node 及 Codex runtime 的 `@oai/artifact-tool`，本次验证为 Node `v25.5.0`、Artifact Tool `2.8.59`。运行脚本需 `psycopg`；测试读取工作簿另需 `openpyxl`。未安装或修改依赖。本工作树的 `backend/.venv/bin/python` 已具备所需 Python 库。

## 真实 L7 结果

最终产物目录：

`/Users/ryan/.yxdp2/pharmacist-review/l7-20261004T172006Z-cd732b3e/`

- `sample-01.html`
- `sample-02.html`
- `sample-03.html`
- `l7-pharmacist-review.xlsx`

汇总：6 次来源运行、3 个选定报告、11 项问题、45 条事实、16 项报告缺口、40 条台账；台账含问题关联 13 条、未检查 14 条、不适用 12 条、未见可疑 1 条。台账条数与问题数不是同一计数单位。

11 项问题中有 8 项缺少指南引用，4 项病历引用状态为 partial，4 项正文含未核实提及；这些是原运行状态，不是生成器新增判断。抽查包生成成功不证明临床结论正确或证据充分。

本次不使用真实 PPI 台账，不生成真实 PPI 比较结论。纯合成输出目录：

`/Users/ryan/.yxdp2/pharmacist-review/ppi-synthetic-20261004T172007Z-fc3608fa/`

含 `ppi-comparison.html`、`ppi-comparison.xlsx` 和预览 PNG。合成 60 行：分歧 1、一致 59。这些数量仅为测试设定。合成标签和台账 fixture 存在私有 `synthetic-validation-20261004T171733Z-eed47dfe/` 目录，未进入仓库。较早验证输出保留在同一私有根目录，最终使用上面明确列出的目录。

## 执行与验证

真实 L7 执行命令：

```bash
PYTHONPYCACHEPREFIX=/private/tmp/pharmacist-packet-pycache \
  backend/.venv/bin/python scripts/dev/pharmacist_review_packet.py l7
```

未来真实 PPI 用法（本次未执行）：

```bash
PYTHONPYCACHEPREFIX=/private/tmp/pharmacist-packet-pycache \
  backend/.venv/bin/python scripts/dev/pharmacist_review_packet.py ppi \
  --labels ~/.yxdp2/ppi-gold/claude-provisional-v1.json \
  --run-id <real_ppi_workflow_run_id>
```

本次实际执行的 PPI 命令使用外部纯合成标签和带 `synthetic=true` 的台账：

```bash
PYTHONPYCACHEPREFIX=/private/tmp/pharmacist-packet-pycache \
  backend/.venv/bin/python scripts/dev/pharmacist_review_packet.py ppi \
  --labels ~/.yxdp2/pharmacist-review/synthetic-validation-20261004T171733Z-eed47dfe/labels.json \
  --fixture ~/.yxdp2/pharmacist-review/synthetic-validation-20261004T171733Z-eed47dfe/run-fixture.json \
  --preview
```

实际执行的单元测试：

```bash
PYTHONPYCACHEPREFIX=/private/tmp/pharmacist-packet-pycache \
  backend/.venv/bin/python -m unittest discover \
  -s backend/tests/unit -p test_pharmacist_review_packet.py -v
```

最终结果：**16/16 通过**。覆盖主运行选择与同数规则、实际清单后缀归并、跨病历组对拒绝、HTML 转义、问题原文与缺口保留、零问题、缺失依据、打印意见框、PPI 乱序身份匹配、缺行与失败/待处理/无 PPI、已保存结果优先、重复或未知身份拒绝、只读连接/参数化查询、输出目录与链接逃逸拒绝、异常内容不回显、fixture 不接数据库、Excel 行对应/空白意见/下拉/冻结/筛选/无公式/前导零，以及超长文本拒绝。

针对最终真实产物又从只读 DB 独立核对：3 页各自包含主运行及第二运行；问题与纸面意见框一一对应；49 段病历原文引用、4 段指南引用均完整出现在 HTML；40 条台账原因均保留；Excel 的 11 行样本/问题编号与所选 DB 报告完全一致，意见为空，无公式，文件权限为 `0600`。没有把患者内容写入校验日志。

合成 60 行 PPI CLI 完整导出已执行，复核首行为预设分歧、处方编号前导零保留、全部意见栏为空。两类合成 Excel 均渲染并查看预览；没有对真实患者数据生成或展示预览。HTML 做了结构与源内容核对，未做浏览器实际打印；Excel 未在原生客户端做填写/打印试验。

首次真实加载发现清单不是重复样本名，而是样本加轮次后缀；已据实际格式修正并加入合成回归。首次公式安全测试发现 Artifact Tool 用 Excel 文本引号前缀保存，读取逻辑值不含前导 apostrophe；测试改为核对原字符串和文本类型，且检查全表没有公式，没有改变源数据。

`git diff --check` 通过。未运行无关测试或大规模评估。

## Now / Later / Not needed

- **Now：完成。** 真实 L7 包及空白药师表已生成；PPI 比较器和纯合成验证完成。
- **Later：** 有真实 PPI 工作流运行后，用其 run_id 生成比较包；需确认冻结处方保留了原序号。药师实际填写及临床复核由后续工作承接。
- **Not needed：** 本次不更改事实抽取、证据准入、模型路由、Skill、产品 UI、数据库或部署，不扩大评估规模。

**READY**：可交付药师抽查包；此结论只覆盖生成器与本次导出验证，不是对医学判断的批准。
