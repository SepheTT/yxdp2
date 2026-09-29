已完成实现和离线验证，未提交，保留原有增强试验改动。

- **调用点**：5 个原调用点已逐一梳理，附修改前后行号，见 [DESIGN.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/DESIGN.md)。
- **新规则**：保留原函数，新增三态判定。partial 先修订一次；重审 complete 正常发布，仍 partial 标注发布。整体无依据、unsupported/conflict、越界及无效审核继续拒绝。
- **生效范围**：主系统 chat 增强资料问答与病历问答同时接入；检索和模型策略未改变。
- **前端与历史**：两类卡片均显示醒目警示、问题列表和段落旁标记；结果及回执持久化 outcome/issues。审核未提供具体依据时明确说明，不编造。
- **测试**：后端 763 项，762 通过、1 跳过；病历隔离检查 6/6；前端 10/10 模块通过；typecheck、diff 检查通过。
- **Claude 验证**：需在两个真实入口验证三态、修订链路、无效重审拒绝，以及刷新和断线重连后的标注一致性。具体步骤见 [RESULTS.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/RESULTS.md)。

**离线交付 READY；真实环境验收待完成。** 本轮未连接数据库、调用真实模型、启停服务或读取 `.env`、金标。

