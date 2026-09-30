本轮代码验收 **READY**，完整结果见[实施报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authoring/tasks/authoring-budget-27b/implementation-report-round2.md)。

**直接启用仍 NOT READY**：当前路由保留 35B，其旧 health 不满足改名后的资格集合。35B 干跑已通过，但本轮只为 27B 记录一次 health；启用前需补记 35B。

**1. V1 创作移除**

删除 V1 创作工具、提示词、图编辑循环及预算常量、Planner/Node Builder、创作专用 Apply/Revise 路径。新建固定 V2；修改旧版本明确提示：

> 该流程为旧格式，创作助手不再支持修改，请新建

保留 `workflow_v2_enabled()`，因为 Studio、编译发布和运行层仍使用它。已发布 V1 的运行路径未改。

**2. 资格测试**

替换为 `workflow_v2_build`、`workflow_v2_revise`，同步治理、测试和界面名称。修改用例验证：在有效 V2 基线上插入条件与合流节点、重接边，并完整保留原节点和流程信息。

下表均通过，数字为 **模型调用／工具调用／秒**：

| 用例 | 35B 干跑 | 27B 干跑 | 27B 记录轮 |
|---|---:|---:|---:|
| 普通 Skill | 7/7/7.081 | 5/5/15.503 | 4/5/14.654 |
| Deep Agent | 7/7/10.546 | 7/7/42.511 | 7/7/45.781 |
| Skill 局部修改 | 12/12/12.787 | 8/8/24.513 | 7/8/24.224 |
| V2 构建 | 17/17/18.662 | 12/18/36.597 | 18/18/43.056 |
| V2 修改 | 12/12/15.856 | 7/9/17.510 | 7/9/16.320 |
| 非法请求拒绝 | 1/0/1.860 | 1/0/7.393 | 1/0/6.637 |

27B 唯一 health：`llmh_016a93d0a3574d93809181acb5298cb2`，6/6、资格回查通过。过程失败证据保留，没有重复覆盖记录。

**3. 遗留测试连接**

实际创建来源是 2026-08-08 M6 验收的临时 shell/API 调用，没有退出清理；线索脚本只消费该连接。

已为 `workflow_v2_model_context_redaction_check.py` 加 `finally`：检查成功、失败或异常均幂等停用保留的夹具 ID，其他连接不受影响。

本机通过服务函数停用，状态 **active → inactive**，记录保留，创建时间、配置版本 5 不变；创作目录已不再出现它。

中间机只读核查：

```sql
SELECT connection_id, display_name, status, created_at, created_by, updated_at
FROM managed_external_connections
WHERE connection_id = 'm6_fixture_hospital'
   OR connection_id LIKE 'm6\_%' ESCAPE '\'
   OR display_name ILIKE '%fixture%'
   OR display_name LIKE 'M6 %'
ORDER BY created_at;
```

**4. 依据来源提示**

新增严格布尔字段 `evidence_required`，由助手工具参数显式声明，不扫描提示词关键词。

声明为真且未绑定知识依据时，在现有 validation 区域显示非阻断警告，Apply 仍可用。旧数据默认 false，无数据库迁移；不改变其他格式或运行层校验。

**5. 两条真实需求复测**

四个最终样本均生成有效草稿，均未引用 `m6_fixture_hospital`。两个用药 Skill 均出现依据来源警告。

| 需求 | 35B：调用/工具/秒 | 27B：调用/工具/秒 |
|---|---:|---:|
| 住院用药点评 | 6/6/10.286 | 4/4/29.625 |
| 批量点评 V2 | 10/10/45.283 | 5/10/26.530 |

仅生成候选，未应用、发布或执行临床点评。

**6. 测试与 main 对比**

相关测试通过：authoring 283 项、Workflow 300 项、定向测试 62 项；集合有重叠。前端对应测试及 `npx tsc --noEmit` 通过。

两边均确认导入对应 checkout 的 `app`，从 `backend/` 执行指定全量命令：

- main：10,993 项；本分支：10,894 项。
- 两套全量均存在原有失败；**本分支新增代码失败为 0**。
- 另有 7 项新增环境错误，全部缺少本地 `emr-probe-2026-09-26` 回放文件，已在报告逐项列出，不算回归。

**7. 文件与未做事项**

25 个代码／测试文件包含上一轮成果，完整清单见报告及[冻结哈希清单](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authoring/tasks/authoring-budget-27b/round2/source-sha256-frozen.json)。最终 health 前后哈希一致。

未提交、未推送、未改路由、未重启服务、未连接中间机、未涉及阶段 3 或另一个 worktree。

