# PPT 选择与交付回归修复 / 限次验收

当前结论：通用流程的已确认断点已修复，离线回归、既有真实记录回放及浏览器文件入口验收通过。未追加真实模型或 Skill 执行，不将其表述为一次新的完整端到端实跑。PPT Skill 自身稳定性和同会话 PPT 编辑不再属于用户本轮验收目标。此前新增两次执行预算已用完（一次失败、一次成功）。

## 范围与修改

- 原问题会话：`32f1b4cd-d625-471e-bf99-a6ce64c87779`，保留原记录。
- 两个无工具收口入口识别严格、持久化的能力选择控制，跳过不相关的 QFO 恢复。最终只发布 Host 固定选择文本，不豁免模型正文。
- 组合答复从当前 attempt 的 receipt 及绑定的 general_runs 推导失败状态，保留已核验资料，不把子任务失败升级成整个 Chat 失败；同目标成功重试可解决此前失败。
- 活动摘要区分“等待选择能力”“答复已校验；能力执行未完成”。
- code_block_v1 长度截断的唯一一次恢复改用已有 8192 上限，并对正文为空的长度截断使用最小完整代码恢复提示；不增加重试次数、不切换模型、不改全局配置。首次验收 worker 未加载；新增预算轮重载后已确认真实使用 8192。

## 离线验证

- 36 项：能力选择、组合收口与新增回归。
- 264 项：完整 deep_agent_runtime 与 document_composable_chat。
- 37 项：活动展示、QFO 工具失败、组合循环与资料收口。
- 2 项隔离 PostgreSQL 集成：普通及组合选择控制，完成收口、未完成 task 例外、卡片恢复、同会话后续请求。
- `git diff --check` 通过。没有提交、推送或合并。

## 真实验收

会话：`http://127.0.0.1:3000/chat/0602dccd-12af-4cda-837d-1613d8181318`。

1. 普通问题“介绍一下美国和日本的不同”正常返回。
2. 原始后续请求“帮我把这些内容做成5页ppt吧”：
   - parent：`agent_run_43c208a9be652f0c2899878148c89ff965b61e6e33dfd296`。
   - 仅 list_skills、request_skill_selection，无 document_source_quote。
   - 选择 receipt 到最终收口 0.713445 秒，全轮约 9 秒；浏览器确认两个候选。
3. 选择当前发布的 `pptx-generator2`：Skill `71a193d9-ffc1-43aa-a7e2-0d6181a14af6`，version `ffd2da3f-8223-41c8-9ed9-792e60428732`。不是 smoke 替身。
   - parent：`agent_run_e952a9aa3a56aecf926a78cce01722e622b0155eaa3cd495`。
   - 第一次 child：`6b69dd80-928e-4fde-871a-a17dcd84404f`，failed，`llm_empty_after_recovery:truncated`。
   - 自动重试 child：`81583d40-a224-4b39-b8d7-e5e1b5893381`，相同失败。自动重试计入累计两次上限。
   - 两次均 deepseek-v4-flash、HTTP 200、1024 → 4096 completion tokens，仍是旧恢复预算。执行路径由常驻 review-worker 执行，不随 API 热重载更新。
   - 验收前漏检 worker 是否加载新代码，因此不能用此次失败评价 8192 修正是否有效。
   - 达到 2/2 后调用当前 parent 的 cancel，HTTP 200；Host 与 Chat turn 均 terminal。没有第三次试跑，没有换会话、重启后追加验收。

## 首次验收未通过与后续边界

- 没有通过文件生成验收，未进行 5 页 PPT 下载/内容检查及同会话编辑验收。
- 因按用户要求停止 parent，本次失败轮没有最终收口 receipt；失败摘要的真实浏览器落地尚未验证，仅离线测试及原始持久化失败记录回放验证。
- 后续如获准继续，应先检查并重载执行子任务的 review-worker，再明确新的真实执行预算；不能沿用“本次还可以再试”的解释。
- 不扩展到全局模型策略、QFO 架构改造或 Skill 协议迁移。

## 用户新增两次预算后的验收

