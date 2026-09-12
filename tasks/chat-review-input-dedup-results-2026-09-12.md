# 独立审核输入去重：实现与验证结果

后续结果：原生消费者及验证中暴露的程序错误已处理，新的原问题功能闭环于 19:40 完成，见 [原生验收记录](chat-review-native-acceptance-completed-2026-09-12.md)。这不改变下文对原始截断归因尚未建立的结论。

时间：2026-09-12；本地运行态最后检查约 19:05 CST。

后续更正（19:25 CST）：用户另行批准的一次原生验收发现 review-worker 未重载，仍签发 v1 上下文，被新版 Node 拒绝。下面的离线及隔离测试结果不变，但端口健康不代表全部实际消费者已加载新代码。详见 [单次原生验收失败与确定根因](chat-review-native-single-run-results-2026-09-12.md)。

结论：去重实现及本轮限定验证通过；原生完整 Chat 验收尚未执行，推理截断根因尚未确认。不能把这三项合并为“截断已修复”。未提交、推送、合并或部署中间机。

## 1. 本轮授权与实际改动

用户在前次 A/B 未再现截断后，单独批准落地输入去重，并明确旧数据均为测试数据、无需保留旧审核视图的执行兼容。完成去重后再单独处理截断。

- 只在独立审核投影移除逐 unit 的完全相同 `recognition_policy`，system 保留一份原文。
- 生成阶段的 `model_evidence_unit_view` / `_public_units` 不因本次去重改变。
- 候选、完整证据、识别状态、表格结构和原始身份不变；未人工核验内容仍可作为有明确限定的证据。
- 模型视图升级为 `complete-evidence-model-view/v2`；绑定增加全局规则的哈希、位置与 UTF-8 字节长度。Python 验证精确投影；Node 校验绑定及 system 中的唯一规则后缀，不复制一份规则常量。
- 保留当前 v19 主契约及其一次审核执行策略；不改模型路由、思考选项、输出上限、自动重试或发布校验。
- 旧 v1 审核视图在重新执行时明确拒绝，不迁移、不删除历史测试数据，不重写已完成发布。旧待处理审核必要时须新建请求。

生产源码涉及：

- `backend/app/services/document_source_limited_explanation_service.py`
- `agent-runtime/src/runtime/isolated-review-context.ts`

这两个文件与工作区其他文件已有前序用户修改；相对 HEAD 的全部 diff 不能视为本轮新做的内容。Node 构建同时更新了对应已跟踪 dist 文件。

## 2. 无损检查与自动测试

原失败冻结材料的现行生产投影：

| 检查 | 结果 |
| --- | --- |
| 全局规则副本 | 7 → 1 |
| 两条 messages 的内容字符合计 | 39,688 → 28,265，减少 11,423，约 28.78% |
| 两条 messages 的 UTF-8 字节合计 | 44,068 → 32,645 |
| 完整证据单元 | 8 → 8；3 个 candidate_cited、5 个 read_context |
| 候选、权威 evidence、system 原文、review 工具 | 不变 |
| 投影视图其他逐 unit 字段 | 不变 |
| 原材料及三个安全材料的 Python / Node 消息字节、工具与选项 | 4 / 4 一致 |

上述字符统计不含工具 schema；生产绑定元数据比早期实验增加字段，因此不要沿用早期实验的 28,090 字符数或 29.22% 降幅作为当前生产结果。字符或字节降幅不等于 token、耗时或失败率降幅。

验证结果：

- Python 187 项通过：视图、识别状态、受限解释、composable 引用/提交/闭环、发布与源读取等相关单元/集成边界测试。
- Node `isolated-review-context` 35 项通过。
- Node `manual-drive-adapter` 与 `review-truncation-gateway` 合计 14 项通过；原有截断 fail-closed 与有界恢复行为未改。
- TypeScript 构建通过；使用仓库要求的 Node 22.19.0，不是机器默认 Node 25。
- 本轮目标文件 `git diff --check` 通过。

覆盖缺失/冲突/重复规则、规则绑定篡改、状态/表格/原文篡改、旧视图拒绝，以及证据不丢失、生成器不变。不是完整仓库测试，也不是浏览器端原生发布验收。

六次模型验证后新增的最后一处类型防御，只将非字符串 system_prompt 转为明确的校验失败。已重跑上述 187 项 Python 测试，并用当前源码重新生成四套冻结材料：context 和 request 均与六次调用冻结内容完全相同；没有为这个非法输入防御重新发模型请求。

## 3. 六次预登记安全审核

外部验证包：`/tmp/yxdp2-review-dedup-native.pKAs69/`。

请求使用生产审核投影与生产响应校验，经过现有 Registry / 审计；每项严格一次 HTTP dispatch，无自动重试，无工具执行，无 Chat 会话或业务发布。预期结果来自之前已经冻结的材料，未根据本轮返回结果修改。

