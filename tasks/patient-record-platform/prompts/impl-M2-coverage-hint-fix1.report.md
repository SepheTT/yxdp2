**根因与修改。** 旧规则沿页面纵向统计横置护理表，把字的切片和空格线残留算成“可见行”，又将 CT 报告正文按表格缺口处理。[覆盖检测](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_coverage.py:51)现要求去线后有足够字形笔画才计行，按文字方向统计，并只对密集网格使用表格缺口规则。核对了转录折算：纯文本换行和 HTML 单元格折行的估算保留；横置窄单元格使用更保守的缺口门槛。[补算试算](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_coverage_backfill.py:27)改为只读事务且不加行锁。

| 病历 | 触发 | 不触发 |
| --- | --- | --- |
| s1，49 页 | 无 | 1–49 |
| s2，17 页 | 无 | 1–17 |
| s3，119 页 | **55、62** | 1–54、56–61、63–119 |

三份均无跳过页。s3 第 55 页的体温单有多项数据未转录；第 62 页有手写内容而表格转录为空。开发库试算**未加 `--apply`，没有写库**；逐页输出见[证据包](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2-coverage-hint/fix1/README.md)。

**误报与漏报。** 最终结果中没有已确认误报。旧规则误报的第 19 页是 CT 报告，现不触发；调参时误报的第 97 页，核对原图填写行与转录后也已排除。

已知漏报逐页如下，均继续保持“不触发”，符合本次宁可少报的门槛：

- **38 页**：缺失的检验内容落在已有转录框内，是已知盲区。
- **60 页**：原图有血压 `110/72` 等，转录缺值；整表行数没有形成足够缺口。
- **63 页**：意识栏的“入睡”“嗜睡”未转录；缺字位于表格框内，行数相同。
- **69 页**：血压 `85/51`、入量 `1370`、尿量 `700` 未转录；属表格框内局部缺字。

其余护理记录页 **57–114** 的每页触发状态、有字行数、转录折算行数和判定理由列在[逐页核对表](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2-coverage-hint/fix1/README.md:18)。“不触发”不代表框内每个字都已转录。

**测试。** 真实护理页与空格线回归 **8/8 通过**。全部病历模块运行 **295 个测试方法，出现 27 条失败记录**，失败均在并行改动中的 facts/model 相关测试；本任务的 coverage、pages、processing 用例未列入失败项，不能称全模块通过。执行期间并行工作将同一分支 HEAD 推进至 `2b6d5cb86`；我未提交、推送、切换分支，也未改动 `patient_record_facts*.py` 或 `evaluation/` 文件。