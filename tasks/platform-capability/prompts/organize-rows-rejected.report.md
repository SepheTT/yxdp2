# 整理文档→表格：真实运行拒绝、下载与读交约束

READY — 修复完成，指定平台验收与仓库根全量通过；两个测试库已删除。

## 目标与边界

在 `fix/organize-rows-rejected`（起点 `040a24ff9174b6be43ecf29fda25b3072b77ed93`）修复现有宿主表格路径：实际交付原文可核验；压缩不撤销资格；伪造仍拒绝；部分结果有可下载 Excel；连续已读未交不超过两次，除非显式确认该范围无条目。

业务库仅 SELECT，连接后第一条执行 `SET default_transaction_read_only=on`。未调用真实模型、未重启服务、未读或打印 `.env`、未修改业务数据、未 commit/push。保留原有未跟踪 `.codex-out/`。不修改 Skill/版本/包、全局模型策略或数据库结构。

## 已核实的根因

真实运行 `f4f69e34-9527-4b8d-8b87-8355aef9ae06`，Skill `3e1eb5ac-6b62-486f-903e-2e3448e148f0`，版本 `2b4f9001-abf2-4b96-b9c8-ccb0380b509f`，文档 `9db1470a-3de1-41d9-a100-9040d0f11433`：214035ms、success、24 次读取、4 次 append、3 次压缩、8 行、output_truncated、最后依据第4页、交付到第25页。

**8 行依据不是逐字 quote 匹配失败。** 每行 floor 已有一条 accepted basis；全部 rejected_citations 都是 `child_visible_citation_rejected`，由 cells 中的书名页码触发。打印标题“临床重症与药学超说明书用药专家共识（2025版）”与登记文件名“临床重症与药学超说明书用药专家共识·2025版.pdf”格式不同；旧标题 matcher 未等价处理括号/中点。第1行 `src11-b29a8104ae23` 对应的 KB 原文单元长250字，正文和有效性/推荐/证据等级在同一单元；chunk_text 与 evidence_text 相同。该实例并未跨单元。不能把预设的跨单元假说当成实际根因。

**Excel 已经落盘。** `output_artifacts_json` 登记 `整理结果.xlsx`，持久路径实际存在，大小10155字节；completion 的 persisted_count=1。`output_file_name` 为空是另一路旧字段，当前宿主使用 artifacts 登记并通过带运行 ACL 的 `/api/v1/chat/artifacts/{run_id}/{path}?download=1` 下载。两个运行详情呈现路径此前都只展示名称，缺少下载动作；修复直接接现有 API，不新增第二套文件存储或伪造 file_id。

**压缩未撤销登记。** compact_history 仅改模型历史，不改 host registry。但通用表格 qualifier 原来只匹配 source_ref 的单个 bounded excerpt：同次连续单元引用会失败；登记 excerpt 的4000字上限和同一 locator 的幂等复用，会让长文本尾部/后续读取片段与实际交付窗口不一致。这两类缺口以合成正文回归修复，不声称它们导致了该运行的8行拒绝。

**提醒无法约束续读。** 4 次 append 中只有前两次新增3行/5行；后两次 start_row=8、rows=[] 被旧工具拒绝（无显式无条目确认协议）。这也说明必须提供无条目的合法确认路径，而不能只封锁读取并诱导编造行。#748 的 system 提醒仅在下一次模型请求中出现，没有 dispatcher 阻断。真实运行读远后才交、最后输出截断。既有行与原始依据应由宿主保留，续读资格由已保存新行或显式无条目确认推进。

## 最小改动与验收指标

