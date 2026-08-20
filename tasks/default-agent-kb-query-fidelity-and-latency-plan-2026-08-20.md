# Default Agent 知识库查询保真与延迟收敛开发计划

## 1. 单一目标

让 Default Agent 对“包含数值、单位、比较边界和多个回答维度”的临床知识库问题，在一次完整混合检索内保留用户关键约束、取得可核验证据并停止继续检索；同时让 embedding 降级原因可安全诊断，并在不损失证据的前提下降低热态 reranker 延迟。

本计划解决的是通用检索链路问题，不针对“儿童流感”或“15 kg”写特例。

## 2. 已证实的因果链

### 2.1 真实复现

- 文档 `儿童流感诊疗及预防指南(1).pdf` 已成功解析并建立 360/360 个可检索分块；第 8 页明确包含 `≤15 kg` 的奥司他韦治疗与预防剂量。
- 两次真实 Chat 均最终正确回答并引用第 8 页，说明文档和索引不是缺失根因。
- 首次搜索把用户的 `15 kg` 边界丢掉，候选中其实已包含正确表格行，但 Agent 仍发起第二次搜索。
- 两次首搜的 embedding 均约 0.32 秒成功；第二次 embedding 均约 0.30 秒立即返回 `error`，不是超时。当前状态码把不同非超时失败压成同一个 `error`，无法进一步定位。
- reranker 已预热，仍对 36 个候选持续耗时约 7.35 秒；这不是冷启动。
- 39 秒会话中，额外模型决策轮和最终生成占主要时间；仅增加工具硬超时不会解决根因。

### 2.2 代码根因

- 系统提示要求“短、区分性强”的检索词，却没有要求保留原问题中的数值、单位、比较符号、日期/版本和全部请求维度。
- `search_skill_kb` 对 Default Agent 双层检索已有“一次上限”的设计，但计数器是 `build_search_skill_kb_runtime_tool()` 内的局部闭包；每个异步工具任务会重建工具集，所以跨 Agent 轮次计数归零。
- Host 冻结目标已经持久化 `current_user_message`，但查询执行层尚未用它做约束保真检查。
- Host 只持久化 capability/orchestration/runtime counters；知识库搜索次数没有纳入持久化的、原子预留的 Host 预算。
- `embed_texts_with_status()` 只返回 `remote_ok/timeout/error/placeholder`，丢失了可安全分类的 HTTP、协议、维度和响应结构信息。
- reranker 对全部召回候选逐对打分后才截断；当前 36 候选产生约 7.3 秒热态延迟。

## 3. 完成条件

### 3.1 正确性与停止条件

1. 对原始儿童流感问题，送入检索执行器的首个查询保留 `15 kg`（或等价 `15公斤`）以及“治疗、预防、剂量/疗程”等请求维度。
2. Default Agent 双层知识库在同一 runtime run/attempt（本系统中对应一条用户消息）中最多执行一次 `search_skill_kb`；限制以持久化的 invocation ledger 为事实源，跨模型轮次、工具重建和 worker 重试均不能绕过。
3. 首次搜索返回证据后，Agent 不再调用第二次搜索，也不调用与问题无关的 `list_files`。
4. 最终答案仍给出 `≤15 kg` 的治疗与预防剂量/疗程，并准确引用该指南第 8 页。
5. 通用测试覆盖体重边界、年龄范围、日期/版本、剂量范围和多个请求维度，不出现流感、奥司他韦或 15 kg 的生产代码特例。

### 3.2 可诊断性与性能

