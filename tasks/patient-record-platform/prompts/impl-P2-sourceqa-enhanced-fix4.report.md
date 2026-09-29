**A 已实现。** `handwriting_inline` 标记现在明确提示手写可能改变本句的肯定或否定，签名标记不变；Source QA 的索引、阅读和转写展示均使用新措辞（[后端标记](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_inline_images.py:8)、[模型阅读提示](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/source_qa_service.py:421)、[转写展示](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/InlineImageText.tsx:6)）。发布时，后端按已发布段落的引用单元和手写标记位置生成就近提示，写入公开正文及段落结果，前端在该段旁显示；它不改变 `publication_outcome`，可与 fix5 的「未经核实」提示共存（[发布逻辑](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:418)、[前端](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/PatientRecordAnswer.tsx:48)）。

**B 已实现。** 带引用且以冒号结尾的引导句，会与紧随的无引用 Markdown 列表或表格合并送审；超长时按行切分，每段重复引导句和引用。其他无引用内容仍不发布（[候选切分](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:71)）。

索引投影已升至 v4（[索引代码](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_index.py:43)）。**重建尚未执行**，因为本次禁止连接数据库；旧索引会被判为过期。在本工作目录对需使用 Source QA 的病历版本运行：

```bash
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/patient_record_sourceqa_index.py \
  --user-id <授权用户ID> --version-id <病历版本ID>
```

测试：新增后端 **10/10** 通过；fix5 的 114 模块加 `offline_tests.py` 共 **1407 例：1326 通过、62 跳过、35 报错、1 失败**。失败、报错及跳过的用例身份均与 fix6 一致，唯一失败仍是既有的 `test_agent_runtime_phase6_host_policy` 断言（预期 422，实际 503）。前端相关测试、病历前端测试集和 typecheck 均通过。日志与逐模块比对见[证据记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-enhanced/fix4/findings.md)。未运行真实模型，因此尚不能断言 27B 会改变原答案；就近提示的确定性行为已通过离线测试。