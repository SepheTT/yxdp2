# 表格逐对象审核：范围附注与对象引用修复

**READY**：指定分支上的两个通用原因已修复，冻结代码离线验收与根目录全量均满足完成条件，两个测试库已删除。

## 冻结目标与证据

目标：只由用户要求的检查项派生对象结论；模型额外观察保留为说明，不推高“需人工”。同一对象原表引用接受数字一致的常见单位后缀和逐字匹配同列单元格的列表；伪造、错误定位、跨对象和资料原文要求不能被放宽。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-scopenotes`，分支 `fix/scope-notes-object-quotes`。开始时 HEAD 与 `origin/main` 均为 `2dbf56c566d904757d570fc05dab7ae3860f6c9d`。原有未跟踪 `.codex-out/` 不属于任务，未修改。执行期间共享 `origin/main` 前进两次（检查时为 `571ae03ff54638e1000c892f5358670204b3ea06`），其中包含另一个工具循环预算提交；本工作树 HEAD 未变，未合并或重置。此报告仅验收指定分支与冻结基线，不代表与后续 main 的集成验证。

业务库使用独立 psycopg 连接，连接后第一条 SQL 为 `SET default_transaction_read_only=on`，随后 `SHOW` 确认为 `on`；仅 SELECT：

| 基准 | parent_run_id | 对象数 | 合理 | 不合理 | 需人工 |
| --- | --- | ---: | ---: | ---: | ---: |
| #2 NSAIDs 联用 PPI 胃保护指征 | a16699aa-1b54-4c39-bcd7-4e4aecdb8b8b | 50 | 4 | 12 | 34 |
| #3 同类重复用药 | cdb72ac9-8e52-4c74-b485-1c9d2ceec145 | 50 | 2 | 6 | 42 |

#2 指定对象的条目索引为 13，保存的子运行 ID 在 `result_json.child_run.run_id`，不是该条目的 `child_run_id` 列。核对保存的 child floor、完整输出和已发布版本说明后确认：

1. 首项“未用 NSAIDs，本项不适用”有 record basis，子运行已核对。
2. 分段器把“补充说明”“依据（本次审核对象原文）”和原表行引用切在判断之外；第 2 项只保留结论、理由，basis_missing。旧 matcher 也未处理带行列定位的 `59岁` 与未加引号的药名列表。
3. 用户要求只检查 NSAIDs 联用 PPI 胃保护指征，模型追加“无 NSAIDs 时 PPI 使用合理性”，明确承认超出用户范围；该项、资料缺口说明和备注仍进入 findings / needs_manual，宿主还扫描完整子输出中的“需人工”，最终将对象派生为需人工。

完成条件：上述真实输出形态的合成回归通过；平台离线验收零失败、错误、跳过，登记新增测试；仓库根全量零失败、错误；删除指定两测试库。

## 变更与边界

- 复用 #705 的 `notes: [{text}] → summary_notes` 说明语义与字段，不新增 Skill、业务规则或平台协议。共享执行提示、通用表格 JSON 合同和预算收尾提示都要求只对用户检查项下结论；额外观察写附注/提示。
- 文本出口按完整编号检查块分离明确声明超出用户范围的观察，以及显式附注/提示/备注，保留全文到 `summary_notes` 和可见附注。结构化出口保留 notes，明确范围外 finding 移入 notes。派生只统计活动 findings；空的范围内检查集合仍不得派生合理。
- 已有明确检查项依据要求和版本说明中的编号条目用于保护范围内检查，不能靠“超出用户范围”声明隐藏。普通范围内资料缺口、拒绝引用、未检查和需人工仍参与结论。没有范围外声明的未知项目保守保留为判断；不尝试用临床关键词或语义猜测任意自然语言需求的完整检查集合。
- 表格消费 child floor 时保留子运行的依据权威，不重新核对并提升历史被拒引用；仅移出范围外观察、重新派生总体结论。子运行失败、输入缺口和范围内降级不被附注覆盖。历史完整输出仍保存在 child_output，未改数据库中的旧报告。
- 共享 `table_finding_evidence.record_basis` 先处理原表行/列定位：数值用 Decimal 确定性比较，只允许列举的常见单位后缀，不换算、不舍入，不把不同显式单位当等价。文本引号保留已有逐字原文片段能力；未加引号的列表每一项必须是该列完整单元格的逐字值。
- 列表支持有行号范围及无行号的列名形式。每条显式引用全有或全无，失败不回落为理由里的真实药名。渲染的对象输入保留实际原表行坐标，嵌套对象保留隔离标记，禁止拼接不同对象。
- 修复分段器，使依据括注、原表行引用留在所属判断中，检查标题与其后结论保持一起，资料原文要求继续作用于该检查项。
- 表格 XLSX 在逐对象页追加“附注（不参与总体结论）”列，保留说明原文；结论条数和需人工原因仍只来自 findings。

这次不变更任何具体 skill / 已发布版本，不做临床标准分类，不声称证据可核对等于临床判断正确。

## 验证记录

新增 `backend/tests/unit/test_scope_notes_object_quotes.py`，登记到 `scripts/acceptance/offline_manifest.json` 的“范围附注与对象单元格引用”。全为合成输入 / 宿主出口与保存结果回放，无真实模型调用、无患者夹具。

覆盖：年龄单位、数字等价、数字改变、未知后缀、不同单位、完整药名列表、缩写/伪造拒绝、行号/列名错误、跨对象列表与拼接拒绝、原表坐标、资料原文硬要求、两项 N/A 加额外需人工观察、范围内需人工/拒引用保留、空检查集合、明确请求项保护、引用或否定句中的范围词、同类重复用药形态、结构化 notes、旧 child floor、旧无 floor 输出、子运行失败、输入缺口、导出说明与结果提交验封。

定向初轮：96 项，1 failure，0 errors，定位为分段后检查标题丢失，资料原文要求未传递；修正后 96 项全过。补充无行号列表和跨对象等边界后的定向运行：101 项全过，3.304 秒。最后增补带引号列表与范围内负面结论回归后，定向运行最终为 **104 项通过，3.370 秒**（29 项新增测试 + 75 项相关既有测试），日志 `/tmp/scope-targeted-final2.log`。

平台离线验收最终冻结轮：**641 项，0 failures / 0 errors / 0 skipped，82.285 秒**，日志 `/tmp/scope-acceptance-final2.log`。首次全量为 13,391 项、0 failures / 0 errors / 114 skipped、622.234 秒；该轮启动后曾补充边界修复，因此只作中间证据，未作为最终全量验收。已确认该库无活动连接，DROP 后由 test bootstrap 重建。最终冻结代码根目录全量：**13,395 项，0 failures / 0 errors / 114 skipped，613.746 秒，退出码 0**，日志 `/tmp/scope-full-final.log`。114 条跳过的完整原因集合与首轮一致，本次没有新增跳过。

命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/scope_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/scope_full_test \
PYTHONPATH="$PWD/backend" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

测试 bootstrap 忽略 `.env`、mock 模型、关闭 registry 路由、使用临时存储和独立 Redis，限定 PostgreSQL 为显式本机测试库，并阻断非本机目标与运行中 Redis/Qdrant 端口。最终隔离日志核对：

| 运行 | 日志目录 | 记录的数据库目标 | 连接记录条数 | 非本机/受保护端口拒绝日志 |
| --- | --- | --- | ---: | ---: |
| 离线验收 | `/tmp/scope-acc-final2-isolation` | 仅 `scope_acc_test` | 2,411 | 0 |
| 根目录全量 | `/tmp/scope-full-final-isolation` | 仅 `scope_full_test` | 8,672 | 0 |

全量 114 条跳过（26 个不同原因）按条件归并如下，均为既有跳过，不能算作执行通过：

| 条件 | 条数 |
| --- | ---: |
| 可选 PostgreSQL 集成开关 / 专用测试条件未启用 | 61 |
| 私有历史病历、原始 PDF/OCR/回答包或外部模型捕获 / 冻结快照未随仓库交付 | 37 |
| 已退休 Python Default Agent 路径 / 旧 Skill 创建工具合同 | 12 |
| 沙箱不能读取 `ps lstart` 主机进程元数据 | 2 |
| 未启用真实 Docker 镜像 smoke | 1 |
| 未配置编译后的 Node projection | 1 |

结束清理：连接 `postgres` 维护库，分别确认两个指定测试库活动连接数为 0，执行 `DROP DATABASE scope_acc_test` 和 `DROP DATABASE scope_full_test`；随后查询 `pg_database` 两名称结果为空。未使用 FORCE、未终止业务连接。测试库清理已完成。

8 个代码/测试/清单文件的最终 SHA-256 与全量启动前记录全部一致；`git diff --check` 通过，HEAD 保持原 SHA，无新增非任务文件。没有 commit/push。

## 文件范围

- backend/app/services/evidence_floor_service.py
- backend/app/services/table_finding_evidence.py
- backend/app/services/user_table_review.py
- backend/app/services/common_result_exit_service.py
- backend/app/services/tool_loop_budget.py
- backend/app/services/table_review_export_service.py
- backend/tests/unit/test_scope_notes_object_quotes.py
- scripts/acceptance/offline_manifest.json
- tasks/platform-capability/prompts/scope-notes-object-quotes.report.md

## Now / Later / Not needed

Now：两个通用原因的最小修复、合成负例与正例、指定离线和全量验证、隔离库清理。

Later：真实模型复跑及药师复核才能确认“需人工”比例变化；本任务未获准调用真实模型，基准统计没有被改写或当作修后效果。自然语言中未明确声明范围的新增观察仍保守保留，不做领域语义推断。

Not needed：新基础设施、修改具体 Skill、业务库写入、服务重启、模型/部署策略修改、commit、push。未读取或打印 `.env`，未使用或配置禁用模型。

## 冻结文件 SHA-256

最终全量运行前记录，结束后逐一重新计算，全部一致。报告本身因补充结果而不纳入代码冻结哈希。

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/services/common_result_exit_service.py` | `bddabfcf53ac900af45a2954fb229edfcefd3b009bd7222942b73727935bf7b9` |
| `backend/app/services/evidence_floor_service.py` | `2e535001aed7f20c95f8fab0335645896e4282a9d3473a393da5d02c4a44cddb` |
| `backend/app/services/table_finding_evidence.py` | `1d8313f94ec347989341cbe5e2097aebd8b58eef438b0d747ab1b259afd263b8` |
| `backend/app/services/table_review_export_service.py` | `f13161b03cc41b99bbced2a500f3758b72b9d4818ecef8bbc4eb7461cc36369c` |
| `backend/app/services/tool_loop_budget.py` | `49c1af81fffd797f174217c880b82ae4de3ba6fc0eba815b570e8ecc9b6149da` |
| `backend/app/services/user_table_review.py` | `f15d24232cffe55a7cdef5fcb2717b47931522c999865b7de03c9420356ac968` |
| `backend/tests/unit/test_scope_notes_object_quotes.py` | `45d4a1041709790c6bc48b98932175a1dffc56d590fc260947f5c85ccbe8544d` |
| `scripts/acceptance/offline_manifest.json` | `db5dd6c8ba26df813a2728f241e9af62fb221c516b2c10dcf9c4f2124875c435` |
