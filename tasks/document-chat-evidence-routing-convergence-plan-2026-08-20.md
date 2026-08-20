# 固定文档 Chat 证据判定与路由收敛开发计划

日期：2026-08-20
状态：COMPLETED（开发完成，Claude Opus closure-only 评审 APPROVE）
实施授权：本文件只定义计划，不授权修改生产代码、提交、发布或部署

## 1. 唯一目标与价值

在保留文档版本、来源身份、逐字证据、结构槽位、哈希和 fail-closed 的前提下，修复固定单文档 Chat 的两条已复现错误控制流，并把 retrieval、support decision、recovery 三种职责从 `answerability` 一个状态中拆开。

1. `流感的并发症有哪些？` 被隐式表格单槽答案提前终止；
2. `能否联合使用抗IFV药物治疗儿童流感？` 的正确文本证据已进入 answerability 可见窗口，却被 `none → 第 6 页 table visual` 覆盖。

实际价值只以两点衡量：

- 已找到的强文本证据不再被较弱路线静默丢弃或覆盖；
- 开放式问题不再被不足以覆盖问题范围的单个结构槽位冒充完整答案。

本计划不追求统一 RAG 平台，也不借此扩建通用医学语义系统。

## 2. 完成条件

### 2.1 真实问题 1：并发症

`流感的并发症有哪些？` 必须：

- 不再由表 5 单元格提前结束；
- 以正文 3.3 总述为完整类别依据，回答六类：呼吸系统、中枢神经系统、肌肉骨骼、心血管系统、耳鼻喉和其他系统；
- 引用正文 3.3 总述；已进入候选且通过校验的 3.3.1～3.3.6 子节只能补充例子，不能作为“完整遍历所有子节”的虚假承诺；
- 表 5 可作为已验证的补充摘要，但不是完整性依据。

范围澄清：本次完成条件是完整回答用户所问的“并发症类别”，不是逐字展开 3.3.1～3.3.6 的所有临床细节。当前活动结构 annotation 只把“3 临床表现”标为 `parent_expandable`，没有可直接复用的 3.3 exhaustive receipt；为输出整节全文而改造 annotation/ingest 会扩大范围，也不是回答该问题所必需。正文 3.3 总述本身明确声明了六类，因此可作为类别完整性的直接证据。

若正文 3.3 总述没有进入实际可见窗口或未通过证据绑定，本轮不得声称“六类已完整回答”，也不得临时扩大 Top-K、改 ingest 或伪造 completeness receipt；该真实验收判失败并停止。

### 2.2 真实问题 2：联合用药

`能否联合使用抗IFV药物治疗儿童流感？` 必须：

- 直接回答“不推荐”，并绑定第 7 页推荐意见 8 的逐字证据；
- `抗IFV药物` 与 `抗 IFV 药物` 仅按排版等价处理；原始 quote、来源页和哈希保持不变；
- 初始正确候选不得被 target rescue 或 visual 静默替换；
- 不调用或不采用第 6 页 table visual。

### 2.3 安全与兼容回归

- 明确表格槽位问题继续直接返回槽位；
- 隐式标量问题（如“奥美拉唑用于 GERD 吗？”）继续直接回答；
- 明确流程图问题和已有数字强锚点恢复不退化；
- contract/model failure、冲突和真正无答案不被强答，也不进入无关 visual；
- 文档版本、页码、槽位、哈希和 fail-closed 校验没有被绕过；
- 持久化后的 artifact 与 SSE/session API 重载结果一致。

## 3. 已确认事实、未知项与证据门

### 3.1 已确认

- legacy structural resolver 对问题行列双命中会给出隐式单槽 `direct`；单文档 orchestrator 当前立即返回。
- 联合用药问题当前 lexical Top 1 含直接论证，Top 5 是推荐意见 8，均在 answerability 前 8 个可见候选中。
- 历史链路随后为 `answerability=none → table visual → page 6`，最终视觉不足结果覆盖文本路线。
- 固定文档 source QA 当前保持 retrieval gateway 顺序，本问题不是 cross-encoder reranker 导致。
- 当前 target rescue 仍由 `answerability=none` 触发，并可能整体替换初始 candidates。
- 当前 answerability 两次生成/结构化失败后抛出 `DocumentRagGenerationError`，不是 `none`。
- 当前 artifact 中没有足够 reason code 区分“模型没选”与“host 拒绝”。

