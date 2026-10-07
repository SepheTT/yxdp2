READY

# Small Batch 2

工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-smallbatch2`；分支 `fix/small-batch-2`；基线 `e6b0395d5`。保留原有未跟踪 `.codex-out/`。不修改具体 Skill/版本。

完成条件：总体/逐对象结论不得掩盖逐项需人工、已降级或不合理；纯调用审核者的流程按其冻结已发布审核者检查参考绑定；表题不采用已证实的页边套话，恢复有结构依据的跨页续表；新增两类配置可选的真实验收检查并用 mock 自测；指定离线验收及根目录全量测试零失败/错误，最后删除两测试库。

## 1. 总体与逐项结论

只读核对运行 `57644591-d794-4d38-a0b8-8b0db71d439d`：正式输出首行仍为“总体结论：合理”，正文存在需人工核实；保存的 floor 只有一条 `text_answer`，状态“已核对依据”。根因不只是模型首行：默认词表没有识别正向总体/逐项结论；整个回答有一个有效出处，就进入文本答案的依据审计，未派生逐项总体结论。已有 SUMMARY_LINE 路径还只判断“存在任意支持项”，忽略其他项降级。

修复 `evidence_floor_service.py`：识别总体行及明确正向逐项结论，保持同一项的理由/依据 bullet 连在一起；总体按逐项结果改写并保留原输出审计，注明平台派生原因。逐项存在需人工/已降级时，不保留“合理”；已核对的不合理项同样阻止“合理”。结构化 findings 的总体字段按本对象子项派生，不借用另一个对象的依据。独立无答案提示、问候、一般 QA 仍走原有边界；引用原文及否定“不合理”不当成正式不合理结论。

修复 `user_table_review.py`：逐对象聚合检查全部子项及子输出中的需人工表述，兼容历史 floor 漏识别的情况；有正式已核对不合理项仍可聚合为“不合理”，其他未能确认的对象保留需人工。采用正式输出的已改写总体结论，同时保留历史原输出的提取后备。

批量 `c73c6683-b777-402e-b11c-b2f01f37c729` 的实际 50 个保存对象为 30 需人工、20 合理，并非全部需人工；20 个合理对象中 18 个子输出含需人工表述。原 floor 没有把这些表述识别为降级，故仅检查 `needs_manual` 不足。已补此回归。PPI 冻结合成回放的第 4 个对象也含来源冲突、逐项需人工；旧测试要求提升为合理，现改为保留需人工，原始证据夹具未改。

单次保存输出离线回放：首行从“总体结论：合理”变为“总体结论：需人工（平台按逐项结果改写总体结论，避免总体合理掩盖逐项问题。）”。没有回写历史运行。

## 2. 发布参考绑定

只读确认版本 `03522e8d-3dcb-43a3-9027-f7edb5210688` 是 `user_table_review/v1` 的 call_skill 批量，冻结调用审核者 `56f9da0c-8f61-4d81-87ea-db9159791c29` / `d70240af-27cb-4555-a447-77ee4ac78828`；审核者有 2 个 enabled/reference 绑定，父流程无绑定。

根因：发布只数父 Skill 绑定，旧豁免仅针对一个固定病历 wrapper。修复 `skill_service.py`：纯编排流程递归查看 skill 节点，对照冻结依赖及当前已发布精确版本，检查所有被调用审核者的启用参考绑定。每个审核者都须具备绑定；缺失时警告明确指出审核者。含自身 LLM/检索、依赖未冻结/漂移/失效的流程保留自身要求；不按一个 mode 标记直接豁免。

回归覆盖：精确冻结已发布审核者、依赖缺失/漂移、自身推理、调用者不绑定但审核者绑定、审核者不绑定时仍警告。旧固定病历流程的“无条件免警告”测试按新规则更新。

## 3. 表题污染与重建清单

只读核对 `8582627a-bcc4-4788-b545-0d3afecf6b99` 的 active/latest parse run 均为 `prun_6680ff362f6764272e820f47058eba00`，解析策略 `mineru_table_first`。保存的 `raw_ocr_payload.json` 已在第 13 页 table.caption 内写入 FDA 套话。IR 原样保留该 caption，retrieval projection 直接线性化；不是投影挑选“最近三块文字”造成。单页修复返回该 table 的 `order_index=0`，原代码 `or` 回退把 0 当缺值，续表还会被同页后面的 Table 6 排到前面。#733 的页眉角色规则未清洗 table.caption，而且该套话在别页被 MinerU 标成 title；没有证据认定是 #733 新增的污染。

修复 `document_mineru_ir_service.py`：

- 剔除明确行政套话，或有跨页重复且位于页边的文本作为 caption；不删除原始 OCR payload。
- 优先保留有效原 caption，缺失时仅采用本表紧邻、坐标相邻的编号表题，不从远处标题猜测。
- 对剔除页边套话后的跨页片段，须相邻页、上页底端/下页顶端、完整重复表头及列/跨度相同，才恢复前页表题并合并续表。保留 0 的真实页内顺序；支持多级表头的空白角占位。
- 无法证明续表关系时仅清除污染表题，留空并维持人工核对边界，不编造标题。

真实原始数据的无模型内存回放已恢复：第 12–13 页同属 **Table 5: Effect of Co-administered Drugs on the Pharmacokinetics of Atorvastatin**，表头行 `[1,2]`，Amlodipine 行保留并绑定列头。第 13 页后面的 Table 6 仍是独立表。

只读扫描当前表题污染及已有 MinerU 原始产物，需重建清单仅一份：

| 文档 | 受污染页 | 所需重建 |
| --- | --- | --- |
| `8582627a-bcc4-4788-b545-0d3afecf6b99` — Lipitor_阿托伐他汀钙片_FDA说明书_2022.pdf | 8、13、17、18、20 | 从保存原始解析数据重新归一化 IR/表结构，再生成匹配的新结构/检索投影及 PG/Qdrant 索引 |

只改 retrieval_chunks 文本不能修复持久化 IR/续表关系；无需因为本修复重建所有业务文档。本轮没有执行任何业务重建，也未声称已验证真实 embedding 下中文查询 top10 命中；旧业务索引的缺陷在实际重建前仍存在。

## 4. 两类真实验收扩展

`platform_live_check.py` 增加两个可选配置块（见 `platform_live.example.json`）：

- `document_table`：`run`（已发布 Skill/版本及实际请求）+ `document_ids`。验证成功运行、宿主表格逐行 floor 一致、引用所属运行/文档/页码/逐字原文、需人工行原因、completion/reading_progress 字段与状态一致。通过已有 `/chat/artifacts/{run_id}/{path}` 下载宿主 Excel，核对可打开、中文表头、行数、逐行依据状态、整理状态与阅读范围 sheet。
- `encounter_check`：`run` + `encounter_ref`，且 `run.general_input.record` 必须是同一身份。验证成功运行、正式病历报告及宿主审计、encounter/version 不串、问题对应有原文的事实；正式问题的依据须 source_verified 且非空，或标需人工并有真实拒绝/缺口原因。

缺少可选块或必要字段时输出中文“跳过”，不会创建该场景的运行。新增运行纳入现有真实模型审计。mock 覆盖成功、缺配置不调用 API、逐行伪原文/外来运行、缺字段/导出、串身份、空依据/空原因及宿主导出下载路径。本轮未执行真实模型/API 场景。

## 验证

最终代码验证：

- 针对共同出口、逐对象聚合、历史 PPI 夹具和两种 agent 引用通知的定向回归：38 项，0 失败、0 错误。
- 指定平台离线验收（manifest 已去重）：467 项，0 失败、0 错误、0 跳过；新增 15 个通用修复回归、5 个可选真实验收的 mock 自测，已逐项登记 manifest。
- 仓库根目录全量：13,221 项，0 失败、0 错误、114 条件跳过（显式 opt-in、缺少私有真实夹具、平台进程元数据/沙箱条件、已退役路径等）；耗时 581.757 秒。最终全量测试退出码 0。
- 已执行 DROP `smallbatch2_acc_test`、`smallbatch2_full_test`；`pg_database` 查询确认二者均不存在。
- `git diff --check` 通过；HEAD、origin/main、merge-base 均为 `e6b0395d5871ed139cb87cdde5dea34cc1b9f367`，分支未改变，index 无暂存改动。

离线验收命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/smallbatch2_acc_test PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python bash scripts/acceptance/run_platform_acceptance.sh
```

根目录全量命令（复用库名）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/smallbatch2_full_test PYTHONPATH="$PWD/backend:$PWD" /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -q
```

最终日志：`/tmp/smallbatch2-target-final.log`、`/tmp/smallbatch2-acceptance-manifest-final.log`、`/tmp/smallbatch2-full-verified.log`。所有业务库连接均先执行 `SET default_transaction_read_only=on`；应用导入/测试使用 test bootstrap 隔离，不读取 `.env`。未调用真实模型、未重启服务、未写业务库、未自动重建、未 commit/push。

Now：完成本批通用修复、已保存证据的只读回放及指定离线验证。Later：用户另行安排 Lipitor 业务重建和两类场景的真实模型验收。Not needed：修改具体 Skill、重启本机服务、扩大 benchmark、模型/部署策略变更。