1. embedding trace 只记录安全类别，例如 `http_status`、`response_shape`、`dimension_mismatch`、`timeout`、`transport`、`provider_error`；不记录 API key、URL 查询参数、原始 provider body、用户查询或异常全文。
2. 仅 `timeout` 使用现有的一次有界重试；在根因未证实可重试前，其他错误不增加重试。
3. 本机冷/热两轮检索均证明 reranker 在请求前已 ready，完整混合检索未静默降级，`deadline_overrun_ms=0`。
4. 对 36、24、18 候选做同一真实问题的离线/直接工具对照。只有较小候选池仍保留正确第 8 页证据、答案字段和引用时才采用；否则保留 36，不以延迟指标牺牲召回。
5. 采用候选缩减时，热态 reranker 相比当前约 7.3 秒有明确下降；本轮只报告重复样本的工程分布，不把少量样本宣称为正式生产 P95。

## 4. Now：最小实现

### A. 查询约束保真

1. 在 Default Agent 知识库提示中明确：首个查询必须保留原始问题中的数值、单位、比较符号、日期/版本以及用户明确要求的并列维度；可以删语气词，但不能把约束改写成更宽泛的概念。
2. 新增一个纯函数，从原始用户问题提取通用“硬约束字面量”：
   - 数值与相邻单位；
   - `< > ≤ ≥` 等比较边界；
   - 年/月/日期和版本表达；
   - 明确并列的检索意图词使用现有 `QUERY_INTENT_TERMS`，不新建临床实体白名单。
3. 在 Host 侧把 `frozen_target.current_user_message` 作为只读权威输入传给 KB 工具。执行首搜前，对模型查询做确定性补全：仅追加缺失的原始硬约束和请求维度，不改写、不删除模型查询，不接受模型参数覆盖原始消息。补全后形成一个 canonical effective query，同时用于 BM25 与 embedding，避免两条召回通道针对不同问题；必须通过原查询/补全查询的召回与证据对照测试后才能交付。
   - 若冻结消息缺失或不是文本，不做补全，只记录安全的 `source_message_unavailable` trace 类别。
4. audit/trace 记录“补全了哪些类别及数量”，不重复持久化原始问题全文；最终实际查询仍按既有审计规则保存截断文本。

### B. 修复跨轮次搜索上限

1. 不新增 Host 字段或数据库表。复用 `domain_tool_invocations` 作为持久化、不可变的搜索事实源；它已经按 run/attempt/tool_name 记录每个模型工具调用。
2. `accept_async_tool()` 已在同一事务调用 `reserve_host_tool()`，而后者以 `SELECT ... FOR UPDATE` 锁住 Host run。对 Default Agent 的 `search_skill_kb`，在该锁内查询同一 run/attempt 是否已有更早的该工具 invocation，从而串行化并发接受，不依赖进程闭包。
   - 新 attempt 按既有 `(run_id, attempt_id)` 身份重新计算预算；旧 attempt 的 invocation 不占用新 attempt 预算。
3. 首个 invocation 正常接受和执行。后续 invocation 仍按协议接受，使 Node 能得到合法 tool acceptance/receipt；执行器根据“同一 run/attempt/tool 中早于当前 invocation 的持久化行数 + 1”推导当前行自身的稳定 ordinal，并直接返回 `search_limit_reached` 终态工具结果，不调用 embedding、词法、语义或 reranker。worker 对同一 invocation 的重试复用同一 ordinal，不重复消费，也不会误伤合法重放；禁止用执行时可漂移的进程计数器推导 ordinal。
4. `search_limit_reached` 必须作为该 tool call 的正常、持久化工具结果返回模型并进入消息/receipt 链，不能只在 HTTP 接受阶段抛 409，否则 Node 无法形成工具结果。
5. 双层 Default Agent 的唯一真源是持久化 invocation ordinal；局部闭包不再对该路径判定。非双层运行时继续保留现有闭包三次上限，行为不变。

### C. 安全 embedding 失败分类

1. 新增仅供 Default Agent 使用的结构化诊断入口；现有 `embed_texts_with_status()` 二元返回签名和所有既有调用方零改动。
2. 映射为有限安全枚举：HTTP 非 2xx、响应 JSON/shape、结果数量、维度、timeout、transport、provider/unknown。HTTP 类只记录状态码，不记录响应体。
3. `embed_default_agent_query()` 把安全类别写入每次 attempt trace；保留当前仅 timeout 重试一次的规则。
4. 用连续两次调用的单元/集成测试证明第二次失败能够区分类型，而不是仅看到 `error`。