### 3.2 尚未确认

- 历史 answerability 原始输出未保存，不能确认模型漏选还是 host 拒绝。
- 内部空格是高概率缺口，但只有固定重放能确定实际失败位置。

### 3.3 Phase 0：开发前固定证据门

Phase 0 先执行只读 preflight：

1. 记录 `git status --short --branch`、`HEAD`；
2. 记录所有允许改动文件的 diff hash、mtime 和与计划预期修改行的重叠；
3. 记录本地 backend 启动时间，确认运行进程是否加载当前文件；
4. 在未修改代码前运行相关基线测试并记录已有失败；
5. 实施期间若重叠文件再次变化，立即停止、重新读取和判断，不覆盖用户修改。

随后固定同一问题和同一候选窗口进行两类重放：

- 真实模型固定输入重放最多 3 次，用于观察当前失败分布，不把单次成功当稳定结论；
- 将每种观察到的 raw structured output 冻结为非 PHI fixture，直接调用 host validator，形成确定性失败测试。

记录字段：实际可见候选 ID/排名/页码、可见文本哈希、模型结构化字段、schema 校验结果、每项 support 的 host reason code、最终 support decision。

分支规则：

- 模型给出正确 support，但 host 只因排版空格拒绝：实施 5.2 的保守等价；
- 模型因现有“逐字完全相同”提示而主动标成 uncertain/不选择：修改现有字段描述和 prompt，使其允许同一对象的保守排版等价，然后用相同 host 规则复核；
- 候选文本被截断而未包含推荐意见：只允许调整 answerability 单候选文本边界，并明确字节和延迟影响；不扩大整个 Chat 上下文；
- 出现其他原因：停止对象校验分支，向用户报告；不得借机更换模型、改检索或放松所有对象规则。

Phase 0 不阻塞已经证实的 structural/visual 编排修复，但第二个真实问题未通过前不得宣布整体完成。

## 4. 范围

### Now

1. 结构结果的终止资格与组合结果。
2. retrieval/support/recovery 状态解耦。
3. target rescue 的补充而非替换语义。
4. visual 恢复资格及覆盖禁令。
5. 经 Phase 0 证明的保守排版等价；不新增通用关系或同义词能力。
6. 公共安全、有界的 routing trace。
7. 单元、服务、artifact/API round-trip 和两个真实问题验证。

### Later

- 通用关系/否定极性抽取与冲突双方证据投影；
- 3.3 等嵌套章节的可验证 exhaustive annotation/receipt；
- 多文档 Chat、Default Agent 采用相同状态机；
- 前端新增细分状态 UI；
- 大型离线评测集和线上看板。

### Not needed

- Dify 迁移或统一 RAG 重写；
- 新模型、向量库、reranker、embedding、索引重建或全局检索权重修改；
- 删除 answerability 或放松 source/hash/fail-closed；
- 医学本体、知识图谱、全局同义词库；
- 新服务、新数据库表、数据库迁移、前端改版；
- 合并 Default Agent 多文档检索性能计划。

## 5. 冻结设计

### 5.1 结构结果终止资格

保留 `resolve_structural_question()` 的槽位解析和来源验证。新增纯 host 判定：

```text
assess_structural_terminal_eligibility(question, structural_answer)
→ terminal | candidate_only
→ reason_code
```

只使用：显式问句操作符、结构执行 shape、receipt completeness、retrieval path；不调用模型。

- 明确表/图/行/列/单元格问题：`terminal`；
- 隐式 single-slot 标量/是非查询：`terminal`；
- 已有且验证通过的 exhaustive receipt：`terminal`；
- 隐式 single-slot 且含“哪些、有哪些、全部、所有、分别、列出、包括什么”等显式枚举操作符：`candidate_only`；
- “并发症、临床表现”等主题词本身不作为枚举信号；
- 无法证明覆盖问题范围：`candidate_only`。

`candidate_only` 的结构证据不进入 prose 模型，继续遵守 `exclude_raw_structural_candidates=True`。最终组合规则冻结为：

