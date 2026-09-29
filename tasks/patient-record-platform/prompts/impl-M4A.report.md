**M4-A 后端已完成，离线工程验收 READY。** 未改前端、未提交代码、未启动服务，也未调用真实模型或 OCR。

1. **表结构**  
   新增 `encounter_fact_generations`、`encounter_facts`、`encounter_fact_sources`、`encounter_fact_work_items`；上传版本增加当前事实批次指针，并用复合外键约束版本归属。重复事实和多条来源全部保留。

2. **七维度字段**

   | 维度 | 原文字段 |
   |---|---|
   | 基本信息 | 名称、值、日期 |
   | 诊断 | 名称、编码、类别、疑似／排除属性 |
   | 医嘱／用药 | 名称、长期／临时、起止时间、剂量、单位、途径、频次、组合 |
   | 检验 | 项目、结果、单位、参考范围、异常标记、报告／采样时间、报告标识 |
   | 检查报告 | 项目、所见、结论、时间、报告标识 |
   | 生命体征 | 项目、值、单位、时间 |
   | 手术／操作 | 名称、日期、原文明示内容 |

   另存标准化值、日期精度、质量状态和稳定事实 ID；未知不补零，不推断医嘱执行状态。

3. **工作项与调用量**  
   按文书打包，文字窗口目标为 10,000 字符，每项最多 80 个块／行；完整表格行不截断，同表头跨页复用映射，覆盖不重不漏。  
   三份样例预计调用 **37–41、9–10、51–70 次**，基于真实解析回放及离线文书目录桩，不含重试。固定 `qwen3.8-27b`，关闭 thinking，使用 exact 调用。

4. **门禁与原因码**  
   校验来源身份、页／行、逐字摘录、字段片段、标准化和模型元数据。主要原因码包括：
   `SOURCE_MEMBERSHIP_INVALID`、`EXCERPT_NOT_SUBSTRING`、`FIELD_NOT_IN_EXCERPT`、`NORMALIZATION_INVALID`、`TABLE_MAPPING_INVALID`、`COVERAGE_MISSING/INVALID`、`MODEL_MOCK_REJECTED`、`MODEL_FALLBACK_REJECTED`。  
   电子检验字段分散在多个块时，逐来源校验，不拼造摘录。

5. **发布与回滚**  
   全部工作项终态、覆盖通过后，事务内写事实／来源并切换指针。工作项失败可携缺口清单发布；事务异常或中断保留旧批次。旧事实和来源不删除。M4 排队失败不会回滚已完成的 M3 目录。

6. **接口与 CLI**  
   在 `/api/v1/patient-records` 下提供：
   - `GET /versions/{version_id}/facts/summary`
   - `GET /versions/{version_id}/facts?dimension=&page=&needs_review_only=`
   
   原进度接口增加 `facts` 阶段；检验返回项目＋单位分组键及未知时间标记。权限、版本绑定和缓存头沿用 M3。提供 `python -m app.services.patient_record_facts_storage --version … [--once]`，本次未执行。

7. **测试统计**  
   病历专项 **172 项全部通过**，其中新增 M4 测试 **29 项**。全量 **10,484 项**：91 failures、219 errors、63 skipped。与基线相比，**新增功能失败为 0**，差集仅有已知的 5 条沙箱 `ps` 失败。[基线对比](／Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4a/baseline-comparison.json)

8. **最可能的真实数据风险**  
   电子文字块之间字段对应错位；粘贴报告的编号／时间缺失或错读；合并表头、手写内容及断裂组合符号。真实模型的召回率和字段准确率仍需后续原页核验。

完整说明及证据：[M4-A 交付说明](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4a/README.md)。