### D. 有门槛的 reranker 候选缩减

1. 先写可重复基准，固定同一 query、scope、候选顺序和真实已加载 reranker，分别测 36/24/18。
2. 比较：目标页/目标行是否仍在最终证据、关键字段是否齐全、引用是否一致、reranker 耗时。
3. 只在 24 或 18 满足全部正确性门槛时，把 Default Agent 双层路径的候选预算收窄到最小通过值；不改变其他 RAG/审方路径的全局候选策略。
4. 若没有较小值通过，本轮不改候选预算，只交付 A/B/C 和性能证据。

## 5. 测试与本机验收

### 5.1 定向自动化测试

- 查询保真纯函数：中文/英文单位、比较符、空格变体、年龄、日期/版本、多维度；验证不注入问题中不存在的词。
- KB 工具：模型查询缺少硬约束时确定性补全；完整查询保持不变；审计不泄露新增敏感内容。
- Host 生命周期：同一 run 跨两个模型轮次只有 ordinal=1 执行双层 KB 搜索；并发接受时只有一个执行检索，后续调用获得持久化 `search_limit_reached` 工具结果；worker 重试复用 ordinal；其他工具和非双层三次上限不回归。
- embedding：remote_ok、timeout、HTTP、transport、shape、count、dimension 分类及重试次数。
- reranker：候选缩减门槛和原有优先词/证据顺序回归。
- 既有 Agent runtime、dual-layer RAG、citation/evidence policy 和 Node adapter 定向回归。

### 5.2 本机部署与真实测试

1. 使用 `scripts/dev/doctor-local-stack.sh` 诊断，随后用规范 stop/start/status 脚本重启，不重装依赖。
2. 确认前端 `http://127.0.0.1:3000`、backend、agent runtime、worker、PostgreSQL、Redis、Qdrant、OCR 均健康。
3. 用同一上传文档和原始儿童流感问题运行：
   - 服务刚重启后的第一次 Chat；
   - 模型已加载后的第二次 Chat。
4. 逐次检查持久化消息、工具调用、receipt、trace 和 UI：首搜查询保真、仅一次搜索、完整混合模式、embedding 分类、reranker ready/耗时、无 deadline overrun、答案字段、页码引用、右侧 Agent 状态实时出现且结束后不残留“正在思考”。
5. 若真实模型仍产生无关 `list_files`，先证明其触发路径；仅当它仍改变当前完成条件时再做最小策略修复，不顺带重构工具选择。

## 6. Later

- 用生产量级样本建立正式 P50/P95/P99，再据此调整 8/12/15 秒等工具预算。
- 只有安全诊断证明错误可重试时，才按错误类别增加退避/熔断。
- 只有热态 reranker 在经过候选收窄后仍持续超预算，才评估量化、批处理或独立推理服务。
- 扩展为更完整的查询规划器或多查询融合协议。

## 7. Not needed

- 不新增大型依赖、模型或服务。
- 不为流感、奥司他韦、15 kg 写特例。
- 不盲目增加 embedding 重试或整体工具超时。
- 不把词法成功伪装成完整混合成功；降级仍显式标记。
- 不在 trace 中保存异常全文、provider 响应体、密钥或额外用户原文。
- 不改全局模型策略、证据安全规则或其他运行时。

## 8. 停止规则

- 原始问题的冷/热两次真实 Chat 均满足完成条件，定向回归通过，Claude Opus 对当前范围给出 `APPROVE` 后停止。
- 若连续三次调整未改善正确性或目标延迟，停止调参并重新核对瓶颈，不继续扩大改动。
- 本轮不提交、不推送、不合并；这些是独立授权阶段。