| 结构 candidate | prose 结果 | 最终结果 |
|---|---|---|
| 有 | direct | prose direct；结构只记 route，不伪装成正文引用 |
| 有 | partial | prose partial；只有显式标注为补充且重新通过结构 source validation 时才展示结构摘要，否则只记 route |
| 有 | none | 返回结构证据的 `partial` 安全投影，并明确“表格仅提供摘要，正文证据绑定未完成”；不声称完整、不进 visual |
| 有 | conflict | 返回 conflict；不以结构摘要压过冲突、不进 visual |
| 有 | 生成/合同失败 | 保持现有回答生成错误语义；不得用结构结果掩盖系统故障，不进 visual |

本轮不实现跨类型自动摘要合并器。

### 5.2 answerability 的职责与排版等价

answerability 继续负责事实、候选 ID、逐字 quote、同对象、partial/clarification/conflict，不再拥有检索存在性和 visual 路由权。

保守 identity normalization 仅允许：

- NFKC；
- 大小写；
- 连续空白；
- 中文、英文、数字边界上的排版空格消除。

它必须满足：

```text
抗IFV药物 == 抗 IFV 药物
儿童流感 != 成人流感
单独使用 != 联合使用
抗IFV药物 != 抗IFV联合制剂
奥司他韦 != 抗IFV药物
```

原始 `exact_quote` 仍必须逐字存在于候选，quote/hash 不做归一化替换；compound connector 防护继续生效。

本轮不声称新增了完整关系/否定极性验证。推荐意见 8 的通过依据是：模型提出“不推荐联合使用抗 IFV 药物治疗儿童流感”这一事实，并绑定包含完整关系及极性的逐字 quote，host 只修复同一对象的排版身份误判。若 Phase 0 证明还需要新的关系合同，本计划停止并另行评估，不把通用关系 schema 偷渡进当前实现。

### 5.3 retrieval 状态口径

不新增更多公共 answerability 枚举。内部冻结以下计数/状态：

```text
retrieved_candidate_count
  = 通过文档 scope/lifecycle 校验、结构排除、过滤和去重后的候选数

visible_candidate_count
  = 实际送入最终一次 answerability 的候选数

retrieval_state
  = no_candidates | candidates_present
  由 retrieved_candidate_count 是否为 0 决定

support_outcome
  = direct | partial | none | needs_clarification | conflict | unavailable
```

`unavailable` 只用于内部 route/audit，覆盖两次模型失败、schema invalid、host contract projection failure；不得被转换为 `none`。ForbiddenModelError 继续沿现有禁止模型错误路径传播，不能吞并。

内部 reason code 至少冻结：

- `model_returned_no_support`；
- `candidate_unknown_or_not_visible`；
- `quote_not_found`；
- `subject_not_in_quote`；
- `subject_identity_mismatch`；
- `compound_subject_mismatch`；
- `generation_failed`；
- `schema_invalid`；
- `projection_contract_invalid`。

这些 reason code 不改变公开医学结论，只用于可解释路由和回归。

### 5.4 target rescue 归属与胜出规则

target rescue 属于 **retrieval supplementation**，不是 visual recovery。它可以使用第一次 support `none` 提供的、仍受问题原文约束的 focus terms 作为补充查询，但不能删除或替换初始候选。

冻结流程：

1. 保留现有 eligibility、1.2 秒 deadline、lexical-only 和一次上限；
2. 初始候选始终保留；
3. 若初始 `visible_candidate_count` 已达到 answerability 窗口上限 8，直接跳过 rescue 检索和第二次 support 调用，记录 `target_rescue_skip_reason=window_full`；不得扩大窗口或挤出任一初始可见候选；
4. 只有初始可见候选少于 8 时才允许 rescue；rescue 候选按 canonical candidate ID 去重，并只填充剩余可见槽位；
5. 合并窗口保持全部初始可见候选的原顺序，rescue 新候选在其后；超出剩余槽位的 rescue 候选只计入检索 trace，不进入 support 窗口；
6. 对实际合并窗口只做一次最终 support 复核；
7. 只有最终 support 得分更高时采用新的 support decision，但 `candidate_records` 和 trace 保留两轮来源；
8. rescue `none`、异常或超时均回到初始 decision，不触发 visual，不覆盖初始候选。

