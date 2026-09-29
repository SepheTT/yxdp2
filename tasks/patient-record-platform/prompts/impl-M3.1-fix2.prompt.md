你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`；M3.1 及 fix1 已实现，尚未提交）。Claude 用真实的 qwen3.8-27b 对三份样例做了切分，整体效果良好（结果见 `tasks/patient-record-platform/evidence/m3.1-real/toc-*.json`）。还需修复以下 3 个小问题：

1. **模型调用审计写入失败（必须修复）**：worker 日志中反复出现 `noncritical llm audit write failed source_kind=patient_record ... violates check constraint "ck_llm_call_audit_source_kind"`。`llm_call_audit` 的 `source_kind` 取值白名单（`backend/app/core/database_pg.py` 约第 2345 行的表定义，以及约第 4960 行的迁移）中没有病历来源，导致所有病历模型调用都没有留下审计记录。
   - 请把病历使用的 `source_kind`（用 grep 找出所有取值，例如 `patient_record`，以及 `patient_record_identity` 这类，M1.3 身份识别也会用到）加入白名单。
   - 表定义和迁移都要同步修改，确保在已有数据库上升级后生效，并且可以重复执行。
   - 补一个测试：病历模型调用的审计记录能够成功写入。
2. **类型表补充少量通用类型**（`backend/app/services/patient_record_structure.py` 中的 `TYPES` 和 `TITLE_RULES`）。真实结果中，授权委托书、手术安全核查表、麻醉小结、营养风险筛查、疼痛评分等都被归为"其他文书"。
   - 请补充几个**通用、非专科**的类型，例如"评估量表"（涵盖营养筛查、疼痛评分、跌倒风险等）、"核查表"（手术安全核查等）、"委托书"、"麻醉小结"（或将其归入麻醉记录，需说明理由）、"证明 / 入院证"。
   - 同步更新规则标题和模型提示词（`backend/app/llm/prompts/tasks/patient_record_type_v1.md`），并提升 `RULESET` 版本号，确保旧结果能够重新计算。
   - 不要把类型表扩展成专科细类。
3. **只有水印的空白页不要并入相邻文书**：样例 3 的第 20–24 页被合成了一份"检查报告"（其中包括 CT 续页、心电图，以及第 21、24 页两张只有水印的空白页）。
   - M2 已经把这类页面标为低可信度（纯水印、正文过少），它们没有正文单元，或者只有 `other_text`。
   - 这类页面不应被计入任何文书的页码范围；如果确实需要占位，就单独作为"空白 / 未识别"页，并且**不能把前后文书连成一份**。
   - 心电图与 CT 之间，应该由表单变化或新抬头信号产生边界候选；请检查为什么没有被切开，并在不引入新的过度切分的前提下改进。

# 测试与验证

- 用 M2 回放的真实单元：样例 3 第 21、24 页不被计入相邻文书的范围；类型规则能识别新增的类型；审计写入测试通过。
- fix1 的断言全部保持通过（包括不出现过度切分，以及调用次数不超过原有上限）。
- 跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许新增失败（已知情况：沙箱中 `ps` 相关的 5 条失败；带时间戳字符串的偶发误报需单独复跑确认）。环境：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

# 纪律

不要 commit、push 或切换分支；不连接应用库或 `pharmacy_review_prp_dev`；不发送真实模型请求；证据放到 `tasks/patient-record-platform/evidence/m3.1-fix2/`。

# 最终回复

中文，写明：三项改动、新增的类型及其规则、测试统计与全量比对结果。
