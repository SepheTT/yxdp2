# Chat 连续制作与修改 PPT：实施验收与复审

日期：2026-09-05

结论：**实现测试通过；真实端到端通过；代码复审 APPROVE；交付 READY。实现已直接快进合并至远端 `main`；未创建 PR、未走 CI、未部署到实际用户环境。**

## 1. 身份与边界

- 实现基线：`f58b98c178de3ee9b6d1dc32d6a288f5d3ee8a7a`。
- 实现提交：`4f702ff71d4df4384ec616481a68a0568c4fbdb3`，提交信息含 `[skip ci]`。
- 隔离分支：`codex/chat-continuity-ppt-child-run-20260905`。
- 隔离工作树：`/Users/ryan/.codex/worktrees/chat-continuity-ppt-child-run-yxdp2`。
- 实现工作树文件清单 SHA-256：`8aa25803f5be1594a0503ddc8e467df2c2b6b12442a3e365db098e67fdfcc2ca`。计算对象为当前所有非 `tasks/` 改动文件的排序路径与逐文件 SHA-256；未用提交冒充代码身份。
- 未修改两个现场目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2`、`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pr553-postmerge-main-20260904`。
- 未改变生产数据库、共享服务、全局模型路由、已有 Skill 指针或临床证据政策。
- 真实 smoke 只使用合成材料、隔离数据库 `yxdp2_ppt_smoke_20260905_1315` 和隔离存储 `/tmp/yxdp2-ppt-smoke-20260905-1315`。
- 已推送功能分支并将同一实现提交非强制快进至远端 `main`；未创建 PR、未调用或等待 CI、未执行实际用户环境发布。

## 2. 已实现范围

### G0：PPT runtime 可执行性

- 本地 `skill-runtime:latest` 已重建，镜像 ID/摘要：`sha256:f0271b472b2156e0aa7f49d20ff8229468cf4c1d468030980973cd0bd0988bb5`。
- 固定依赖：PptxGenJS `4.0.1`、markitdown `0.1.7`；Node 全局包路径固定为 `/usr/local/lib/node_modules`。
- `scripts/verify-skill-runtime-ppt.sh` 已真实验证：PptxGenJS 生成 PPTX、markitdown 读取、定点修改第二页 OOXML、第一页 XML 不变。
- 修复了 Bash 3 环境下空数组构建失败；新增可重复运行的 PPT runtime 探针。
- 真实模型返回的全角 DSML 代码包装已按固定语言白名单解析；未知语言和模糊 `ll_code` 仍不执行。
- Skill 明确指定 PPT 库时以 Skill 为准；只有 Skill 未指定时才使用 python-pptx 默认建议。

### G1：同 Chat 选择与素材绑定

- selection origin 由持久化 host selection receipt/turn 产生，前端按钮和编号回复提交 `selection_source_turn_id`。
- 同一 origin 在 session 行锁事务内原子消费：同 target 重放复用原 continuation，不同 target/过期卡片返回冲突，不重复执行。
- 原制作请求与用户可见选择消息分离；选择消息不会覆盖执行请求。
- host 冻结最近一条合格可见 Assistant 正文、可见引用和最多 10 个已交付 PPT 候选；不接受客户端正文、hash、run/path。
- `content_source` 三分支为 `request`、`previous_answer`、`artifact`；后二者由 host 精确解析。未声明、歧义、越权、超预算均在子执行前失败。
- previous answer 与引用以数据段传入子 Skill；不进入 system prompt，也不携带父 receipt/token。
- inline 候选留在当前 Chat；dedicated 候选在普通 Chat 中不可点击，不再暗中创建/跳转新任务。

### G2：指定 PPT 续改与交付

- 仅支持当前会话、已交付、成功 run-backed、不可变版本链的 PPTX。
- host artifact 通过原会话 ACL、版本/content_ref、路径、OOXML、扩展名、数量、大小和 launch contract 校验。
- staging 使用唯一 artifact ID 文件名，复制后再次计算 SHA-256；缺失、替换、重名或 hash 变化均 fail closed。
- 修改创建新 general run 和新 Artifact，旧文件不覆盖；来源 artifact/version/run/path/hash 写入持久化输入快照。
- artifact completion 成功要求：格式/数量满足合同、文件可解析下载、原 Chat 的 `session_artifacts` 存在、父消息关联存在。
- 子执行成功但交付失败会返回 `child_artifact_delivery_failed`，不伪装成功。
- 新增只重建既有 artifact 关联的 retry-delivery API；不调用模型、不新建 run、不改旧 receipt，恢复事件最多写一次。
- Stop 会将 parent tool cancel 通过事务 advisory lock 传播给已创建或竞争创建的 child run；取消 receipt 为 `cancelled/effect_committed=false`，取消产物不回流会话。

### G3：隔离 PPT Skill 资格化

- Skill：`8650c3dd-e70d-42ea-8f13-97618fa747ff`。
- Version：`48c17195-f7c4-4a44-91e7-14e7d9cbb9f1`，名称 `continuity-v3-smoke-r3`。
- 隔离库内按正常版本流程发布；未切换实际用户环境。
- 合同：v3、`mode=job`、`result_surface=artifact_preview`、`runner_scope=general`、输入 `pptx`、输出 `pptx`、`max_files_per_run=1`、`max_file_size_mb=50`、completion `artifact/min_count=1/artifact_file_v1`。
- Default Agent 资格检查 7/7 通过；隔离模型健康记录 `llmh_8bbf73d7b14649e992889e4da39e4983`。
- 真实测试模型：`deepseek-v4-flash`；未使用或保留被禁模型/供应商。

## 3. 两条真实“生成→修改”链

### Chain I

- Chat session：`6d326a32-95e8-4fc2-b408-787132143f6b`，最终仍为 `active/chat/pi_v1`。
- previous answer 来源正文 SHA-256：`66c7daabf9472a99be43813ef5db5ce3d5dfa71ce0c4eac8c98c4d45d75de285`。
- 生成 run：`2b90763d-c4b5-4a65-88e0-39b3fda3ed4f`，Artifact `art_37c6e2404d884a5b`。
- 生成文件 SHA-256：`36235cfa82289362e75e1abbc6b0928a298d73f6e2e81961dbed50e41ebcff40`，52,040 bytes，43 个 ZIP entry。
- 修改 run：`38ee7058-f80f-464a-9ca8-1e355141edde`，Artifact `art_14ef874defc44935`。
- 修改文件 SHA-256：`66aeb4e150f6115490a08c064fd0037bb8c8f35d711c445baa6a0e9d362b945a`，52,040 bytes，43 个 ZIP entry。
- staging 来源保存为 `art_37c6e2404d884a5b`，来源 hash 与生成文件完全一致。
- 第一页 XML 两版均为 `9af8b1051d04edaca4eacff7ad9659aa23dc88182a71fabb20ee7ef576bf48ad`；第二页从 `dc8a86dfcc05aa018f314fea983fb2e46b742f14f6254f0dc6b0c6f2ab6b284a` 变为 `b489f3d13b1193e50018d2931a0ef9e8513530ece56ccd47cf14f391d6718331`。

### Chain J（最终视觉验收链）

- Chat session：`25a81962-41c3-47fe-980d-e6fe912c43c0`，最终仍为 `active/chat/pi_v1`。
- 素材唯一标记：`CHAINJ-SLIDE1-7421`、`CHAINJ-SLIDE2-9635`。
- previous answer 来源正文 SHA-256：`320791b05f43ef770531c3abe7f6f3c22ed3335c70e64a85ee228e1eb09b7be1`。
- 生成 run：`64d4b3e7-7b42-4b62-a27b-988b9b8c26a2`，Artifact `art_3b7dad7262364f91`。
- 生成文件 SHA-256：`5d1045c4d38e51f6519fc1f6b6bffe64bceb42ccb9adda428eafa4bb23af2c67`，53,652 bytes，43 个 ZIP entry。
- 修改 run：`2864337e-d644-4659-98c9-0e4beffe3a18`，Artifact `art_e71546d5f62b49a2`。
- 修改文件 SHA-256：`9920bc4ab96c5153d49b41798ec4d59b9c86cc8b72a48cf61cd19ea016401c27`，53,652 bytes，43 个 ZIP entry。
- staging 来源保存为 `art_3b7dad7262364f91`，来源 hash 与生成文件完全一致。
- 第一页 XML 两版均为 `0edb7aa73920e77a3fd44625b3d6ffb0d79ecbec4228572896aac846bad46866`；第二页从 `1d112b35c8756b9f6b3d5feae9e0372d0c2ab8ccada518c648edc503d964841d` 变为 `bb817b770fb476b6f39c8e15b35a248a9b7ee472f6ae2fc9d1f855cb65bec815`。
- markitdown 实读证明第二页标题由“生产验证”改为“交付验证”，两条唯一标记和正文均保留。
- Quick Look 对生成版和修改版逐页检查：未见截断、重叠、越界或不可读字体；第一页视觉不变，第二页目标标题变化。
- 两次生成、两次修改均 `status=success/run_purpose=agent_child_skill`；四个成功 run 各有且仅有一个同 Chat Artifact。

## 4. 取消与医学引用真实证据

### 取消链

- Chat session：`f12e0878-90ef-44b2-a0b4-ecae9aee2c76`，仍为 `active/chat/pi_v1`，未新建顶层 Chat。
- parent turn：`chat_turn_39344cade07a3edf3945361bd4a6561c32efc98571ad2499`。
- parent runtime：`agent_run_39344cade07a3edf3945361bd4a6561c32efc98571ad2499`，终态 `agent_run_cancelled`。
- invocation：`01a07086-f0eb-703a-ac94-99c0c3e91689`，job 终态；取消时间 `2026-09-05 15:45:02.612929+08`。
- receipt：`status=cancelled`、`effect_committed=false`、`error_code=agent_tool_cancelled`。
- child run：`145b78b3-da14-43d8-9980-e748132f5102`，`status=cancelled`、`error=user_stop`，取消请求 `15:45:02.614685+08`，结束 `15:45:13`。
- child sandbox 在协作取消生效前已落出一个部分文件，但该文件未桥接：该 child 的 `session_artifacts=0`，不会进入后继候选，也不会被报告为成功交付。
- 浏览器同页更新为“已停止处理 / 调用专业能力 已停止”，没有依赖手动刷新。

### A9 合成医学引用

- Studio eval run：`715fb78d-24c4-42b8-bd86-827f8818db63`，`status=success`。
- 来源正文 SHA-256：`454588b256e9aef2e8d598511f25278e442ae74b9c5a0776c3d85d855ce18d8b`。
- 输出 PPTX SHA-256：`5c8bd02601b28fcb2be2d979f9154da00230e100f1dca922c7eaaffa2cdbf633`，56,865 bytes，43 个 ZIP entry。
- 第一页保留原合成陈述和 `[src1-a]`，未新增剂量、诊断或治疗结论。
- 第二页保留 `source_ref=src1-a`、文档名、文档 ID、chunk ID、page 7、message ID、locator kind、usage 和原摘录。
- `source_citations` 只传用户可见定位；`receipt_seal`、`runtime_owner`、`origin_run_id` 未进入素材或 PPT。证据 token 表中无该 run ID 的记录。
- Quick Look 逐页检查通过，无截断或溢出。

## 5. A1–A10 验收矩阵

| 编号 | 结论 | 证据类型与结果 |
|---|---|---|
| A1 | PASS | Chain I/J 真实浏览器 + 模型 + DB：同 session、previous_answer hash 持久化、Skill/version 固定、真实可下载 PPTX；没有 dedicated 跳转。 |
| A2 | PASS | 两条真实续改链：host staging hash 等于上一版；原文件 hash 不变；第一页 XML 完全相同、第二页 XML 与文本目标变化；新 Artifact 回原 Chat；刷新后候选可恢复。 |
| A3 | PASS | 前端按钮/编号同入口；PG 集成验证 origin 原子消费、不同 client ID 重放/竞争；单测验证冲突、过期和 version 固定；真实选择后只产生一次执行。 |
| A4 | PASS | 单测覆盖候选不完整、多份无关 PPT、缺少/歧义 artifact ID；均在子 run 前澄清或失败。 |
| A5 | PASS | 单测覆盖 ACL、跨会话、路径/链接逃逸、文件替换/删除、重名、类型/大小/数量、缺少显式文件合同及复制后 hash；全部 fail closed。 |
| A6 | PASS | 单测覆盖生成失败、假 PPTX、无输出、bridge 空/部分失败；API 测试证明 retry 只桥接既有 run、Artifact 幂等、旧 receipt 不变；前端投影测试证明失败与恢复事件刷新后可见。 |
| A7 | PASS | 真实 Stop 链证明 parent/tool/child 取消传播且零会话 Artifact；既有 never-replay/unknown-effect PG 测试全绿；选择卡 terminal-tail 无刷新出现。 |
| A8 | PASS | 254 项深度运行时回归、51 项 Pi/PostgreSQL 集成、前端 55 页生产构建通过；普通回答、显式专用入口和排除入口的 owner 未被改写。 |
| A9 | PASS | 真实合成医学 PPT：引用定位保留、无新增医学结论、无父 evidence token/receipt 凭据转移。 |
| A10 | PASS | 单测验证 24,000 字符合并预算：超限明确 `content_source_too_large`，不截断、不启动子 run、不增加模型压缩调用。 |

硬指标：意外新 Chat/归档 0；重复执行 0；错误素材 0；缺文件却报成功 0；四条成功 Chat 产物均具备父消息关联与来源链。

## 6. 自动化与构建结果

- 目标后端单测：`366/366 PASS`。
- 深度运行时全套：`254/254 PASS`。
- PostgreSQL 集成（隔离数据库）：`51/51 PASS`。
- Artifact 文件校验：`10/10 PASS`。
- 前端 Agent Activity：`23/23 PASS`。
- 前端 capability selection：PASS。
- TypeScript `tsc --noEmit`：PASS。
- Next.js production build：PASS，静态页 `55/55`。
- `git diff --check`：PASS。
- runtime PPT 探针：PptxGenJS create、markitdown read、XML targeted edit 全部 PASS。

## 7. 实施后复审

复审以当前工作树、实际运行、数据库记录、PPTX/OOXML、浏览器渲染和完整测试为准，不接受计划中的预期作为完成证据。复审过程中发现并修复：

1. previous answer 引用只持久化但未确定性进入子输入；已改为与正文一并作为数据传入。
2. selection 卡的 Assistant 终态正文可能被误冻为下一次 previous answer；已按持久化 receipt 控制类型排除。
3. host-only artifact 在 launch contract 为空时可能提前返回；已强制显式文件合同。
4. host recovery 在已有正文/产物但来源未决时可能虚构 `request`；已改为仅复用已选来源，否则保持澄清。
5. terminal-tail hydration 可能被较旧 terminal run 触发；已限定只检查最后一个进度项且每 run 最多一次。
6. 取消状态原先可被当成普通失败观察后继续 parent；已改为直接终止 parent，并验证取消产物不回流。
7. 当前模型的全角 DSML 包装与 runtime 的 Node 可见性不一致；已用窄白名单和实际镜像 manifest 修复，不放宽未知代码执行。
8. 测试夹具仍宣称可委派却缺当前 v3 completion/action；已升级夹具，未削弱生产 gate，254 项全套重新跑绿。

未发现剩余 P0/P1/P2 阻断项。

复审结论：**APPROVE**。

交付结论：**READY**。

## 8. Now / Later / Not needed

- Now：已完成并验证“普通 Chat 持有会话 + 内部 child run + 首个 PPT 生成/续改闭环”。
- Later：Word/Excel 各自资格化、长期子线程、后台并行、多文件分支编辑、跨 Chat 引用。
- Not needed：全局开启旧产物继承、迁移知识库、更换 Agent 框架、批量放宽 `can_delegate`、全局模型/部署政策修改。

## 9. 权威交付文件

- Chain I：`tasks/validation-artifacts/chat-continuity-ppt-child-run-2026-09-05/chain-i/generated.pptx`、`chain-i/edited.pptx`。
- Chain J：`tasks/validation-artifacts/chat-continuity-ppt-child-run-2026-09-05/chain-j/generated.pptx`、`chain-j/edited.pptx`。
- A9：`tasks/validation-artifacts/chat-continuity-ppt-child-run-2026-09-05/chain-a9/synthetic-medical-citations.pptx`。
- Chain J 与 A9 的 Quick Look HTML、截图及其他探测证据位于同一 validation-artifacts 目录。

隔离前端、后端、worker、Node runtime 和预览服务均已停止；端口 13000、18000、18091、18888 无监听。临时 staging、构建目录、依赖软链和误生成 dist 文件已移入系统废纸篓，可恢复；验收 PPT 与截图保留。已重建的本地 `skill-runtime:latest` 镜像保留供后续验证或发布阶段使用。