- 共享标题 matcher 仅等价处理空白、括号、中点，保留全部词语与年份；改年份、文档或页码仍需人工。
- TableRowAccumulator 保存每次 read_skill_kb_section 实际返回的文本窗口，在压缩之前复制且不撤销。未知/未登记单元成为连续性断点。同次、同文档、同页、连续单元逐字引用可拆成每个真实来源的 basis；跨读取、跨文档/页、乱序、跳过正文仍拒绝。长文本尾部和同 ref 后续实际交付片段按已返回窗口核验。
- 连续两次读取后 dispatcher 返回 `table_submit_required`，不执行读取、不消耗 continuation、不推进阅读范围。保存新行后解锁；幂等重放或失败不解锁。无条目用 rows=[] + no_entries_reason 显式确认并留 trace，防止为了开锁编造行。约束仅作用于现有表格合同，普通问答/病历不受影响。
- 正常及执行中断收尾都保留宿主 Excel 导出，持久化产物为空则失败，不能报 success。部分交付仍包含“整理状态”和“阅读范围”sheet。
- 两条运行详情呈现路径添加下载按钮，使用已有带认证/运行 ACL 的 API；显示下载失败并允许重试。旧运行的 artifacts 也可立即通过修复后的页面下载，无需改业务库。

## 验证记录

新模块 `backend/tests/unit/test_organize_rows_rejected.py` 已登记到平台离线 manifest；使用合成正文与隔离 PostgreSQL，包含真实 reader→append→compaction→truncated closeout→持久文件→现有下载 endpoint，以及忽略提醒、伪引用、丢失持久产物阴性。生产修改前6项回归为3 failures / 1 error，证明标题、跨单元、长尾/复读与缺少硬门的问题可重现。

首轮平台509项，7 failures / 0 errors / 0 skipped；旧测试模拟模型只读不交，更新为显式响应宿主门或验证被阻断；不放松生产门。定向35项中间轮2个预算/请求数旧断言未更新，后续修正。上述中间结果不计作最终验收。

前端实际页面 DOM：11场景通过，覆盖 execution_view_v1 开/关、部分Excel下载及失败重试、既有汇总与普通运行；tsc --noEmit --incremental false 退出0。无真实浏览器验证。

最终平台：**512 项，0 failures / 0 errors / 0 skipped，69.574 秒，退出0**。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/org3_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
bash scripts/acceptance/run_platform_acceptance.sh
```

仓库根完整后端：**13,266 项，0 failures / 0 errors / 114 skipped，603.649 秒，退出0**；实际通过13,152项，114跳过项为既有 opt-in/外部夹具与环境条件，不计为通过，不为本任务添加跳过。

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/org3_full_test \
TEST_ISOLATION_REPORT_DIR=/tmp/org3-full-isolation \
PYTHONPATH=backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

根目录另执行 HMAC proxy unittest：3项全过，0.028秒、退出0。前端 DOM 命令 `node --import tsx src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx`；类型检查 `node node_modules/typescript/bin/tsc --noEmit --incremental false`，均退出0，复用主 checkout 已有依赖，未安装依赖。

全量连接审计的数据库名称集合只有 `org3_full_test`，nonlocal-attempts.log 为0字节（测试过程未尝试外网或业务Redis/Qdrant端口）。所有测试进程结束后在维护库执行 `DROP DATABASE org3_acc_test` 和 `DROP DATABASE org3_full_test`，pg_database 查询确认两者不存在。未对业务库执行 DROP/UPDATE/DDL。

13个受测生产/测试/manifest文件与冻结哈希完全一致，HEAD/分支未变，`git diff --check` 通过。最终证据：`/tmp/org3-acceptance-final.log`、`/tmp/org3-full-final.log`、`/tmp/org3-dom.log`、`/tmp/org3-tsc.log`、`/tmp/org3-proxy.log`、`/tmp/org3-full-isolation/`、`/tmp/org3-frozen-hashes.json`、`/tmp/org3-testdb-cleanup.json`。未 commit/push，未发布/部署，未重启或重跑真实模型。

## Now / Later / Not needed

Now：上述根因修复、合成形态回归、指定平台与根目录全量、删除两个测试库。

Later：用户另行授权真实模型运行后的准确性/全书条目穷尽验证；本次不把离线合成验证表述为真实模型表现或延迟改善。

Not needed：修改业务库旧运行、重写 Skill、增加服务、改全局模型、新增文件存储协议、commit/push/部署。
