**READY：M1.1 已完成，未发现由本次改动引起的剩余回归失败。** 未 commit、push、切换分支；数据库验证仅使用指定测试库。

完整报告及逐模块结果：[实施报告]( /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.1/report.md)。

1. **修改文件**

   - [database_pg.py:522](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/database_pg.py:522)：新增六张 M1 表、回填 KB 身份、迁移四处来源外键，同步初始化 DDL。
   - [document_rag_reset_service.py:93](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/document_rag_reset_service.py:93)：同步依赖登记，明确保留病历引用，修复实际出现的清理回归。
   - [新增归属测试:88](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_patient_record_document_ownership.py:88)：新增 9 项数据库测试。
   - [清理测试:161](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_document_rag_reset_service.py:161)：新增 1 项依赖保护测试。
   - `evidence/m1.1/`：测试日志、差异、模块结果及环境证据。

2. **KB 插入保证**

   采用[数据库触发器与外键](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/database_pg.py:4271)，保持 `document_id = doc_id`。成功插入后在同一事务建立身份；提交时外键保证完整性。测试覆盖批量插入、upsert、回滚、归属冲突，以及唯一键跳过插入不产生多余身份。删除仍保留原来的依赖限制。

3. **新增测试**

   覆盖重复初始化、旧库回填、ID/数量保持、自动身份创建、四类病历来源引用、非法引用拒绝、删除限制、归属冲突、版本约束及清理登记。先记录失败，再实现修复。

   ```text
   Ran 9 tests in 4.327s
   OK
   ```

   清理模块包含新增用例及原有用例：

   ```text
   Ran 10 tests in 0.012s
   OK
   ```

4. **现有测试与全量比较**

   已运行 **186 个相关模块**，名称和结果完整列于[逐模块报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.1/existing-module-results.md)。

   ```text
   Ran 3958 tests in 102.327s
   FAILED (failures=16, errors=20, skipped=25)
   ```

   最终冻结代码后的全量：

   ```text
   Ran 10321 tests in 178.942s
   FAILED (failures=91, errors=219, skipped=63)
   ```

   基线 306 条失败中复现 **305 条**，1 条未复现；另外 **5 条**进程回执失败在 **HEAD 原始实现上同样复现**，当前环境禁止执行 `ps`。因此不能称全量全绿，但没有本次修改导致的剩余新增失败。见[逐行差异](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.1/baseline-diff.txt)及[HEAD 对照证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.1/head-process-comparison.txt)。

5. **风险与未核实**

   未连接应用库，因此真实数据孤儿、活动任务、升级耗时及大数据量锁等待尚未核实。未验证真实上传、OCR、前端或病历业务适配；这些属于后续任务。现有全量失败和跳过项仍然保留。
---

## Claude 审核（2026-09-26）：通过

- 代码审阅：
  - KB 身份沿用原有 `doc_id`，由数据库触发器保证每次插入 KB 文档都生成对应的通用身份
  - 旧外键按"表 + 列"识别并幂等迁移，同时修改了初始化时的旧 DDL，重启不会恢复旧外键
  - 删除 KB 文档时的依赖限制与原来一致
  - 残留的 `REFERENCES kb_documents` 只剩 `distilled_documents` 和 `document_retrieval_projections`，两者都是 KB 专用，按计划保留
- Claude 在沙箱外独立运行：
  - 新增测试加上清理模块测试：19/19 通过
  - 全量测试 10321 个，**与基线相比没有新增失败**（另有 1 条原本失败的用例现在通过，与本次改动无关）
  - Codex 报告的 5 条 `ps` 相关失败只在其沙箱内出现，在沙箱外没有复现
- 真实数据升级演练：将应用库复制为 `pharmacy_review_prp_upgrade_check`，在副本上连续执行两次 `init_pg_tables()` 均成功。28 条 KB 文档全部回填了通用身份，32 条解析记录保持不变，4 个外键已切换到 `documents`
