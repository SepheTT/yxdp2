两项改动已完成，保持未提交的合并状态；没有移动夹具、切换分支、启停服务、连接数据库或调用真实模型。

1. **增强模式模型输入**：核验、重核验和修订现在与生成共用 #580 压缩投影，见 [source_qa_service.py:511](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck/backend/app/services/source_qa_service.py:511) 和 [patient_record_sourceqa_enhanced.py:375](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck/backend/app/services/patient_record_sourceqa_enhanced.py:375)。引用编号、文书名、页码、原文、表头、手写标记及 `candidate_cited`／`read_context` 均保留。`evidence_hash` 按实际发送的 evidence 计算；服务端校验仍使用完整 sources。Q11 同规模构造测试覆盖了两类输入的投影和体积，见 [test_patient_record_sourceqa_enhanced_fix3.py:36](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck/backend/tests/unit/test_patient_record_sourceqa_enhanced_fix3.py:36)。

2. **真实夹具读取**：统一按“仓库内路径 → `PRP_REAL_FIXTURES_DIR`，默认 `~/.yxdp2/prp-repo-archive/fixtures`”查找；两处均缺失时以“真实病历夹具不在仓库内”跳过，见 [patient_record_real_fixture.py:8](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck/backend/tests/support/patient_record_real_fixture.py:8)。共享 `eval_pages` loader 及历史读取工具已接入。改动与验证记录追加在 [MERGE-ANALYSIS.md:327](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck/MERGE-ANALYSIS.md:327)。

**受影响测试清单**：`test_patient_record_facts_fix2、fix10、fix12、fix13、replay、fix4、fix5、fix6、fix7、fix8、fix9`；`test_patient_record_p2m2_fix1、fix2、fix3`；`test_patient_record_sourceqa_fix2`。另复核了间接导入的 `test_patient_record_facts_fix1、storage、speed`。

**测试统计**：增强及主要相关模块 276 项，260 通过、16 跳过；`offline_tests.py` 28/28 通过。仓库夹具可用时，直接受影响模块 180 项，179 通过、1 跳过；两处路径均模拟为不可用时，180 项中 88 通过、92 跳过、0 失败。外部路径回退另验证 20/20 通过。各组有重复测试，统计不相加。