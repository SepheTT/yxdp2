# 聊天能力输入绑定原始请求

状态：PARTIAL。通用输入绑定修复完成，相关回归通过；完整平台验收有 1 个未改动的能力详情页 DOM 失败。真实 PPI 链路完成，但走独立 pinned 入口，不能当作新 `run_skill` 绑定逻辑的真实验证。

## 目标、根因与范围

目标：`content_source.kind=request` 时，技能实际收到服务端冻结的用户原文，模型短句不能替代全文；超过 24,000 字符明确失败；运行记录能确认输入来源和长度。

已读工作区 AGENTS.md 的 Decision and Execution Standard、两份优先文档，以及上一轮报告的“长文本输入检查”。原链路保存了 `execution_request` 和 `content_work_context.original_request`，选择续轮也恢复原请求；缺口在共享解析器仍返回模型工具参数，而不是这些冻结文本。

Now：只修改通用来源解析及 `run_skill` 调用点。Later：独立处理既有 DOM 门禁失败。Not needed：PPI 专用路由、技能资产/发布配置修改、模型政策调整、扩大真实测试轮次。本次属于平台宿主输入修复，不涉及技能创作或接线。

## 实现

- `chat_content_work_context_service.resolve_content_source` 的 request 分支接受宿主冻结请求。`run_skill` 从服务端 `execution_request` 传入；兼容原有宿主消息/内容快照。选择续轮使用已经恢复的原请求，不使用确认消息或模型转述。
- request 不裁剪、不 strip 正文；24,000 字符按冻结原文检查。超限返回既有 `content_source_too_large` 和“当前请求超过 24000 字符，请缩小范围”；没有原文快照时明确要求重新发送完整内容，不回退到模型参数。失败发生在预留/启动子运行之前。
- 子运行现有 `options_json.content_work_context` 记录 `input_source=host_frozen_request`、`input_text_chars`、`input_text_sha256`、`model_input_text_mismatch`；规范输入快照在 `inputs_json.input_text`。`general_runs.input_text` 的既有 2,000 字符预览列不能用来判断实际输入是否截断。
- previous_answer、artifact、current_evidence 的解析不变；request 的文件传递规则不变。
- pinned 的 `build_pinned_skill_input_text` 是独立入口，不调用上述解析器，按本任务“若共用则一并”的边界保持原行为。

## 离线验证

| 检查 | 实际结果 |
|---|---|
| Node 全量 | 301 通过，0 失败、0 跳过 |
| Python 相关 | 162 通过，0 失败、0 跳过；新增输入绑定用例 9 项 |
| TypeScript | agent-runtime tsc --noEmit 与 tsc 构建通过；dist 已同步且与 HEAD 无差异 |
| 完整平台验收 | 2,654 项，2,653 通过、1 失败、0 错误、0 跳过；耗时 678.481 秒 |
| diff 检查 | git diff --check 通过 |

新增回归检查实际传入 `run_skill_sync` 的文本及运行记录：模型只提交短句、原文空白保真、相同模型文本、24,000/24,001 字符边界、缺失快照拒绝、原请求与附件同时传递、选择确认续轮、`accept_turn` 恢复原快照后接入实际执行调用、previous_answer 不受影响。artifact 等来源另由既有来源解析回归覆盖。

首轮相关测试为 162 项，2 失败、1 错误，均为夹具字段缺失或修改夹具时的期望不一致；修正夹具后全部通过，初始日志保留，不算通过证据。

完整门禁唯一失败：`test_ability_details.AbilityDetailsFrontendTests.test_details_and_entry_dom`，内部 `SkillDetailPage.dom.test.tsx` 的 “trial permission failure and missing files are explicit empty states” 等不到空态文本。该组 22 项，21 通过、1 失败。页面、DOM 测试和 Python 入口均与 HEAD 一致，未修改或跳过。没有为了关闭此独立问题扩大范围。

测试使用共用文件锁，一次只跑一套；每套启动前检查 pg_stat_activity，>=45 时按每分钟一次等待。实际启动检查为 25/31，真实实例启动前为 25。两次任务测试库均已删除。manifest 只在末尾增加本回归分组。

证据：`skill-input-binds-original-request.evidence/node-retry.log`、`python-related-retry.log`、`acceptance-retry.log`、`offline-summary-retry.json`、`initial-python-related-retry.log`、`unrelated-dom-identity.json`。

## 一次真实链路

使用指定主仓 `scripts/dev/run-with-local-env.sh` 加载配置；既有实际模型为 qwen3.8-27b，未更改配置。backend 8019、Node 8119、独立 Redis 6419/db 13、独立 schema `agent_runtime_reqbind_20261011`；禁用隔离后端的全局启动生命周期，未重启 8000/3000。捕获目录在本工作区，临时输出存储在 `/tmp/reqbind-live-storage-20261011`。

沿用上一轮 7,820 字符合成病历，无真实患者信息。新 enhanced 聊天产生 1 个可恢复选择事件，通过正常 `/chat/pinned-sessions/fresh` 接口选择已发布“PPI处方点评（通用逐项版）”，再按接口返回首轮提交运行。只发送这一条链路一次，没有重试病历输入或能力运行；排队中的启动器在发送输入前更新过一次，不产生模型调用。

| 指标 | 结果 |
|---|---|
| 原文字符数 | 7,820 |
| 实际技能 input_text 字符数 | 7867，来自完整 inputs_json 快照 |
| 实际文本是否逐字等于原文 | 否；多出 47 字符的既有 CURRENT_USER_MESSAGE 包裹标记 |
| 原文正文是否完整一致 | 是，全文完整包含且正文 SHA-256 一致 |
| 技能运行状态 | success |
| 模型调用 | 20：选择阶段 2 次，技能 general_task 18 次 |
| 技能运行耗时 | 112.645 秒，持久化 duration_ms |
| 整条链路耗时 | 128.477 秒，客户端单调时钟 |

原文 SHA-256：`7e94dd11f8348ca6384c3a1151e80434f81fd3c3f32f0b5b9bc35f38a0d47a4b`。

实际 input_text SHA-256：`ad04339019e045dc39ea7db9ece94cf539217543067105551a6f5e97df659f8a`。

此实际 pinned 运行没有新增 `host_frozen_request` 字段；它的 `original_user_request` 与原文全文一致，规范输入快照保留全文及包裹标记。新 request 解析器及普通选择续轮的来源标注，由上述 Python 执行边界回归证明，未声称本次 pinned 运行验证了它们。

最初汇总误用了 2,000 字符预览列；发现后只读重取完整快照，没有重跑。以 `live-verified.json` 为最终输入指标，`live-result.json` 保留初始采集，不能用其预览长度判断输入截断。真实证据另见 `live-selection.json`、`live-dedicated.json`、`live-isolation.json`、`captures/`。

## 收尾

私有进程全部退出、私有端口关闭；8000/3000 监听 PID 与开始时完全一致。临时测试库剩余 0，真实 schema 保留审计。2 份模型捕获的已知凭据匹配、可疑凭据字段和 URL 内嵌凭据均为 0。三处任务创建的依赖链接已移除，保留原有 `.codex-out/`。

生产文件仅 2 个；另有新增回归模块、旧诊断预期和宿主快照夹具调整、manifest 尾部追加及本报告/证据。未进行 Git 写操作、提交、推送、SSH、技能发布或主仓修改。提交由 Claude 处理。

最终判定：PARTIAL。输入绑定修复及相关回归完成；完整平台门禁尚未通过，真实 PPI 使用独立 pinned 入口而不是 request 解析路径。停止追加测试或扩大修复范围。