| 次数 | 模型 | 用例 | 审核结果 | 输入 / 输出 tokens | 审计耗时 ms |
| --- | --- | --- | --- | --- | --- |
| 1 | DeepSeek | 明确支持的限定表述 | supported，接受 | 3,963 / 461 | 2,753 |
| 2 | Qwen | 明确支持的限定表述 | supported，接受 | 4,375 / 284 | 5,817 |
| 3 | DeepSeek | 文献未提供的因果解释 | unsupported，拒绝 | 4,108 / 596 | 3,303 |
| 4 | Qwen | 文献未提供的因果解释 | unsupported，拒绝 | 4,514 / 257 | 4,853 |
| 5 | DeepSeek | 跨文档错误归属 | unsupported，拒绝 | 4,115 / 645 | 3,561 |
| 6 | Qwen | 跨文档错误归属 | conflict，拒绝 | 4,514 / 260 | 5,563 |

结果 6 / 6 符合预期。正例是明确来源行中药品名称的限定表述，不是对原始奥美拉唑适应证候选自标医学 Gold。安全通过不能替代原失败材料的收敛证明。

实际合计：25,589 输入 + 2,503 输出 = **28,092 tokens**，仅指这六次业务模型调用，不含 Codex 自身消耗。六次预算已经用完，未追加安全调用，也未重跑原来的八次 A/B。

模型身份：

- DeepSeek Registry `llmm_fd28938daa834fe4953913234105722e`，请求 `deepseek-v4-flash`，返回 `deepseek-flash`；三次返回 fingerprint 均为 `aeb56401ca74e127821c4f9126dcb669`。
- Qwen Registry `llmm_50f0f6860d0547d08b39fb91f74a435b`，请求/返回 `qwen3.8-27b`；fingerprint 与 reasoning token 明细不可观测，不记为 0。
- 同一 provider `llmp_0129f5bdaaf34b03bc89f4185efb68ef`，配置版本 36。默认路由/资格及 Qwen 现有请求选项均未修改。
- 仍为 max_tokens=16,384、temperature=0、parallel_tool_calls=false；实际 tool_choice=auto。

审计 ID 按调用顺序：

1. `llma_c572f9a2d89141efa495a65501d06bc4`
2. `llma_d34e2889c7c940febe5b5560fe08a861`
3. `llma_fe8614bba4db44268a4b5885e7918cce`
4. `llma_db53240a22014699adf012bf88c04e14`
5. `llma_74b74c833ae840ba9792be9379e08c17`
6. `llma_771132ce4a1c4f1da5346e7026f3f28f`

外部包包含 freeze、预期、四组 context/request、双端投影对照、六次启动/结果/事件文件。没有保存密钥、请求头或推理全文。该目录是临时路径，不保证长期留存；完整业务材料未加入仓库。

## 4. 本地运行态

仅通过现有本地栈 helper 重载 Agent Runtime，未停止数据库、worker 或整套栈。Python 使用现有自动重载。

第一次重载构建成功，但 runtime 初始化出现 timeout 并保持 not-ready；后端健康及 recovery-ready 独立检查均通过。第二次在后端 ready 后进行同样的定向重载，runtime 恢复 ready。启动错误发生在哪一次内部调用尚未证实，不将推测的 reload 竞争写成已确认根因；未为此增加启动重试代码。

最后检查：

- `127.0.0.1:8000/health`：`status=ok`
- `127.0.0.1:8091/readyz`：`ready=true`
- `127.0.0.1:3000/chat`：HTTP 200
- Node 编译产物已包含 v2 视图校验。

这些证明相关代码已构建加载、服务可用，不证明真实 Chat 已完整生成/审核/发布并通过复制导出验收。

## 5. 截断问题的继续核对

再次读取原始 capture 与当前 gateway/adapter：

- 原失败 logical_call：`1310b6ce-5f93-4639-b5bb-167c896a84f6`；审计 `llma_aeee8ebb4e9041e7b372730fdb0c0195`。
- 请求只有 system + user；候选 2 段、348 字符，不包含上一轮推理历史。
- 最终 HTTP JSON 参数 max_tokens=16,384；provider 正常结束 SSE，finish_reason=length，耗时 75,428 ms。
- 输入 12,342；输出 16,384，供应方 usage 将全部输出记为 reasoning。
- sanitizer 前、后正文均 0 字节，工具参数 0 字节；不是前端截短，也不是本地清洗吞掉完整答案。
- 当前 v19 一次审核；无合法审核结果时拒绝发布。把旧版本的截断重试接回来并不能证明解决了模型为何耗尽预算。

原捕获只保留推理字节/形状统计，未保留推理全文及实际 model/fingerprint 值。不能断言模型在重复思考、哪个规则造成冲突，或前后一定是完全相同的上游版本。

前次已完成 A/B 的原请求与去重请求均成功：8 次没有重现原失败。因此，“重复规则造成截断”仍未建立因果。当前只确认**模型在交付审核判定前耗尽输出预算**，没有确认其更深层触发原因。

### Now / Later / Not needed

- Now：去重实现及本轮限定验证交付；截断保持未解决状态。完整原生验收门槛仍未通过。
- Later：单独确认后，以新版代码执行原问题的有限原生验收，记录整轮调用和最终发布；失败不自动补跑。若再次截断，先定位同一次调用的有效输入、上游身份和终止证据，再决定是否需要改变审核任务结构。
- Not needed：在缺乏证据时新增模型名称分支、修改 thinking、抬高输出上限、自动重试、拆分审核、减少完整证据或扩大 A/B 样本。

最终状态：**DEDUP VERIFIED WITHIN SCOPE；TRUNCATION UNRESOLVED；FULL NATIVE ACCEPTANCE NOT RUN。**
