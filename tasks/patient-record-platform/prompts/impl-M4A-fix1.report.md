已在未提交的 M4-A 工作区上完成修复，保留了 Claude 对重试、worker 定时任务命名和作废版本处理的改动；未提交、推送、启动服务、请求真实模型或改动前端。

**新抽取契约**：输入给每个单元短引用，模型只回传引用、原文摘录和字段；程序从工作项还原 atom、单元、页号、行号，并校验来源与字段。

```json
输入：{"units":[{"ref":"u1","text":"诊断：肺炎"},{"ref":"u2","text":"无相关记录"}]}
输出：{"facts":[{"ref":"u1","dimension":"diagnosis","excerpt":"诊断：肺炎","fields":{"name":"肺炎"}}],"no_fact":["u2"],"needs_review":[],"failed":[]}
```

facts（含 `additional_sources`）中的引用视为 `extracted`；每个引用必须恰好归入一类。遗漏和重复分别记 `COVERAGE_MISSING`、`COVERAGE_INVALID`，不会把遗漏默认为 `no_fact`。

**截断处理**：优先按 `finish_reason=length` 判定；没有结束原因时，按完成 token 达上限或结构化参数无法解析判定。`advance` 将截断工作项的单元对半拆分、分别抽取再合并，工作项清单不变。单个单元仍截断时，仅该单元以 `MODEL_OUTPUT_TRUNCATED` 失败。

**表头映射**：并排重复列组可返回两个 series；组合列必须相邻。无效映射按表头签名缓存，数据行逐行语义抽取，所得事实标为 `needs_review`，并记录 `TABLE_MAPPING_INVALID`；不会因映射错误让整表失败。

**显式预算**：抽取为 **8000 tokens**（最多 80 个单元，按每条紧凑事实约 90 tokens 计约 7200，另留约 800 给状态列表与 JSON）；表头映射为 **3000 tokens**（宽表按约 20 个 series × 100 tokens，加约 1000 结构余量）。全局默认值未改。

| 样例 | 新预计调用次数 |
| --- | ---: |
| 1 | 有效映射且不截断：37–41；若一个文本项拆分一次：39–43 |
| 2 | 两个有效 series：9–10；若返回已观察到的无效映射并逐行降级：26 |
| 3 | 有效映射且不截断：51–70 |

这些是[离线回放估算](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4a-fix1/call-estimates.json)，不是修复后的真实模型调用记录。`RULESET` 已升为 `patient_record_facts/2`，两份提示词已对齐新契约。

**测试**：先写并运行失败测试；最终病历后端模块 **187/187 通过**。全量后端运行 10,499 项，结果为 91 failures、219 errors、63 skipped；与指定基线逐项比较，新增项仅为预先说明的 **5 个沙箱 `ps` 相关失败**，没有其他新增失败。日志和[基线对比](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4a-fix1/baseline-comparison.json)均在证据目录。

