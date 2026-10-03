**L6 已实现，离线专项验证通过，未提交。** 完整文件清单、实现说明及测试证据见 [L6 实施报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-line1-l6/tasks/platform-capability/prompts/line1-impl-L6.report.md)。

主要改动：

- schema、router、launch contract 和双启动路径：严格校验角色、关联确认、文件权限/生命周期/hash，同事务冻结附件。
- 新增 `material_blocks/supplements.py`：读取已解析 PDF 和表格坐标，复用 L3 交付集及预算；附件合计最多 8,000 字符。
- result contract、来源接口、trace/access 投影：独立验证附件来源，冲突并列；附件用药不进入主清单、ledger 或 completeness denominator。
- 两处前端入口共用角色控件，报告显示真实页/行/格和鉴权来源按钮。

请求示例：

```json
{
  "general_input": {
    "encounter": {"encounter_id": "enc-1", "version_id": "ev-1"},
    "focus_scope": "本次住院"
  },
  "supplementary_files": [
    {"file_id": "labs", "role": "patient_data", "association_confirmed": true},
    {"file_id": "guide", "role": "reference"}
  ]
}
```

宿主在 `inputs_json` 冻结角色、文件 ID/hash、确认及 parse/table 定位。私有回执和交付白名单保存于 **`trace_json._supplement_materials`**，从通用 trace/detail/events 剔除，只通过检查文件 ACL 的来源端点读取。

复看报告在原病历权限之外重新检查附件当前权限。无权读取附件时拒绝整份含附件报告，避免正文泄露；不带附件报告沿用现有 ACL。“管理员私有附件＋病历上传人复看”负例已通过。

前端实际文案：

- “病人补充资料（同一个病人的化验单、外院记录等）”
- “参考资料（指南、说明书等，只作依据）”
- “我确认这份资料属于当前这位病人”

测试结果：最终专项 **68 项通过**；`tsc`、`test:patient-records`、`test:workflow`、新增 Studio DOM 和 `diff --check` 通过。要求的后端回归均已执行；部分仍因缺失归档 fixture、旧 schema/鉴权断言失败，已用干净 HEAD 复跑确认失败项一致，详见报告。

未做 L5/L7、真实模型、OCR、服务重启或主数据库写入。无新增表，未发现存储缺口。多人表检查限于明确身份表头，不包含任意列语义识别或自动关联。

**READY：L6 离线实现；未声明发布或 L7 READY。**