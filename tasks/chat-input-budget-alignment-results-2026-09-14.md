# Chat 输入预算对齐实施结果

代码修复、冻结回放和真实同题运行验收通过。本地服务已更新，页面显示已完成并展示经资料支持审核的发布结果。

## 根因与改动

旧预算器把当前已投影请求与新工具结果相加，未执行下一轮实际会发生的历史压缩和动态工具 schema 投影。因此旧证据被重复计入，且新引用对应的 schema 变化也无法准确预测。

- 实际发送与新计量接口共用 `projectControlledContinuation`。
- 模型回合持久化 v3 输入事实：保留原始上下文和工具 schema，并绑定当前模型请求哈希。旧 v1/v2 事实仍可读取；新回合使用 v3。
- 现有 Node 服务新增认证保护的只读 `measure-next-input` 接口。一次数据库快照核对 run、attempt、invocation、模型 payload、待执行工具批次及工具结果哈希；使用原始依据构造下一请求，不获取会话锁、不执行工具、不调用模型、不发布内容。
- Python 对普通生成器续行的动作候选逐次计量，并把绑定回执记入独立私有字段 `_host_next_input_measurement`。原预算状态字段契约保持不变。隔离审核和 completion preflight 继续使用原分支。计量请求设置 3 秒超时、不重试；计量失败走失败回执，不能伪装成预算耗尽或放行。
- 实测发现 psycopg 返回的 invocation UUID 需要在 HTTP 边界转成字符串，已修正，并加入经过 HTTP JSON 序列化的回归测试。
- 持久化消息的 ID 取自 `agent_entries.id`，正文取自 `payload`；集成测试使用相同的分列存储结构。新增预算结果还通过 `_prior_results` 回读，验证下一模型回合可接纳该结果。

没有提高 192,000 字节输入上限，没有删减最新证据、改变模型或检索策略、放松审核，也没有增加生产数据库表或服务。

## 冻结失败记录验收

原会话：`f1a62f43-20b0-411f-9255-504e7a6416af`。

原运行：`agent_run_9dcbc3b1dd2105056a3dabfb31a596c050932fc410a4a635`。

| 指标 | 结果 |
| --- | --- |
| 旧预算预测 | 226,715 字节，误拒绝 |
| 共享构造函数计量 | 145,653 字节 |
| 现有单次上限 | 192,000 字节 |
| 最新完整证据单元 | 10 个，全部保留 |
| 公开工具结果 | 与冻结的完整候选深度相等 |
| 后续允许动作 | explain、find、read、select、stop |
| 独立审核最大预留 | 66,603 字节，维持原独立检查 |
| 新计量调用数 | 1 |

冻结预算入口经真实 Python 预算器和 Node 计量函数执行。历史生命周期仅用于离线重建，不向历史运行接口假冒活跃状态，不重跑模型。原始请求重建的五份哈希与字节一致性证据位于 `/private/tmp/yxdp-budget-root-cause-f1a62/reconstruction-checks.json`。

精简回放结果：[frozen-replay.json](evidence/chat-input-budget-alignment-20260914/frozen-replay.json)。回放脚本及原始捕获位于 `/private/tmp/yxdp-budget-root-cause-f1a62/`。

## 测试与实际服务检查

- Node 定向测试：49 个不同用例通过，含压缩/新引用/动作候选、真正超限、错身份/陈旧输入/已结束调用、审核返回与 completion preflight，以及隔离 PostgreSQL 计量集成测试。
- Python 定向测试：62 项通过，含恰好 192,000 放行、192,001 拒绝、响应身份与哈希、网络/协议失败不回退、真实 UUID 的 HTTP 序列化、预算结果回读、旧预算与隔离审核及 completion loop 兼容。
- TypeScript 编译与 `git diff --check` 通过。最初四个旧 Node 用例因运行目录不正确而找不到 fixture；改在 `agent-runtime` 目录运行后全部通过。
- 实际接口未认证返回 401，已结束历史运行返回 409 `agent_runtime_input_measurement_identity_mismatch`。这两项均为只读请求，不调用模型。
- 本地模型路由读取结果仍为已资格认定的 `deepseek-v4-flash`，未修改路由。

## 同题实测及接线问题闭环

问题：`哪些质子泵抑制剂口服剂可用于GERD`。

