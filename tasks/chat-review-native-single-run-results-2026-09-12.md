# 去重后的单次原生 Chat 验收

后续结果：用户授权处理本地阻碍并继续验证后，已修复并完成新的原问题闭环，见 [完成验收记录](chat-review-native-acceptance-completed-2026-09-12.md)。下文保留本次失败证据，不覆盖为成功。

结论：**NOT READY / 验收失败**。失败原因是本地执行进程版本未同步，不是模型输出截断。本轮只提交一次问题，失败后没有点击重试或追加模型调用；没有修改生产代码、重启服务或部署。

## 本轮边界

用户确认发起一次原问题的完整 Chat 验收。使用 evaluation 技能，将流程、审核、发布与页面展示分别判断，不以模型 HTTP 成功代替业务完成。通过浏览器的新任务入口发送原文：`奥美拉唑的适应症`。

- Chat：`f3b3d182-a558-4a32-ba64-5b78e0bd45ec`
- URL：`http://127.0.0.1:3000/chat/f3b3d182-a558-4a32-ba64-5b78e0bd45ec`
- runtime session：`agent_chat_7a31564501f656ecac234ca063945ded`
- run：`agent_run_ad081187d7819465117de7b9b10d0eca2776acea7f171a12`
- 发送时间：2026-09-12 19:22:21 CST；Host 终止时间：19:23:30 CST。

## 结果和证据链

1. 检索、三次 find、一次 read、一次 explain 均执行完成。find 中一次返回 no_match，其余定位成功。
2. explain 冻结了一个候选段、六个完整证据单元；实际签发的是 `complete-evidence-model-view/v1`，其中四个 unit 仍带重复 recognition_policy。
3. Node 在准备独立审核请求时拒绝旧视图。原生 `agent_operation_index.snapshot.lane_last_result.error.message` 为 `agent_review_model_view_version_unsupported`，terminal_outcome 为 failed。
4. 六次主链模型调用均以 toolUse 正常结束；第七次独立审核模型调用没有发生。本例不能作为“截断再次发生”或“截断已解决”的证据。
5. `completion_receipts` 与 `assistant_finalization_receipts` 均无该 run 记录。没有 review/submit 工具动作，没有正式答案发布。
6. 页面显示“未能完成”“本轮未能完成，已完成的动作记录仍保留”。复制、导出和正式答案排版验收不适用，不能记为通过。

## 根因：遗漏了实际生成审核上下文的 worker

当前磁盘源码与 fresh Python import 均返回 v2；8000 API 的自动重载进程于 18:58:26 启动，8091 Node 于 19:00:35 启动。但真正执行 document_source_quote 的不是 API 进程：

`internal/agent_runtime.py` 接受异步工具并 enqueue → `app.worker.run_agent_runtime_tool_job` → `agent_default_tool_executor_service` → `execute_controlled_excerpt_tool` → `build_isolated_review_context`。

承担本次 explain 的 **review-worker PID 83641 于 17:21:12 启动**，工作目录为当前 yxdp2，启动命令没有自动重载选项。它一直保留旧版本模块。

确定归属的证据：

- explain invocation：`01a0955b-ab7a-71ca-ba8a-6c47735c250b`
- receipt：`tool_receipt_c418dba55e524f028f1c9650c8fa7d3c`
- PID 83641 的 stderr 指向 `storage/dev-processes/review-worker.err.log`。
- 该日志 1615–1616 行记录 19:23:28 执行上述 invocation 并返回相同 receipt。
- 该 receipt 的 reviewer_context 明确为 v1；Node 的持久化终止错误明确拒绝 v1。

因此根因不是泛泛的“端口不健康”或“代码目录错误”，而是**前次只重载了 Node，依赖 API 自动重载，却遗漏了实际签发审核上下文的常驻 review-worker**。这是前次本地切换及验收判断的遗漏。

另发现一个其他 worktree 的 review-worker PID 60079；本次 invocation 已明确由 PID 83641 执行，不能将 PID 60079 归为本次原因。该进程环境中的 PG_DSN 与当前 worker 不同；没有停止、改动或清理它，也没有扩大成全机 worker 治理任务。

## 实际模型调用与消耗

同一现行模型 `deepseek-v4-flash`；一次 Chat 展开 **6 次主链调用 + 1 次自动标题调用，共 7 次**。所有审计 retry_index=0、error_kind=null。

| 调用 | 输入 tokens | 输出 tokens | 耗时 ms | audit_call_id |
| --- | --- | --- | --- | --- |
| 标题 | 72 | 104 | 2,599 | llma_28af011d66be4b24a905a117687d5443 |
| 主链 1 | 8,965 | 152 | 2,292 | llma_83118e753ca042f4ad993c0b94713b63 |
| 主链 2 | 15,875 | 1,244 | 7,740 | llma_fc18aae2d65b4d3390c08663797225cd |
| 主链 3 | 22,874 | 1,915 | 11,120 | llma_6d950d5639dd44d390770cd5431244f8 |
| 主链 4 | 22,725 | 986 | 5,980 | llma_2b79d9e5a3aa44af9cf010cd1f5e3341 |
| 主链 5 | 29,833 | 983 | 7,514 | llma_67e02c5fa9bb46d59eb8414ef9e6164e |
| 主链 6 | 29,637 | 2,990 | 15,520 | llma_3d76f73fc5ee4c4bb588970bb078bbe1 |

合计 **129,981 输入 + 8,374 输出 = 138,355 tokens**，不含 Codex 自身使用量。不把一次用户问题表述成一次模型调用。

## 对前次报告的更正与下一步

前次报告中端口健康、Node 构建加载、离线与六次隔离审核测试结果仍成立；“本地已加载全部相关改动”的判断不成立。真实工具消费者未更新，前次测试未覆盖这个运行态事实。

- Now：报告失败及上述确定根因，保留本次记录，停止重复验收。
- Next：仅定向重载当前工作区 review-worker；先核对在途任务与新进程加载状态，再另行获得一次真实问答预算。不要以 fresh shell import 冒充旧 worker 的已加载状态。
- Not needed：修改模型参数、增加自动重试、放宽 v1 拒绝门槛、恢复旧视图兼容、重启整套基础设施、清理无关 worktree 进程。

本轮原生验收 **NOT READY**；原始模型推理截断根因仍未确认。本轮未授权扩展测试，因此未自动修复进程后再跑第二次问题。
