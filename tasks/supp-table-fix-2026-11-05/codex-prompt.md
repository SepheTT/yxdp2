工作区：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-suppfix（分支 fix/supplement-table-continuation，基于 main cd051ac30）。只在这个工作区改动。

禁止：不要读取或打印任何 .env 或 secrets 文件；不要 ssh/scp；不要启停本机主栈（3000/8000/8090/8091）；不要写 pharmacy_review 库；不要提交。

## 问题（生产已发生，已止损）

正文补录（PR #1298，text_supplement_service.apply_confirmed → structure_repair 重建）在中间机真实生效后，含**跨页续表**的说明书，续表那几行切片丢了续表衔接：
- 补录前：'表题：表 5: EINSTEIN CHOICE 研究中的出血事件 *（续）\n表格行：参数: 致死性出血；利伐沙班 … 10 mg …'（带上一页表题和列名）
- 补录后：'表格行：致死性出血；0；1 (<0.1)；1 (<0.1)'（没有表题，没有列名，search_text 变成“在该表格中…”）
受影响 3 份：36e3afa1 利伐沙班、62de9eed 丙酚替诺福韦、86dbc083 去氨加压素。其余 40 份补录资料逐份比对无表格变化。已在两机用补录自带的版本退回恢复。

真实证据（中间机导出，只读使用，可做测试夹具）：
- tasks/supp-table-fix-2026-11-05/evidence/middle-export-3docs.json：每份 before/after 两个版本的 document IR bundle（不含 raw_ocr_payload）、retrieval projection 行、全部 retrieval_chunks 行、structure annotation 行和 artifact（document_structure_rules/v16）、text_supplement repair 行（含 operations）。
- tasks/supp-table-fix-2026-11-05/symptom.md：差异摘要。

用户规则：补录进去的东西与正常切片完全一样，**补录不能让原有内容的切片、检索、问答变差**。

## 要求

1. 先查清根因，写明证据链：续表衔接（表题/列名继承、“（续）”）是在哪一步、按什么条件判定的（IR 块顺序/页序/相邻关系/annotation 绑定 IR hash 等），补录后的 IR 在哪个条件上不再满足，为什么。逐份说明 3 份各自的触发点（例如补录块的 order_index/页位插到了两段表之间、restore_heading 改了块类型、块 ID 或 hash 变了导致 annotation 关联失效等——以实际为准，不要猜）。
2. 对照 main 上普通重建（同一份 IR 不补录、走同样的重建路径）是否保留续表衔接，确认是补录路径引入的问题还是重建路径本身的问题。
3. 按根因修，不打补丁：补录后的 IR 走重建，续表衔接结果必须与未补录时一致（除非补录确实把文字插在两段表之间——那种情况要说明原图是否真的如此、应如何处理）。不得放宽续表判定去“碰巧通过”。
4. 回归测试必须用 evidence 里的真实 IR：对 3 份，用 before IR + 对应 repair operations 走 apply_operations → 重建切片（离线，可桩 embedding/Qdrant），断言续表行的 evidence_text/search_text 与 before 中对应行一致（补录新增块除外），并断言补录新增内容仍在。再加一条通用断言：对补录前后的切片做差集，除补录新增/改动块所在切片及其相邻边界外，其余切片 evidence_text 不变。
5. 检查是否还有其他“依赖块相邻/顺序/ID”的派生结果会被补录打断（章节路径、表格脚注、图注、跨页段落合并等），列出并说明改没改、为什么。

## 验证

- 新建测试库 pharmacy_review_supptable_test（已授权，可删可重建）；
- 正文补录相关后端测试全部过：backend/tests/unit/test_text_supplement_*.py 以及你改到模块的测试；
- 若改动触及共享的切片/续表/结构标注模块，跑后端全量：PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'，给真实数字，与 main 既有 3 条失败（CatalogPg ×2、PiAndSpecializedIngress ×1）对照；
- 前端若未改则不需要。

## 产出

tasks/supp-table-fix-2026-11-05/report.md：根因与证据链、修法与为什么、每份触发点、第 5 条清单、测试名与真实结果。最后一行单独写 READY 或 NOT READY。
