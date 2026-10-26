# F17 实现报告

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-issuesonly`
分支：`feat/check-runner-issues-only`
基线与当前 HEAD：`491ff26dabc7135a820a5b6b79e354645a8e3ecf`

## 目标与完成条件

默认只解释问题和需人工的格；无问题只交编号，但所有应查格仍须交齐，不能靠隐藏漏答提高完成率。离线验收完成；PG、浏览器走查和真实模型运行按任务约定留给 Claude。

原有耗时链路：每格都生成理由和引用 → 无问题占多数时仍反复输出长对象 → 填格输出量大。本次只减少无问题格的交卷内容与展示，不改依据准备、范围判断、条目拆分、补查检索或对象结论规则。

## 配置与交卷

配置位置为 `output_schema.result_contract.result_scope`，JSON 存储形式 `output_schema_json` 同样支持：

```json
{"schema_version":"check_runner/v1","kind":"check_runner_report","result_scope":"issues"}
```

上面只展示相关字段，原有 scopes/checks 等必填声明照旧。

- `contract.declaration()` 从版本的输出声明读取；`validate_contract()` 缺省补 `issues`，只允许 `issues`、`all`。
- `skill_config.check_runner` 仍只是原有启用标记，没有把结果设置塞入标记。
- 公共 `ResultContract` 模型同步接收、保留该字段；非检查器声明不带该设置。未增加创建助手设置界面。
- 实际运行入口 `run_table_object()` 把声明中的设置同时传给填格和报告生成。填格、消息构建和报告生成函数自身也缺省为 `issues`。

只列问题模式提交：

```json
{
  "findings": [
    {"check_id":"c1","target_id":"u1","explanation":"合成数量超出规定范围","conclusion_code":"issue","unit_ids":["u1"],"basis_ids":[],"pair_ids":[]}
  ],
  "clear": {"u1":["c2","c3"],"u2":["c1","c2","c3"]}
}
```

`findings` 只接收 `issue`、`manual_required`，保留全部原字段和可选 need；无问题和不适用统一进 `clear`。提示、工具结构及逐格要求均已切换；`all` 继续使用原 SYSTEM/TOOL 和 `cells` 格式。

## 完整性、出处与兼容

- `ledger.accept_issues()` 先接收 findings，再接收 clear；只接受应查格。重复交在两边时 findings 优先；无效 finding 也不能借 clear 洗成“无问题”。
- clear 生成模型来源的 `no_concern`，理由、三种引用均为空。未知编号、错误类型不会产生新格。
- 正常交卷漏格仅重问漏格一次；仍缺为 host `not_checked`。原有调用异常重试机制保持不变。
- 只有 issues 的 clear 格跳过来源校验；findings 继续走原 `_validate_sources()`，包含问题引用要求、无效编号降级、F5 资料断言。
- 需人工且带 need 仍调用原 supplement；重判继续使用 findings/clear，可变为 clear，且保留 supplement 来源和统计。重判失败或未交结果仍保留原需人工结果。
- 报告 JSON 保留全部 cells，完整性、计数、对象结论仍用全部格计算。报告标记 result_scope，并在提交时与声明核对。
- 原 `validate_report()` 已允许空字符串理由；“未见可疑须引资料”实际位于 `validate_declaration()`。本次仅在 issues 下豁免该项，all 与旧报告继续保留原依据要求，没有新增或放宽其他校验。
- 历史报告缺少 result_scope 时，校验和展示仍按 all；历史声明缺少字段的新运行则采用 issues。
- 原回归测试的完整交卷夹具显式指定 all，原断言未删减；新增用例单独验证默认 issues。

## 展示入口核实

| 入口 | 实现与行为 |
| --- | --- |
| 单独运行报告 | `RunResultRenderer` 复用 `CheckRunnerReport`；报告和核查清单都只列问题、需人工，加“其余 N 项未见问题” |
| 试填报告 | `TrialPanel` 复用同一报告组件，默认打开核查清单也遵循结果范围 |
| 表格审核对象报告 | `UserTableReviewSummary` 复用同一组件 |
| 批量汇总 | `table_summary` 的总数、未完成数保留全量，展示明细过滤；`CheckRunnerSummary` 加无问题计数 |
| 表格子结果 | `project_for_table` 只投影问题、需人工到 findings，嵌套报告仍保存全量 |
| Chat | 后端 `chat_text`、前端摘要和共享报告组件都遵循结果范围；保留历史、实时流和恢复结果路径 |
| 单独导出与批量导出 | 都进入 `render_check_runner_workbook`；检查结果和核查清单只展示问题、需人工，增加“其余 N 项未见问题”；不为全通过检查项留下空列 |

“其余 N”只数已查无问题，绝不把 not_checked 算入其中。未完成仍显示警告，批量汇总与导出仍保留执行状态、未完成原因。all 和没有字段的旧报告保留全部展示。

## 验证结果

### 后端

标准命令先实际尝试：

```sh
YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX=/tmp/f17-pycache backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_check_runner*.py'
```

受沙箱限制，官方测试隔离启动 Redis 时 `socket.bind` 报 `Operation not permitted`，未进入测试；不能把该次启动失败记作测试通过。

随后用临时离线 harness `/tmp/f17-offline-tests.py` 执行所有 `test_check_runner*.py` 和 `test_chat_check_runner_report.py`：阻止环境文件和 secrets 访问、阻止网络；跳过需要真实 PG 的类，保留应用代码与测试断言，仅替代官方基础设施启动。执行命令：

```sh
PYTHONPYCACHEPREFIX=/tmp/f17-pycache backend/.venv/bin/python /tmp/f17-offline-tests.py
```

**328 项：317 通过、11 跳过、0 失败。** 新增 `test_check_runner_issues_only.py` 的 **15 项全部通过**，已登记 `scripts/acceptance/offline_manifest.json`。

11 项跳过：

- `SnapshotPGTests` 2 项。
- `TrialStatusPGTests` 1 项。
- `TableObjectPersistencePGTests` 3 项。
- `TrialPersistencePGTests` 2 项。
- `TrialPreparePGTests` 2 项。
- `ChatDomTests` 1 项：其内硬编码 tsx CLI 需要沙箱不允许的监听；同一个前端 Chat DOM 文件已换无监听方式单独运行通过。

另回归 `test_skill_brief.py`、`test_general_authoring_service.py`、`test_check_items_contract.py`：**79 项，74 通过、5 项旧检查器 PG 测试跳过、0 失败**。

新增覆盖：配置两种存储形式与缺省值、公共声明模型、真实宿主入口的虚构交卷与签封、全格覆盖、漏格重问一次、重复以 findings 为准、错误编号、clear 跳过来源检查、问题引用与 F5 校验、need 补查与同格式重判、空理由/空引用、模式防篡改、历史报告、汇总完整性、Chat 文本、两条导出入口。

### 前端与静态检查

- `npm run test:table-review` 的 tsx CLI 初次启动因本地管道监听 EPERM 失败。
- 保持该脚本登记的文件列表，逐个改用 `node --import tsx <文件>`：**9 个 DOM 测试文件全部通过**，含新增 `CheckRunnerIssuesOnly.dom.test.tsx`（已登记 package.json）。
- `ChatView.check-runner.dom.test.tsx`：通过，新增 issues 报告场景；原历史回放、实时流、恢复报告和普通文本场景全部通过。
- `run-skill-artifacts.test.ts`：24 通过；`assistantTurnView.test.ts`：40 通过。
- `node node_modules/typescript/bin/tsc --noEmit --incremental false`：通过，无诊断。
- `git diff --check`：通过。

日志在 `/tmp/f17-tests.log`、`/tmp/f17-new-tests.log`、`/tmp/f17-schema-tests.log`、`/tmp/f17-table-dom.log`、`/tmp/f17-chat-dom.log`、`/tmp/f17-typecheck.log`。临时 harness 和日志仅用于本次沙箱验证；正常环境仍用仓库原测试入口。

## 输出长度与 token 节省估算

虚构样例见新增后端测试的 `output_samples()`：8 检查项 × 2 目标，1 个问题、15 个无问题；all 为每格写简短理由和对象编号，issues 只保留问题详情，另外 15 格交编号。两边都用 `json.dumps(ensure_ascii=False,separators=(',',':'))`，无缩进。

| 输出 | 字符数 | UTF-8 字节数 | token 粗估 |
| --- | ---: | ---: | ---: |
| all | 2416 | 3076 | 1009 |
| issues | 253 | 283 | 82 |
| 节省 | 2163（89.5%） | 2793（90.8%） | 约 927（91.9%） |

粗估口径为 ASCII 字符数 / 4 + 中文字符数 × 1.5 + 其余标点字符数。本地没有 tokenizer，以上不是具体模型的实测 token 数，也不构成真实延迟承诺；确定测得的是字符和字节长度。此样例无问题比例高于背景数据，不把其比例直接套到实际批次。

## 交接与范围

- Now：通用检查器默认 issues、all 回归、完整性和出处边界、展示与导出、离线测试与登记已完成。
- Later：Claude 在可连接测试 PG 的环境补跑上述 10 项检查器 PG 测试及相关 5 项旧检查器 PG 回归；浏览器核对单独运行、批量、Chat、试填与下载；用虚构数据做真实模型交卷、漏答和补查重判验证，记录实际输出 token 与耗时。此处未运行，不声称真实调用已通过。
- Not needed：创建助手设置界面、模型/端点/全局策略调整、检索改造、条目拆分变更、大规模性能评测。

只在指定工作区修改项目文件；没有 add、commit、push、branch 等 Git 写操作。未访问配置密钥文件；未改数据库或运行服务。

READY