会话：[e772d810-29d5-41ff-ae29-c06ae5804e09](http://127.0.0.1:3000/chat/e772d810-29d5-41ff-ae29-c06ae5804e09)。运行：`agent_run_e6246c8264ba33224048664609feb958ad42801a590c1045`。

此运行在 Query 形成结果后因 UUID 序列化 TypeError 结束，尚未发出计量请求，页面显示“资料身份或原文校验失败”。该类型转换遗漏已修正并由真实 HTTP 序列化测试覆盖，但不能把这个失败运行计作修正后端到端通过。

[live-result.json](evidence/chat-input-budget-alignment-20260914/live-result.json) 保留初次结果。用户随后明确要求“继续把实测做完”，已继续修正实际运行暴露的接线问题并验证。

| 会话 | 结果 | 已定位的原因 |
| --- | --- | --- |
| `e772d810-29d5-41ff-ae29-c06ae5804e09` | 计量请求发出前失败 | invocation UUID 未在 HTTP 边界转换为字符串，已修正 |
| `04c86f2d-d5b5-47eb-8cc4-d42ccf1923f1` | 计量接口 409 | 从 payload 而非数据库独立列读取消息 ID，已修正 |
| `94ded689-a5c2-4d30-9ac4-ff38b1da0b54` | 计量接口 200；下一回合被历史校验拒绝 | 审计字段进入旧预算状态的严格字段集合，已移到独立私有字段并补回读测试 |
| `89087f52-97be-45f2-94a8-d7b5ea209110` | 正常完成，审核后发布资料解释 | 六次普通续行计量与实际发送值全部一致，公开结果哈希全部一致 |

## 最终运行验收

[查看验收会话](http://127.0.0.1:3000/chat/89087f52-97be-45f2-94a8-d7b5ea209110)。运行 ID：`agent_run_3e61f85f156cb2b1767d3f37c80eb060a2f496f373b4655e`。

- 原问题原样提交，模型仍为 `deepseek-v4-flash`。总耗时 201.29 秒，页面显示 3 分 20 秒；本项修复不以提速为验收目标。
- 11 个模型回合、9 个工具动作全部成功。Query → Find → Read → Explain → Review → completion preflight → 发布链路完成。
- 最新完整证据工作集达到 17 个单元。资料审核后的 publication 状态为 `published`；完成检查保留已审核发布内容，未把普通生成器的额外候选文本直接发布。
- 六次新计量回执的公开结果哈希全部与实际持久化工具结果一致；逐轮字节如下。

| 动作对应下一回合 | 计量字节 | 实际发送字节 |
| --- | ---: | ---: |
| Query → 2 | 63,506 | 63,506 |
| Find → 4 | 80,542 | 80,542 |
| Find → 5 | 114,947 | 114,947 |
| Read → 6 | 145,883 | 145,883 |
| Find → 7 | 164,729 | 164,729 |
| Read → 8 | 184,047 | 184,047 |

隔离审核分支另行核对：计量和真实发送均为 63,523 字节。整个运行的最大实际输入为 184,047，低于原上限 192,000，没有输入预算误拦截。

浏览器最终状态已确认：已完成、9 个实际动作、资料解释及来源引用可见。结果保留了来源表格的结构不确定性与原文矛盾；本次验收证明运行与预算链路，不是独立的医学内容正确性认证。

证据：[最终运行结果](evidence/chat-input-budget-alignment-20260914/completed-live-result.json)、[实际回合字节与哈希](evidence/chat-input-budget-alignment-20260914/completed-live-rounds.json)、[模型审计](evidence/chat-input-budget-alignment-20260914/completed-live-model-audits.json)、[代码与运行文件哈希](evidence/chat-input-budget-alignment-20260914/code-snapshot.json)。原始 SSE 和完整回执保存在 `/private/tmp/yxdp-budget-root-cause-f1a62/`，中间失败记录亦保留。

## 边界

Now：代码修复、冻结失败复现、预算结果回读和真实完整链路均已通过。

Later：非法 read_kind 参数或后续出现的真实容量问题独立处理。

Not needed：提高上限、修改模型策略、修改检索/证据策略、大规模评测。

以上为发布前验收记录。用户随后已授权 commit、push、merge、跳过 CI 及更新中间机；发布结果另行记录。原有无关修改保持原样。

结论：本次预算误计量修复及端到端验收 READY。
