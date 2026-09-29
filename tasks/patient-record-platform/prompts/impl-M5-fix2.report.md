已修复[合并对话框](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordMergeDialog.tsx)的三处展示问题：

- “相似之处”只列两侧都有值且整组值相同的字段；医院未确认及各类冲突会在“需要核对”中说明具体核对项。
- 同一字段的重复值只显示一次，不同值仍用顿号并列。
- 候选标签显示医院或来源、病案号、住院次数、入院日期和版本数，缺失项省略。版本数取自对话框已读取的就诊详情；`merge-candidates` 无需改动。

已更新[DOM 测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordMergeDialog.dom.test.tsx)。`test:patient-records` **47/47** 通过（对话框 7/7）；`test:phase0-capabilities` **8/8** 通过，路由登记 **75/75**；TypeScript 检查通过。日志与说明见[验收记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m5-fix2/README.md)。

未改后端，未提交或推送；原有未提交改动已保留。