这样 support 可以请求一次有界检索补充，但无权让已检索证据消失。

### 5.5 visual recovery 资格

visual eligibility 独立于 `support_outcome=none`：

- 明确 flow/table intent 保留现有直接视觉路径；
- 结构解析返回 untrusted/unknown 且携带唯一表/图/页锚点时，保留原页 visual；
- flow 的已有明确数字/节点强锚点恢复继续有效；
- 普通 prose 的 `candidates_present + none` 不进入 table visual；
- 仅“流感”这种宽泛列名不构成 table visual 强锚点；
- `support_outcome=unavailable/conflict` 不进 visual；
- visual insufficient、超时或异常不覆盖进入 visual 前的更强结果。

资格不以“存在任意文本候选”作为唯一条件；显式视觉意图和独立强结构锚点可以合法触发。最终采用 visual 必须记录 `attempted/adopted/reason`。

### 5.6 routing trace 的公开与持久化边界

新增的是 **公共安全的 `routing_trace`**，不是内部原始模型 trace。因为同一个 grounded result 会写入 `artifact_json` 并通过 SSE 返回，所以该字段明确允许客户端看到。

字段只包含：

```json
{
  "retrieved_candidate_count": 8,
  "visible_candidate_count": 8,
  "support_outcome": "direct",
  "support_reason_codes": [],
  "structural_disposition": "candidate_only",
  "structural_reason": "implicit_lookup_not_exhaustive",
  "target_rescue_attempted": false,
  "target_rescue_added_count": 0,
  "visual_attempted": false,
  "visual_adopted": false,
  "visual_reason": "text_support_direct",
  "final_route": "prose_rag"
}
```

不得包含候选全文、模型 raw output、思维链、文件绝对路径、用户问题全文、API 信息或新增敏感标识。候选 ID/文本哈希继续留在既有受控来源/audit，不复制到该公共字段。

实现要求：

- 将 `routing_trace` 加入 V2 public allowlist，legacy 和 V2 均使用同一安全 shape；
- 单独上限 4 KiB，固定字段、reason code 去重并最多 8 项；
- 超限时先截 reason codes，再保留核心状态；不得因 trace 超限改变答案；
- 增加 service result → `artifact_json` → session API reload → SSE/data-part shape round-trip 测试。

真实模型 raw output 只在 Phase 0 测试采集中短期使用，不写入公共 artifact；生产持久化不在本次新增范围。

## 6. 允许改动边界

确定允许：

- `backend/app/services/document_grounded_chat_service.py`
  - 结构终止与组合、visual eligibility、V2 allowlist、routing trace。
- `backend/app/services/document_dual_layer_rag_service.py`
  - 状态计数、target rescue 合并、host reason code、经 Phase 0 证明的 identity normalization。
- `backend/app/llm/prompts/tasks/document_rag_answerability.md`
  - 仅当 Phase 0 证明现有“逐字相同”提示阻止排版等价时修改现有字段说明；不加新 schema 字段。
- `backend/app/api/v1/chat.py`
  - 原则上不改生产行为；只有 round-trip 证明现有投影丢失 `routing_trace` 时才允许最小兼容投影，修改前重新评审必要性。
- 现有对应测试：
  - `backend/tests/unit/test_document_grounded_dual_layer_rag.py`
  - `backend/tests/unit/test_document_grounded_chat_service.py`
  - `backend/tests/unit/test_document_structural_qa_adapter.py`
  - `backend/tests/unit/test_unified_chat_artifacts.py`
  - 已有 chat API 测试文件中与 grounded artifact round-trip 直接相关的最小用例。

条件禁止：

- 不新增 answerability schema 字段，因此不触及 `backend/app/llm/client.py` mock 合同；若开发发现必须新增字段，停止并回到计划评审。
- 原则上不改 `document_structural_qa_adapter.py` 生产逻辑；现有结果字段不足时先证明必要性，再回到用户确认，不在实现中临时扩边界。
- 不改 annotation、Document IR、retrieval projection 构建和数据库 schema。

