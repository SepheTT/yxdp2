# 本地原问题完整链路验收结果

结论：**READY（本轮普通 Chat 原问题的功能闭环）**。当前代码完成检索、读取、独立审核、正式发布、持久化、页面展示、复制与导出。未提交、推送、合并或部署。

这不是“所有模型永不截断”的证明，也不替代固定文档路径、Qwen 全链路、手机断点或医学 Gold 评估。本轮按 evaluation 技能把各阶段分别验收，保留失败记录，不以多次成功覆盖失败。

## 范围与中途修复

用户明确允许处理类似本地阻碍并一口气完成验证，不再逐项请示。

1. 重载当前工作区 review-worker：原 PID 83641 → 12601；保留其他 worktree 进程。重载前工具队列无 queued/running，worker 健康记录 ongoing=0。
2. 第一轮新请求 `db801896-fc0b-412a-b95c-e6d1ec7d3724` 于 19:31:01 发起，19:31:54 失败。不是截断：来源状态校验失败后，失败回执 JSON 序列化再次失败。
3. 对确定的程序错误做最小修复并测试，再重载 worker 为 PID 14399（19:38:30 启动），随后重新进行原问题验收。

### 合并单元格状态范围错误

原文档的目标行有两个自有单元格和两个跨行继承单元格。Host 验证的 structural_ref.cell_ids 包含四个，但 table_snapshot 只使用原始 row.cell_ids 的两个，导致严格的 validate_snapshot 拒绝，错误为 evidence_recognition_invalid。

修改 `document_evidence_status_service.table_snapshot`：识别状态覆盖已验证投影行的精确 cell_ids；要求 table/row 身份一致、ID 非空且唯一、单元格均存在、所有本行自有单元格均包含。空单元格提示也覆盖继承单元格。没有改变原文、来源哈希、矩阵关系状态或 human_review=unknown；没有放宽发布校验或推断缺失内容。

只读历史状态复现定位错误链：validate_snapshot → _validate_full_unit → build_isolated_review_context → _maximum_reviewer_input_bytes → Query 返回来源失败。修复后同一检查路径 status=ok、无异常。复现只在测试进程模拟该已结束 run 的历史 active 状态及原已持久化输入预算，不改数据库、不执行返回工具、不发布答案；这不冒充真实在途执行验证。

### 失败回执 UUID 序列化错误

真实数据库返回的 invocation_id 是 UUID 对象，controlled_execution_failure_result 原样把它放入 execution_failure，写 JSON 回执时抛出 TypeError。

修改 `agent_controlled_excerpt_tool_service`：在该回执的 ID 输出边界显式转字符串；历史失败回执验证对数据库 ID 做同样的精确字符串比较。没有增加全局 default=str、吞掉异常或放宽身份校验。新增测试验证真实 UUID 可序列化且其他 UUID 仍被拒绝。

## 自动测试

197 项相关 Python 测试通过，包括识别状态、模型视图、受限解释、composable 引用/闭环、发布、原文重读和工具失败回执。

本轮新增回归覆盖：

- 继承单元格进入精确识别范围及空单元格提示，人工状态仍为 unknown；缺失单元格拒绝。
- UUID 经 JSON 往返仍保持失败回执的精确身份约束。

目标文件 git diff --check 通过。本轮没有修改 Node 代码或模型参数；前次 Node 测试不冒充本轮重跑。

## 成功原生请求

- 问题：`奥美拉唑的适应症`
- Chat：`c5318020-2ec1-4777-962f-a90dcf8e19f6`
- URL：`http://127.0.0.1:3000/chat/c5318020-2ec1-4777-962f-a90dcf8e19f6`
- run：`agent_run_7206df02fa26a42c7465b2c36041639d2e94407a6b8cb84a`
- 发送：19:38:52 CST；终止：19:40:07 CST，约 75 秒。
- 最终 assistant message：`ca2abf20-797c-5294-a3b2-a86bff2c639b`

