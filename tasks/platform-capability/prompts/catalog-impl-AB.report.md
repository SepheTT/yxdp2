已完成 A/B，未提交。交付报告：[catalog-impl-AB.report.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA/tasks/platform-capability/prompts/catalog-impl-AB.report.md)。

改动包括：

- 新增 schema、policy JSON、验收索引和离线生成脚本，统一身份、裁决与验收结构。
- 新增只读 sources adapter，扩展原 catalog service 输出 v2，保留同源 v1 字段切片。
- 新增 catalog 测试，调整两份既有测试的角色和版本断言。

Policy 由冻结 CSV、来源登记及已确认决定离线生成，校验 SHA256；生产只读部署 JSON。运行 `python3 scripts/build_runtime_capability_catalog_policy.py --check` 可核对产物。

测试全部通过：catalog **72**、general authoring **301**、patient material **50**，共 **423 项**；policy parity 和 diff 检查通过。

当前 61 个 binding 的验收均为 pending，member 不显示试用项。C/D/E、实时资源投影和真实业务验收延后。未调用真实模型、未写主库；仅创建并使用指定隔离测试库。