`document_dual_layer_rag_service.py` 及相关测试当前有用户未提交改动。Phase 0 preflight 必须先证明可安全叠加；无法分离时停止请求用户处理。

## 7. 实施顺序

### Phase 0：证据与基线冻结

完成 3.3 的 dirty-worktree preflight、基线测试、三次真实模型观察和 raw-output host fixture。输出一个不含 PHI 的临时验证记录，不提交用户问题以外的数据。

停止点：无法分类 IFV 失败时，只允许继续结构/visual 确定性修复，整体不宣告完成。

### Phase 1：先写失败测试

1. 隐式 single-slot 不得终止显式枚举问题；
2. 明确表格和隐式标量仍终止；
3. candidate-only 的五种组合结果符合 5.1；
4. retrieved/visible 计数口径正确；
5. 初始强候选在 target rescue 后仍存在、顺序不被替换；初始窗口满 8 项时跳过 rescue 和第二次 support，并记录 `window_full`；初始窗口不足时 rescue 只填剩余槽位；
6. candidates-present/support-none 不触发弱 table visual；
7. flow 数字强锚点和明确视觉意图仍可恢复；
8. 两次模型失败、schema invalid、ForbiddenModelError、projection invalid 均不变成 none/visual；
9. Phase 0 选中的 IFV 排版等价 fixture；
10. routing trace 4 KiB、allowlist、持久化和重载 round-trip。

测试必须先在当前行为下对应因果链失败；一个测试不得同时依赖多个未知假设。

### Phase 2：最小实现

1. 实现结构终止资格与组合投影；
2. 输出冻结的 retrieval/support 状态和 reason codes；
3. 将 target rescue 改为去重追加与保留初始候选；
4. 实现独立 visual eligibility 和覆盖禁令；
5. 只实施 Phase 0 证明需要的排版等价；
6. 加入公共安全 routing trace。

每一步只运行对应测试。连续三次调整没有改善目标用例时停止、重新核因。

### Phase 3：比例化验证

运行核心模块：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_grounded_dual_layer_rag \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_document_structural_qa_adapter \
  backend.tests.unit.test_unified_chat_artifacts -v
