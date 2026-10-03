L1–L4 已实现，未提交。最终定向测试 **100 项全部通过**；完整回归仍有已复现的基线失败。

- **L1：定义与声明。** 新增 `material_blocks/{__init__,registry,contracts}.py`；修改 `runtime_capability_catalog_service.py`、`skill_service.py`。七块目录从绑定执行器的定义生成；未知积木、错误输入类型、非法引用及超预算声明不能保存。目录明确标记真实验收尚待 L7。
- **L2：确定性材料组装。** 新增 `material_blocks/assembly.py`；修改 `patient_record_medication_tool.py`、`patient_record_slim_tools.py`、`tool_runtime/patient_record_tool_catalog.py`。复用共享工具、用药投影及输出预算，保留原文范围、质量标志、分页与缺口，整项裁剪。
- **L3：预取与交付。** 新增 `material_blocks/runtime.py`；修改 `general_task_service.py`、`deep_agent_tool_runtime_service.py`、`patient_record_result_contract.py`。交付集合先初始化；声明及输入类型存入宿主冻结快照；仅确认交付的原文范围获得引用资格。台账按材料清单核对，未交付药品补为未检查。内部声明继续对外隐藏。
- **L4：预算与收尾。** 新增 `material_blocks/run_budget.py`；修改上述运行循环、`llm/{client,chat_stream}.py`、`patient_record_sourceqa_service.py`、`patient_record_publish_service.py`。预算覆盖外层、QA 和 HTTP 重试；超限保留有效草稿。无有效判断时返回已核实事实及未检查清单，标记 `not_completed`，不能作为发布试跑证据。权限错误和伪造引用仍拒绝。

声明写入 `skill_config.material_plan`。输入 schema 需包含一个必填 `encounter`，例如：

```json
{
  "material_plan": {
    "schema_version": "material_plan_v1",
    "blocks": [
      {"key":"meds","block":"record.medications","version":1,"params":{}},
      {"key":"basics","block":"record.basics","version":1,"params":{}},
      {"key":"diagnoses","block":"record.diagnoses","version":1,"params":{}},
      {"key":"procedures","block":"record.procedures","version":1,"params":{}},
      {"key":"labs","block":"record.key_labs","version":1,
       "params":{"terms":["肌酐","尿素"]}},
      {"key":"pages","block":"record.original_pages","version":1,
       "params":{"pages":[3]}},
      {"key":"knowledge","block":"knowledge.topic_search","version":1,
       "params":{"queries":["围手术期预防用药时机"],"top_k":3}}
    ]
  }
}
```

样例回放体量如下。单位为含 JSON 元数据的字符数，格式是 **预备材料 → 首轮交付**：

| 积木 | 上限 | 样例1 | 样例4 | 样例5 |
|---|---:|---:|---:|---:|
| 用药清单 | 24,000 | 16,388→8,139 | 8,371→8,371 | 12,688→8,142 |
| 基本信息 | 4,000 | 3,372→441 | 3,073→441 | 3,374→441 |
| 诊断 | 6,000 | 5,234→447 | 5,253→447 | 5,388→450 |
| 操作/手术 | 6,000 | 4,726→448 | 4,720→448 | 5,269→448 |
| 关键检验 | 10,000 | 5,972→443 | 8,927→443 | 409→409 |
| 指定页原文 | 16,000 | 15,374→452 | 12,583→452 | 14,989→452 |
| 主题 KB | 6,000 | 1,950→450 | 1,950→450 | 1,950→450 |
| **首轮输入估算** | **30,000 token** | **29,305** | **29,424** | **29,217** |

估算包含完整仓库参考 Skill、宿主提示及工具 schema，采用保守的“UTF-8 字节数＋512”，尚未用院内 tokenizer 校准。约 400 字符的包只剩缺口元数据；多数非用药材料被裁出，**预算保护通过不代表覆盖达标**。样例5检验未命中声明项目词。完整记录见 [回放体量 JSON](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-line1/tasks/platform-capability/line1-offline-replay-sizes.json)。

预算为：补充最多 **2 轮、每轮2次、总计4次**；QA≤1，KB含预取≤3；单请求≤30k、累计≤120k；总生成尝试≤12、外层≤5、QA≤6；运行300秒、240秒停止补充；预取45秒、128个响应、总准备存储100万字符。超限停止获取，保留已验证结论并列出未检查项；重建的 78d2c404/ca152fb4 压力序列以带缺口报告收尾，不再报 `max_steps failure`。

| 测试范围 | 结果 |
|---|---|
| 最终定向集：材料、保存/复看、发布资格、模型边界、Chat流 | **100通过** |
| `test_patient_record*.py` | 919项；9个归档文件缺失子用例错误，2跳过 |
| `test_tool_runtime*.py` | 202项；2个既有 schema golden 失败 |
| `test_deep_agent*.py` | 259通过 |
| `test_skill_run*.py` | 153项；1个既有调用方清单失败 |
| `test_general_authoring*.py` | 297通过 |

上述剩余失败已对照 HEAD 基线；`git diff --check` 通过。新增测试及回放代码位于 `test_patient_record_material_blocks*.py`、`tests/support/material_blocks_replay.py` 和 `line1-offline-replay.py`。

未做 L5、L6、L7，未调用真实模型；未改模型路由、临床校验规则或权限。补充资料用药接线尚未实现，未合并主清单或台账。主库仅作只读冻结导出，无写入；未重启服务、未提交、未触碰其他 worktree。