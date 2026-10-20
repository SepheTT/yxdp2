# 病历能力真实验收与登记（2026-10-20）

目标：成员创建 → 单份试跑 → 管理员在管理中心找到版本并核对批准 → 成员发布 → 自动固定批量草稿 → 管理员试跑并发布 → 病历中心运行2份合成病历。完成条件是这条真实界面链路及引用/覆盖核对全部通过，离线测试不等于转正。

Now：补齐接线与离线回归，提供真实取证步骤。Later：Claude 在本机执行真实病历验收，用户批准后登记。Not needed：放宽发布证明、成员自批、批量手工编辑、新审计协议、新业务规则。

## 已有机制与全部读取点

- 正式判定：`runtime_capability_catalog_service.build_runtime_capability_catalog` 的逐绑定验收；读取 `runtime_capability_acceptance.json`，不是数据库标志。每个 entry 的全部 binding 都要有完整、指纹相同的 real_data/passed 记录。
- `implementation_hash`：对精确 entry ref、静态 binding（不含 availability）、当前代码依赖哈希映射做规范 JSON 的 SHA-256。依赖路径以同函数的 `dependency_paths` 为准；依赖文件任一变化都会使历史证明失效。
- `Template.catalog()` 读取 `CHECK_ONE_RECORD_STATUS` 构建兼容 payload；`material_blocks.registry.Block.catalog()` 也读取它作为材料 payload 状态；`runtime_capability_catalog_sources.read_definitions` 消费两者，实时目录最终覆盖状态与可选性。因此保持常量 trial，不能靠常量转正。
- `assert_template_selection` 已改为查询同一目录的精确模板版本/变体；模板缺失、未验收、功能关闭都不放行。无模板的自由 material_plan 仍限管理员。
- 保存调用点：`skill_service.create_skill_version`、克隆/派生版本的两个对应入口（文件内3处调用）。试跑调用点：`general_task_service` 的 studio_eval、`skill_run_service` 的 studio_eval（各1处）。它们全部复用 `assert_template_selection`，未增加另一套审批规则。
- `skill_brief.options_from_catalog` → `GET /general-authoring/brief-options` → 表单即时说明；表单准备保留 `form_contract_unavailable`，携带对应中文原因。
- 独立发布边界不变：`patient_record_publish_service.trial_proof`、`encounter_publish_readiness`、`approve_encounter_trial`；真实模型证明、精确内容指纹、病历有效性、报告/覆盖检查、管理员事实核对及审计缺一不可。
- 固定批量发布：`fixed_batch_child` 按固定图与冻结依赖识别；仅该类流程的完整 studio_eval 可以来自当前有效管理员。其它 workflow 仍要求 owner 试跑。图、依赖、输入、模型快照、外部写证明校验保持原样。

## 真实取证（本分支未执行）

1. 用本机管理员会话导出当前 `GET /api/v1/skills/runtime-capability-catalog` 响应到 `/tmp/record-catalog.json`。冻结本次 checkout 内容和部署 revision；运行前后各导出一次并核对相同指纹。不要把运行原文、病人标识或本地配置放进仓库。
2. 根目录执行只读命令（不导入应用、不加载配置、不连接服务、不写索引）：

   ```sh
   python3 scripts/acceptance/snapshot_record_acceptance.py --catalog /tmp/record-catalog.json > /tmp/record-acceptance-snapshot.json
   ```

   输出包含 revision、目录 revision、4个病历模板/输入 entry 的逐绑定指纹、代码依赖哈希。它不执行真实验收、不生成 passed 或审批字段。代码尚未提交时 revision 只是基线，必须同时保存实际补丁/依赖指纹；正式登记使用实际部署 revision。必须确认 API 与脚本来自同一 checkout，脚本不能替维护者证明运行机器一致。
3. 按原 `catalog-verify.protocol.md` 和 `../prompts/catalog-verify.report.md` 执行真实成功及明确失败样例。两个模板 variant 分别验收，`input.encounter` 的各绑定与 `input.list<encounter>` 也分别覆盖；实际声明的材料块仍有独立验收，不要只登记两个模板就声称成员整个路径已开放。
4. 数据集、真实原文与逐条人工核对留在仓库外受控目录；仓库只保留脱敏摘要、哈希和引用。为每个 binding 记录真实运行 ID、路径、已读来源、覆盖/未完成项、正负用例、业务核对人和限制。合法 partial、父运行 success、模拟记录都不能自动算真实成功。
5. 用户批准后，由维护者更新既有 `runtime_capability_acceptance.json` 中相应记录：真实 `kind/status/code_revision/implementation_hash/dependencies/dataset_ref/protocol_ref/result_ref/result_hash/approved_by/approved_at`；结果 hash 对实际脱敏报告计算，审批身份、时间来自真实批准。此脚本没有任何预填批准功能。
6. 登记后用成员重新导出目录，核对可选性；再走完整链路。病历模板、声明材料块、批量输入的验收都要满足，避免单份发布时生成批量草稿仍被目录拒绝。界面上的试跑批准不能替代目录验收。

## 管理员入口和本机界面验收

选择管理中心集中列出“待核对的病历能力试跑”：这里已有管理员角色边界，能发现成员拥有的版本；能力详情页只适合查看某个已知版本，无法独自完成发现。列表只列有有效试跑且尚未批准的未发布病历版本，判定复用 readiness；链接打开精确版本详情及报告。列表不是新的审批规则。

创建页试跑报告下方也有相同核对区。管理员核对事实与出处后点击批准，可填说明；成员看到等待提示并可刷新。详情页现有按钮仅有编辑、回滚等，没有独立发布按钮，因此加核对入口而没有新增一套发布操作。

单份发布后显示批量草稿链接；刷新创建页可从版本 metadata 恢复。固定图继续用现有只读编辑器及“管理员流程试跑”。成员拥有的草稿，管理员的完整图试跑应能作为证明；非管理员或失活管理员、局部试跑、内容/依赖变化不能借用该证明。

顺序验收：成员建/试跑 → 管理员管理中心找版本、看报告及来源、批准 → 成员刷新并发布 → 打开自动批量草稿 → 管理员试跑发布 → 病历中心勾选2份合成病历运行。另测改动内容后旧批准失效、成员不能调用批准/待批准列表接口、固定批量不可编辑。可访问病历的权限仍由已有运行读取接口检查。

## 两个体验问题的证据边界

- 身份：识别候选由 `buildIdentityValues` trim，判定与确认 API 却按原候选字面比较。一个住院号和一个带尾空白的入院日期即可复现“未修改却要求依据”。修为未编辑时保留候选原值，不改变确认 API 或审计语义。纯净两候选也能直接确认，真实编辑及手工补充仍需依据。历史走查是否恰好含尾空白，未获得候选原始响应，不能声称已经证实。
- 自动分栏：界面此句对应 `quote_unlocated`，后端只在第二次摘录仍存在定位错误、且所有非 notes 栏都未放置时返回。格式/模型调用失败走 `model_failed`，前端文案不同。原文精确或仅宽度/标点/空白差异的摘录可定位；改写摘录不可定位，离线测试覆盖用户提供的片段。工作区没有 `storage/dev-processes`，未提供完整原文及两次模型响应，本分支未调用模型，不能确认历史失败是何种摘录错误；未修改匹配器、提示词或添加关键词兜底。Claude 本机需查看同次调用的 `form_describe_partial` 原因及受控模型返回后再决定是否有代码根因。
