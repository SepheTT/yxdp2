# v16 命中位置窗口：独立复核记录

本轮承接 be921e88。独立 agent `anchored_plan_review` 使用无上下文 fork，从计划、当前源码和旧 run 重新核对；不改文件、不调用真实模型。

## 计划

R1 CHANGES REQUIRED：必须先保证完整锚点再分配邻居字节；前后各自连续停止，不得以预取边界推进 cursor。R2 补清后 READY。不是原题已经完成。

## 实现审阅

初审发现两个 P1，现已修复并复核：

1. 新 builder 返回 v16，但 `_contract` 未接纳，Host 局部预算/终结仍仅比较 v15。现在接纳 v16，预算/关闭按继承 policy 执行；v15 保留。发布终态分支无局部 policy 的瞬时编辑问题也已纠正。
2. 前后续窗原先只核数据库声明 hash；现所有方向都通过 `_candidate_from_row` 和结构校验，篡改锚点实际正文但保留旧 hash 拒绝。锚点重核不冒充已送达；只有窗口返回才能进已读集合。坏结构邻居只阻断该侧，另一侧合法单元可返回，不能越过结构障碍。

独立复核结论 READY：可进入 Node/E-controlled 验收，不代替实际原题与页面验证。其独立 v15/v16 关闭/恢复/局部预算四项检查通过；主测试已新增 v16 入口/审核终态、失败关闭、Host 预算、续窗篡改和结构障碍回归。

计数更正：around 最多内部10项（锚点1+前5+后4）；单向续窗最多11项（锚点重核1+方向候选9+对向探测1）。实际交付仍至多8完整单元/12,000 bytes。内部存在探测不等于模型已读。

## 开发失败保留

- 首次新增坏结构测试使用了错误 fixture key（chunk_id/id 而非 kb_chunk_id/source_unit_type），先 KeyError 后误把所有单元改成 table；已改为 fixture 正式 source_unit_type 字段，不修改生产规则。
- 首次 Node 独立输出目录多嵌套一层，触发 contract_root_invalid；改用保持现有相对合同根布局的编译位置，不改应用路径机制。
- Node typed-ref fixture 缺少现有 executor 的 action enum/review，投影按合同未生效；补全真实形状，不改投影来接纳无效 schema。
- E-controlled r1：三条真实本地链都发布并同版，新增断言“首次 Query 三项全部缺失”失败。保存原始 Query 可见夜班签字锚点，钥匙/故障设备两项缺失；检查应证明需要的前/后资料不在 Query，而非强求锚点本身缺失。r2 保留相同资料、问题、排序与返回逻辑，只收紧到两个必要缺项的实证；不冒充自然模型能力。r1 原始记录不删除。

原始证据目录 `tasks/evidence/chat-anchored-reading-20260910/`。旧所有评分和失败不改写。