- 用户再次明确授权两次，自动重试计入；沿用原验收会话，无模型/Skill 版本切换。
- 通过 canonical `lib-local-stack.sh` 的 `start_daemon` 仅重载主工作区 review-worker：旧 PID 72956，新 PID 76286，2026-09-12 09:08:48 启动，cwd 正确。另一个旧工作区 worker 连接 59745/59746，与本次 5432/6379 不同，未触碰。
- parent：`agent_run_ebbc9eaeb25dedf820931f7229ff1e7f59899c9b3ffd794a`。
- 新第 1 次 child：`10dee552-4716-4b7a-a41f-76cce9f871e9`，failed，`llm_truncated_after_recovery:length`。
  - 已真实使用 1024 → 8192 → 2048；8192 响应完整，生成计划，第三轮代码在 2048 上限截断。
  - 暴露剩余预算边界：单次恢复升额不持续到后续代码轮，且恢复额度已经消耗。不能声称单纯升到 8192 已解决稳定性。
- 新第 2 次 child（自动重试）：`6f334f74-aea3-41b9-9bf8-97647a021f4a`，success。
  - 文件：`/Users/ryan/.yxdp2/storage/artifacts/6f334f74-aea3-41b9-9bf8-97647a021f4a/美国与日本对比速览.pptx`，116671 字节。
  - ZIP 完整性检查通过，实际 5 页，主题依次为美国与日本、地理人口与历史、政治制度与国际定位、经济与产业、社会文化与总结。
  - 下载接口 HTTP 200，PPTX MIME 正确，下载内容 SHA-256 与落盘文件一致。
  - 会话 Artifact `art_d301886b06314d4a`，v1；刷新浏览器后“会话文件”显示 PPTX、113.9 KB 与下载按钮。
  - 只检查结构、页数、文本覆盖和下载；未在 PowerPoint 中进行视觉检查，未作事实时效性审核。
- parent 完成，但 finalization 为 `default_agent_composable_evidence_v2`，最终正文仍为“本轮未取得合格原文片段”。刷新后主答复无 PPT 文件卡，文件仍在“会话文件”中可下载。
- 剩余问题是成功文件交付状态被医学发布收口遮蔽，区别于已修复的选择控制、失败状态投影。未追加生产代码修改或真实执行。
- 本轮新预算 2/2 已消耗（1 failed + 1 success）；没有第 3 次，没有同会话编辑试跑。整套流程仍为 NOT READY。

## 后续通用流程修复（用户确认继续后）

- 用户收缩目标：验证通用 Chat → 选择 → 子任务 → 结果/文件回到原 Chat → 可继续，不再追求 pptx-generator2 的执行稳定性。
- 根因分为两层：最终收口只保留失败状态、未保留成功状态；消息已保存子任务 artifact 引用，但历史加载按 source_message_id / 顶层 source_run_id 查找，漏掉了子任务文件，前端也没有独立显示这些引用。
- 从当前 attempt 的持久化 receipt 和父调用绑定的 general_runs 推导成功、失败、部分成功。成功重试只消除同目标此前失败。固定状态不携带 Skill 未审核正文，不豁免语义预检或医学证据审核。
- 加载最终消息引用时，仅从同一 session 的 session_artifacts 取真实元数据；去重、拒绝不存在或跨会话引用、不信任复制的标题。保留原消息和 finalization receipt，不写回历史。
- 主消息独立显示文件“查看 / 下载”按钮，复用已有会话文件抽屉；无需从自由正文推断成功或解析下载地址。现有 terminal authoritative hydration 复用同一个加载入口。
- 76 项后端单元测试通过：选择控制、组合收口、统一文件加载、document_composable_chat；覆盖同目标成功重试、混合结果、未审核正文不放行、跨会话引用不加载。
- 2 项隔离 PostgreSQL 选择/收口/续聊测试通过；前端 Pi DOM 测试通过（含实时/历史消息、文件入口去重、点击）；assistantTurnView 和 messageBlocks 测试通过；TypeScript 无错误，diff check 通过。
- 对真实 parent `agent_run_ebbc9eaeb25dedf820931f7229ff1e7f59899c9b3ffd794a` 做只读事务回放：得到 capability_succeeded、成功子任务 `6f334f74-aea3-41b9-9bf8-97647a021f4a`、一个已验证 artifact，未审核候选正文被排除；失败 receipt 子集回放正确得到 capability_failed。没有创建新 run 或调用模型。
- 浏览器刷新原验收 Chat：最终消息下已出现 `美国与日本对比速览.pptx 查看 / 下载`，点击打开本会话文件抽屉，显示 PPTX、113.9 KB、下载按钮。历史错误正文保持原样，不伪造修复前的结果。
- 本轮没有提交、推送、合并、重启 worker、切模型或追加 Skill 试跑。新的完整模型端到端实跑未进行；PPT 编辑/Skill 稳定性留在本轮范围外。
