# fix2 离线交付

已实现文书/page 切片、v2 projection、同文书阅读、物理区间收据及评分继承行。未连接开发库、未调用真实模型、未启停服务、未读 .env/私有金标、未 commit 或切换分支。Source QA 试验和 fix1 原有改动保留。

## 测试记录

全部使用 offline_tests.py：审计钩子禁止网络、数据库、子进程、.env 和金标读取。日志中 pool 初始化尝试均被 no_db 阻止，不代表建立数据库连接。

- tests-before.log：先写 7 项 fix2 测试；实施前 6 failure + 1 error（表格最小 fixture 随后补为真实 raw_structure.rows 格式）。
- required-tests.log：用户指定 isolation + trial，38/38 通过。
- additional-tests.log：fix2 12 项 + 既有 answer_fidelity 5 项，17/17 通过。
- tests-after.log：较广回归 61 项，60 通过、1 失败。失败是 test_document_retrieval_boundary 的 direct SQL 白名单，报告 discover_canonical_documents_literal 和 read_bound_parent_siblings 读取 kb_chunks。两函数 AST 与 HEAD 完全一致（boundary-baseline-evidence.json）；本次未修改它们或白名单。不是全部回归通过。
- git diff --check：通过（见 diff-check.log）。

最终必跑及直接相关测试合计 55/55；较广边界检查 5/6。覆盖 s1 p28/p29 固定物理原文、标题合并、跨页文书、同页多文书、缺目录/失败页回退、多行表头、单元格内换行、超大行缺口、物理跨度/扫描/原页收据、目录变更 stale、v1 拒绝、中文名称检查的实际盲区与评分继承边界。

## 命令

```sh
PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPATH="$PWD/backend"
"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_isolation backend.tests.unit.test_patient_record_sourceqa_trial
"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_fix2 backend.tests.unit.test_source_qa_answer_fidelity
```

真实索引、模型效果、真实隔离探针及浏览器验证留待 Claude；执行说明见 RUN.md。中文“长期/临时医嘱”错配不会触发既有名称纠正，不能宣称已被门禁覆盖。
