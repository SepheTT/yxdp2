# 资料问答补查后输入容量修复

**结论：**已在当前分支修复新冻结请求的补查准入。三条失败 turn 的持久化数据离线重放后，分别只交付排序最前的 5、3、2 条新来源，下一轮输入均不超过 96,000 字节；原有 16 条来源及 S 编号逐项不变。零条放得下时，离线 worker 测试确认继续用已有来源完成回答。未调用真实问答、生成模型、embedding 或重排模型。

## 问题点、触发条件与根因

- 容量上限在 `backend/app/services/source_qa_contract.py:79` 冻结为 96,000 字节；`backend/app/services/source_qa_service.py:739-741` 对完整 `messages` 序列化后检查，超过便抛 `source_qa_input_capacity_exceeded`。异常由 `:822-829` 结束整个请求。
- 原补查路径在 `source_qa_service.py:805-814` 先读取并签发全部新单元，下一次循环才做上述检查。读取器只受 `:217-239` 的读取阶段预算及 `:698` 的 24,000 原文字节、3 次动作约束；它不计算来源投影、历史、阅读范围和反馈组成的下一轮模型输入。一个原文单元还会展开成带身份、位置、结构和阅读关系的模型可见对象，因此 24,000 原文字节不能推出 96,000 输入字节内必然容纳。
- 触发条件是首轮输入尚未超限，补查后又签发 8 条新来源。基于既有只读导出逐项重建下一轮消息，三次全量准入分别超出 2,145、29,924、20,974 字节。`sources` 字段及 `reading_scope` 字段的序列化大小如下；这两个字段大小是各字段单独计数，不能与完整消息字节直接相加。

| turn 尾号 | 首轮输入 | 全部新来源后的输入 | 超出上限 | 全量 `sources` 字段 | `reading_scope` 字段 |
|---|---:|---:|---:|---:|---:|
| `5bec…494f` | 88,303 | 98,145 | 2,145 | 82,592 | 4,416 |
| `1b15…418dfc` | 81,630 | 125,924 | 29,924 | 108,180 | 5,146 |
| `a05f…60451` | 88,918 | 116,974 | 20,974 | 99,352 | 5,149 |

## 改动与理由

- `source_qa_contract.py:27,84-99` 给新请求冻结 `source-qa-supplement-input-capacity/v1`。没有该字段的旧冻结请求沿用旧准入；其原有内容及 hash 不重写。
- `source_qa_service.py:502-529` 用同一个 `generation_messages` 构造和计量实际下一轮输入。补查先在临时来源映射中按既有排序签发，再从末尾整条删除，直至输入适配上限；只将保留的最长前缀写入来源映射。旧来源、S 编号及单条原文不截断。`source_qa_service.py:805-814` 复用已有补查结束反馈；零新来源时记录未交付原因，并进入既有下一轮生成路径。
- 首轮读取和首轮准入未改；原有 12/36/180 候选名额、8 秒检索预算、24,000/96,000 字节上限、调用次数及生成提示词语义未改。模型路由及思考模式控制未改。

## 三条持久化 turn 的只读重放

输入是主仓库 `tasks/source-qa-lookup-diagnosis-20260929/live-history.json` 的原始持久化导出，SHA-256 为 `99dc07e7163281e57f816a1f791fa5c661e9e107cbd2f3991883b6b24f0ee2d2`。本轮没有连接线上数据库；`replay.py` 只读该文件，仅对临时内存副本启用新策略，校对首轮持久化消息的内容与字节数，重建全量补查及截尾后的真实模型输入。不保存来源原文到本报告。

| turn_id | 原有来源 | 原补查签发 | 修复后新交付 | 下一轮输入/上限 | 容量检查 |
|---|---:|---:|---:|---:|---|
| `chat_turn_5becdb86feaccfe5e5f1a7479751317b88590e01cd9a494f` | 16 | 8 | 5 | 95,356/96,000 | 通过 |
| `chat_turn_1b15eb4a5e15a5b9623b6bf17bf28fee962827c367418dfc` | 16 | 8 | 3 | 92,369/96,000 | 通过 |
| `chat_turn_a05f85acced8133f6a258ebf80feeba2f7523c153f960451` | 16 | 8 | 2 | 93,258/96,000 | 通过 |

这证明三条请求按新策略不会再因**下一轮输入容量**失败；不声称模型已经生成答案或答案正确。重放命令：用指定主仓库 venv，设置 `PYTHONPATH=<本工作目录>/backend:<本工作目录>`，执行 `replay.py <上述 live-history.json 路径>`；脚本先导入 `backend.tests` 启用测试隔离，不读取 `.env`。

## 离线测试与基线逐名比较

使用 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`，每个测试进程先导入 `backend.tests`，`PYTHONPATH` 分别指向 f84a3a07 独立检出或当前工作目录。执行全部 `test_source_qa*.py` 单元与集成测试，以及五个相关文档检索回归模块；未执行线上问答。测试结果按完整测试名逐一比较：共同 339 项状态完全相同，无缺失、无新增失败；当前多出的 4 项均通过。

| 范围 | f84a3a07 基线 | 当前分支 |
|---|---|---|
| Source QA 单元 | 168：167 通过、0 失败、1 跳过 | 172：171 通过、0 失败、1 跳过 |
| Source QA 集成 | 11：11 通过 | 11：11 通过 |
| 相关文档检索回归 | 160：159 通过、1 失败 | 160：159 通过、1 失败 |
| 合计 | 339：337 通过、1 失败、1 跳过 | 343：341 通过、1 失败、1 跳过 |

新增四项覆盖部分放得下、全部放得下、零条放得下且 worker 继续完成、旧冻结请求准入及 hash 不变。共同的失败为 `backend.tests.unit.test_document_retrieval_boundary.DocumentRetrievalBoundaryTests.test_direct_retrieval_tables_have_only_exact_nonquery_owners`：静态 SQL owner 白名单缺少 `discover_canonical_documents_literal` 与 `read_bound_parent_siblings` 两项，在基线和当前分支都相同；未纳入本次容量修复。共同的跳过项为 `EvidenceBoundaryTests.test_historical_real_frozen_prompt_is_byte_identical`，原因是私有历史 fixture 不在仓库中。`git diff --check` 通过。

## 实际调用与剩余边界

| 操作 | 实际次数 |
|---|---:|
| 生成模型、embedding、重排模型 | 0 |
| 真实问答/线上写入 | 0 |
| 持久化 turn 离线重放 | 3 |

**Now：**提交本次最小修复供审查。**Later：**如需确认实际答案质量，须另行授权真实问答验证。**Not needed：**本次无需更换模型、调整全局配置、扩容、加服务、部署或改变检索名额。

READY FOR REVIEW