```

再运行实际触及的 chat API 测试模块。在健康本地栈创建隔离测试会话，使用同一固定文档执行两个真实问题与负向矩阵；核对消息、artifact、LLM audit 和 SSE，不以答案文字看似正确作为唯一证据。不修改原用户会话，不执行清库、重建或破坏性命令。

### Phase 4：完成判定

只有以下全部满足才完成：

- 两个真实问题达到第 2 节；
- 正向、负向和异常矩阵通过；
- 错误 table visual adopted = 0；contract/model failure 触发 visual = 0；
- IFV 正常路径最多一次初始 answerability；只有符合 eligibility 时允许一次 target rescue，不新增 visual 调用；
- 并发症最终主要来源包含正文 3.3 总述；IFV 最终来源为第 7 页推荐意见 8；
- routing trace 经 artifact/session API/SSE round-trip 不丢失、不超 4 KiB；
- 相关测试无新增失败，基线失败单独记录；
- 报告两个真实问题的调用次数、总延迟和相对基线增量；不设与本目标无关的通用 SLA；
- 最终 diff 只含授权文件且未覆盖用户修改。

## 8. 测试矩阵

| 场景 | 预期 |
|---|---|
| 流感的并发症有哪些 | 表格不早停；正文 3.3 总述支持六类完整类别答案 |
| 表 5 中并发症与流感交叉单元格是什么 | 结构槽位 direct |
| 奥美拉唑用于 GERD 吗 | 隐式标量 direct |
| candidate-only + prose none | 结构 partial，明确不完整，不进 visual |
| candidate-only + prose conflict | conflict，不被结构摘要覆盖 |
| candidate-only + generation failed | 保持系统错误，不以结构摘要掩盖 |
| 能否联合使用抗IFV药物治疗儿童流感 | 推荐意见 8 direct，第 7 页，不进第 6 页 visual |
| 能否联合使用抗 IFV 药物治疗儿童流感 | 与无排版空格版本一致 |
| 抗IFV药物 / 抗IFV联合制剂 | normalization 不得合并 |
| 儿童流感 / 成人流感 | normalization 不得合并 |
| 奥司他韦 / 抗IFV药物 | 不做医学同义词推断 |
| 初始强候选 + rescue 弱候选 | 初始候选保留，rescue 只能追加 |
| 初始可见窗口已满 8 项 + rescue eligible | 跳过 rescue 检索和第二次 support，记录 `window_full` |
| 初始可见窗口不足 8 项 + rescue 新候选 | 只填剩余槽位，初始候选顺序不变 |
| rescue 超时/异常 | 回到初始 decision，不进 visual |
| 同对象冲突证据 | 保持 conflict、不强答、不进 visual；本轮不新增双方证据投影 |
| no candidates + 明确 flow 数字锚点 | 保留 flow visual |
| none + 仅“流感”宽泛表格列名 | 不启动 table visual |
| schema/模型/contract failure | unavailable/现有系统错误，不转 none，不进 visual |
| source version/hash mismatch | fail-closed，不发布结论 |
| routing trace round-trip | artifact、session API、SSE shape 一致，≤4 KiB |

## 9. 风险、真实回滚与观测

### 风险控制

- 枚举词规则过宽：只看显式操作符与结构 shape，不看主题词；用标量回归约束。
- identity normalization 过宽：只消除排版差异；中文词、关系词、连接符不删除。
- target rescue 追加挤掉初始窗口：初始可见候选优先占位。
- visual 门槛伤害流程图：明确 intent 和数字强锚点独立保留。
- trace 暴露或过大：公共安全白名单、4 KiB、无全文/路径/raw output。
- 当前活动文档 3.3.6 片段并非完整结构回执：只以 3.3 总述证明六类类别完整，不声称整节全文完整。

### 回滚

本次不新增行为开关，避免为小范围修复增加长期配置面。真实回滚路径是：

1. 发布前保留上一可运行版本/镜像；
2. 若验证发现证据安全或核心回归，停止发布或经单独授权部署上一版本；
3. 若已合并，需要用户另行授权 revert 对应提交并重新运行第 7～8 节验证；
4. 不通过关闭 fail-closed、清库、重建索引或覆盖用户工作树救火。

计划评审、开发、commit、发布分别授权；当前不执行任何回滚动作。

### 最小观测

只使用现有 artifact/audit 和新增公共 routing trace，不建设看板：

- retrieved/visible candidate count；
- support outcome/reason；
- structural terminal/candidate-only reason；
- target rescue attempted/added count；
- visual attempted/adopted/reason；
- final route、最终来源页、answerability 调用次数和总耗时。

固定矩阵阈值：错误 table visual adopted = 0；contract/model failure visual attempted = 0；routing trace >4 KiB = 0；两个真实问题来源页符合第 2 节。

## 10. 开发就绪门

进入生产代码开发前必须同时满足：

1. Fable 对首轮 P0/P1 做 closure-only 复核；
2. P0/P1 全部关闭，结论为 `READY`；
3. Phase 0 方法、fixture 字段、分支和停止条件可执行；
4. dirty worktree preflight 可安全保留用户修改；
5. 用户另行明确授权开始开发。

评审通过不等于授权修改代码、commit、push、发布或部署。

## 11. 首轮评审修订记录

- 关闭“取消表格早停却声称完整遍历 3.3.1～3.3.6”的 P0：完成条件收敛为由正文 3.3 总述证明六类类别完整，不改 annotation/ingest，不宣称整节细节完整。
- target rescue 明确为有界 retrieval supplementation，初始候选保留、rescue 去重追加。
- 满 8 项窗口不为 rescue 挤出初始证据：直接跳过并记录 `window_full`；不足 8 项时只补剩余槽位。
- 冻结 retrieved/visible 两种计数及 unavailable 异常语义。
- 删除本轮通用 required qualifiers/schema 扩展；只修 Phase 0 证明的排版等价，不冒充关系/极性能力。
- conflict 收敛为“不强答、不进 visual”，双方证据投影移至 Later。
- 补全 candidate-only 组合结果。
- routing trace 明确为公共安全字段，补 V2 allowlist、4 KiB 和 API/SSE round-trip。
- 补齐条件文件边界、dirty-worktree preflight 和可执行的旧版本/revert 回滚路径。