| 层次 | 实际证据与结果 |
| --- | --- |
| 检索/读取 | query、find、read 成功；期间一次 read 参数错误按现有有界协议纠正，不是新增重试机制 |
| 原生审核上下文 | complete-evidence-model-view/v2；6 个完整证据单元，3 个候选段，逐 unit 重复规则为 0；Python 重建校验通过 |
| 独立审核 | 同一现行默认模型，system+user，无历史推理；三段 supported、support complete、task completeness complete、within_source_scope |
| 正式发布 | document-source-limited-explanation-publication/v11，status=published |
| 完成资格 | completion_receipt_8c5e3018c75c4d79be555a1ce049c28e，qualified=true、failure_codes=[] |
| 最终化 | assistant_finalization_ccd38dece1a4413aaa4541232647a5a9，default_agent_composable_evidence_v2 |
| 原生终态 | terminal_outcome=succeeded，关联上面的合格完成回执 |
| 页面 | 显示已完成与正式答案；有标题、加粗、分组列表、程序识别提示和依据卡片 |
| 依据展开 | 表 5 展示完整适应证行及表头、来源页码和人工核验状态 |
| 刷新 | 正式答案仍存在，不依赖本轮未持久化的流式 UI 状态 |
| 复制 | 实际剪贴板内容 = “## 资料结果”标题 + 已发布 body_markdown，与持久化消息一致 |
| 导出 | UI 提示成功；下载文件逐字等于已发布 body_markdown；导出接口重新校验来源，没有发模型请求 |

publication_hash：`sha256:ecca41c6650829b20a6989998195c2581e6d018b3aabd7d7d997848e9d43a1f4`。

导出正文 SHA-256：`4ebe29f32204e7e993304e1c9d38ed0e4eaff55264b32055307acfcbbc2786a9`，与 publication.rendered_body_hash 一致。publication_hash 和识别状态扩展也独立重新验证通过。

导出文件：`/Users/ryan/Downloads/controlled-publication-ca2abf20-797c-5294-a3b2-a86bff2c639b.txt`。

## 截断与消耗

本次独立审核 logical_call `8d56d198-9f0f-4a99-981d-a20e14f835b6`，audit `llma_d1d8a0b7ce574bb9bcd41e8e0c1de60b`：

- 输入 7,953 tokens，输出 2,307，其中供应方报告 reasoning 1,847。
- 耗时 10,014 ms；finish_reason=tool_calls，工具参数 845 字节；合法判定并执行成功。
- 保持 max_tokens=16,384；未改变模型路由、thinking、温度、重试或审核发布门槛。

本轮前后两次真实 Chat 调用审计：

| 请求 | Chat/推理调用次数（含自动标题） | 输入 | 输出 | 合计 |
| --- | --- | --- | --- | --- |
| 修复前 db801896 | 4 | 20,814 | 1,254 | 22,068 |
| 修复后 c5318020 | 12 | 203,403 | 7,490 | 210,893 |
| 本轮合计 | 16 | 224,217 | 8,744 | **232,961** |

成功请求的 12 次包含 11 次主链/审核/完成检查及 1 次标题；不是“12 次独立审核”。本轮未重新跑前次六个安全用例。历史状态诊断另调用了检索/嵌入准备路径，不是 Chat/审核调用；其上游嵌入用量未在以上 Chat token 审计中统计，不能声称上表包含所有外部推理/嵌入费用。Codex 自身用量也不在表中。

## 最终边界

本轮证明当前本地实现能走通原问题的完整功能链路，已关闭本次进程不一致和两项确定的程序错误。原始推理截断本次未再现，不能据此宣称已找到其普遍根因或保证未来永不截断。

回答仍有可精简空间（警示级别背景、未确认表格说明）；本轮没有借验收扩展为新一轮表达策略调整。未进行固定文档新请求、Qwen 原生全流程或手机端断点验收。

Now：功能验收交付并停止追加模型请求。Later：仅按用户后续要求处理表达质量或更大范围回归。Not needed：继续刷成功样本、提高预算、模型型号补丁、放宽来源校验。
