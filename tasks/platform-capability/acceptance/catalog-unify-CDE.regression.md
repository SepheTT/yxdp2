# C/D/E 离线回归记录（2026-10-04）

**READY：目录、创作选择、新声明保存与页面接线完成。** 本记录不构成真实模型或临床业务验收。

机器记录：[catalog-unify-CDE.regression.json](catalog-unify-CDE.regression.json)。内含目录 revision、源码/测试文件 SHA256、题集 SHA256、角色、统计和限制；代码基线是 `40736977d7a130e9c4fe6c934e5fc699897be9bc` 上的未提交 C/D/E 改动。

- 全来源：53 个冻结来源加材料积木/样板两个登记，共 55 个；1006 个 policy 来源键全部有裁决。653 个去重静态 owner 键双向核对，无缺口。冻结库存 828 条及 115 merge / 371 retire 按原政策对账，32 项采用用户已确认裁决。
- 当前静态清单：38 个 entry、61 个 binding；7 输入、7 工具、8 积木、2 样板变体、13 节点，以及受控资料底线主题。退役、未接线的可选绑定均为 0。实时文档/集合/能力/操作使用 actor-safe owner 投影，不以冻结 DB 快照作全局白名单。
- member：28 个静态 entry；没有试用样板或积木。只有 encounter 对应的“检查一份病历”要求样板；普通 Skill 和 Workflow 原有创建路径保留。试用/可接线和真实业务已验收分开，0 项被提升为已验收。
- 选择回归：未知/退役工具与 adapter、旧 workflow 格式、错误节点版本、迭代内部未知节点、功能关闭/无 executor、资源就绪与漂移、会话资料范围、候选/Apply/直接版本保存，以及 portable 包恢复退役绑定的阻断。
- 页面回归：同一 v2 entries 按七类展示身份/变体、大白话说明和状态；节点、操作与资源接口为切片。DOM 核对身份、说明、待验收/不可选状态和加载失败；旧临床目录、类型/门禁矩阵及 ProductRegistry 矩阵有“历史能力”标记。

指定后端五组共 **457 项通过**：catalog 81、general authoring 301、skill service 12、local package 13、patient material 50。补充 Workflow Studio **38 项通过**。`npx tsc --noEmit -p .`、既有 `npm run test:workflow`、`npm run test:capability-matrix` 和新增目录 DOM 测试通过；policy `--check` 与 `git diff --check` 通过。

所有数据库测试使用 `pharmacy_review_plana_test`。真实模型调用 0；没有主库写入。动态资源回归采用 fake owner/DB 边界，未现场枚举主库资产。100 题仅登记 SHA256，未执行产品卡片评分；N-6、真实数据验收、试用状态提升均留 Later。
