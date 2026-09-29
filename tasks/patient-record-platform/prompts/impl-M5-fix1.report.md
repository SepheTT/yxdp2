**根因已核实。** 追加候选把已有确认中“未填医院”判成“医院不同”；合并候选也要求双方有相同的医院或来源。追加提交原先还缺少匹配与冲突的重新校验。

已在[命名空间匹配规则](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_identity.py:419)中区分“未确认”和“已填但不同”：后者排除，前者在号码匹配时保留并标注 `hospital_unconfirmed`。上传页与合并对话框显示“医院未确认，请核对”，不预选候选；住院次数或日期冲突仍不可选择。

**候选与提交使用同一规则：**追加候选和确认提交均调用 `matching_encounters`；合并候选和合并事务均调用 `match_identity`。隔离测试覆盖了缺医院可追加或合并、医院不同排除、冲突拒绝，以及不同上传人不可见。

验证结果：病历后端模块 **332/332**、前端病历测试 **44/44**、Phase 0 capabilities **8/8** 通过；TypeScript 检查及 `git diff --check` 通过。日志见[证据目录说明](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m5-fix1/README.md)。未提交、推送、切换分支或触碰现有 M5-B 工作。