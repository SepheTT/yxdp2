`e278dcc24`，基底 `main 8a9a0b57d`；隔离库 `pharmacy_review_textsupp_rebase_test`。

| 验证 | 实际结果 |
|---|---|
| 后端标准全量 | 15,346 tests；3 failures；0 errors；106 skipped |
| agent-runtime build | 通过；构建后 dist Git 差异 0 |
| agent-runtime 全量（并发 1） | 322/322 通过；0 失败；0 跳过 |
| 前端 tsc --noEmit | 通过，退出码 0 |
| Editor DOM | 通过；既有交互及 11 + 7 + 8 组回归通过 |
| Radix DOM | 5/5 通过 |
| 前端 npm run build | 通过，退出码 0 |

旧失败逐条实测对照（main 定向复跑 13 tests，3 failures，0 errors；其中启动 DDL 11/11 通过）：

| 失败项 | 本分支 | main 8a9a0b57d | 结论 |
|---|---|---|---|
| `CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`（缺货药注射液 / OTHER） | FAIL | FAIL | 同一断言差异 |
| `CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool`（无关药片 / REQUEST） | FAIL | FAIL | 同一断言差异 |
| `TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope` | FAIL | FAIL | 同一断言差异 |

结论：三条 main 既有失败仍在；rebase 新增失败 0。产品代码修改 0，提交 0；未读取本机 .env/secrets，未启停主栈，未写禁用库。

[本轮日志与计数](rebase-verification/results.json)。

READY
