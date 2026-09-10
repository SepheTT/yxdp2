# 普通 Chat 的 QFO、解释与 Skill 组合完成记录

日期：2026-09-09  
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`  
接续基线：`259fe9646ea76ba30dd51698a0be0a88fdde87e4`  
分支：`codex/medical-kb-main-integration-20260909`

## 1. 结论

普通 `pi_v1/default_agent_v1` Chat 已具备以下可组合能力：

- QFO 是父 Agent 的局部阅读任务，不再独占或永久改变普通 Chat。
- 一个最终消息可以同时保留普通文本和一个或多个 Host 冻结的资料结果。
- 父 Agent 可以用 Host 生成的短句柄选择一个或多个已核验资料结果，并交给现有 Skill；模型不能复制正文或哈希来制造来源。
- 跨 turn 的确认从原选择 turn 恢复结果，并以当前用户/会话权限重新校验冻结的文档、解析、投影和内容身份。
- 受限资料解释继续使用现有生成、审核、来源重验和 Host finalizer；审核不通过时不能把候选解释作为普通文本旁路发布。
- Skill 成功或失败后，父 Chat 都可继续新的资料任务、产物编辑或无关普通问答。

本批不把任意一个 Skill 的成功率当作组合平台是否成立的判据。Skill 的提示词、模型执行和交付合同属于独立质量层；通用接线通过 Host 输入、身份、结果回传和父生命周期验证，具体 Skill 另行记录成功或失败。

## 2. 关键实现

### 2.1 多结果与因果身份

`chat_content_work_context_service.py` 现在：

- 生成上限为 8 的 `evidence_result_N` Host 句柄；
- 按持久化工具回执的因果顺序恢复，而不是按墙钟时间取最后一条；
- 支持 `current_evidence.result_refs` 的单份和多份选择；
- 同 turn 使用活动 Agent run 身份，跨 turn 使用同一用户和 Chat 会话身份重新授权；
- 保存来源调用、publication hash、正文 hash 和完整内部来源身份；
- 给子 Skill 的可见提示只投影必要来源字段，避免把庞大的内部结构身份重复塞入模型输入；完整身份仍保留在持久上下文并用于重验。

未知句柄、跨父任务句柄、超过上限、来源或版本漂移均 fail closed。

### 2.2 父 Agent 与 Skill

- `run_skill` 和确认选择 schema 支持一个或多个 `current_evidence` 句柄。
- 用户已确认的 Host 冻结内容源优先于模型遗漏或陈旧的 `content_source` 参数。
- 重复请求能力选择不再错误终结父 turn；实际 Skill 失败作为可观察局部失败返回，父 Agent 可继续。
- 子 Skill 仍走原执行器、原完成合同和原 artifact 出口；没有产物时不会冒充成功。

### 2.3 最终消息、历史和页面

- 唯一父 finalizer 渲染 `其他任务结果` 与 `资料结果`，保留所有实际 publication。
- 资料原文只采用 Host 冻结对象；普通候选不能复制来源标识、定位符、原文或证据句柄进入未审核区。
- history adapter 恢复全部 publication；页面为普通混合消息保留正文，同时显示资料反馈和导出操作。
- 导出按同一消息中的全部已发布版本重新校验；不把组合元数据伪装为 artifact。

## 3. 自动化验证

### 后端定向回归

命令：

```bash
PYTHONPATH=backend:scripts backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_agent_composable_qfo_integration \
  backend.tests.unit.test_agent_default_policy \
  backend.tests.unit.test_tool_runtime_orchestration_tools \
  backend.tests.unit.test_unified_chat_artifacts \
  backend.tests.unit.test_document_source_limited_explanation_service \
  backend.tests.unit.test_limited_explanation_review_pair_contract -v
```

结果：`Ran 140 tests`，`OK`。

覆盖了普通工具目录保留 Skill、QFO 局部完成、多结果因果顺序、跨 turn 确认、来源重验、未知句柄拒绝、混合正文、多 publication 历史恢复、受限解释审核和子 Skill 失败回传。

### Agent Runtime

命令：

```bash
cd agent-runtime
npm test
npm run build
```

结果：118/118 通过，构建成功。

### 前端

命令：

```bash
cd frontend
npx tsc --noEmit
npx tsx --test src/lib/document-grounded-chat.test.ts
```

结果：类型检查通过；资料消息适配 20/20 通过。

`git diff --check` 通过。

## 4. 实际连续运行证据

### 4.1 混合普通文本与资料

会话 `d045dffe-9a44-4f84-82f9-65a3a856c8d7`、run `agent_run_ed169834...`：同一请求同时交付会议邀请和 PPI 原文；正式消息保留普通部分与冻结资料部分，反馈可持久化并在重载后恢复，导出返回 200。

### 4.2 多份 QFO publication

会话 `96bbf294-d80f-4107-bc8f-28cda6bb8c89`、run `agent_run_705c02a...`：正式消息包含 3 个独立 publication；导出响应 `x-publication-count: 3`，正文包含 7 个原文展示单元。导出是受控资料版本，不要求与含普通文本的整条消息逐字相等。

### 4.3 受限解释后恢复普通问答

会话 `05289fd7-88af-4b80-be08-3ccdd025d3c1`：

- 资料解释 run `agent_run_b8f44421...` 经 Query/Read/Explain/Review 成功发布，明确未判断患者适用性；
- 下一 turn `17 * 19` 的 run `agent_run_8adad674...` 使用 0 个工具、1 次模型调用，返回 `323`。

证明 reviewer 局部任务结束后，父 Agent 恢复普通对话环境。

### 4.4 两份资料交给 Skill：平台接线成功，Skill 交付失败

会话：[普通 Chat 双文档核验资料到 Skill](http://127.0.0.1:3000/chat/5c88af01-bca7-4a99-b401-5ea3cd272d2b)

原父 run `agent_run_72b629300e035adee831f36a348c766658a2f61b216eed8f` 发布两份独立结果：

1. PPI 共识中奥美拉唑口服制剂适应证表格行；
2. 儿童流感指南中奥司他韦 `>40 kg` 治疗/预防表格行。

Host 选择卡绑定：

```json
{
  "kind": "current_evidence",
  "result_refs": ["evidence_result_1", "evidence_result_2"]
}
```

确认 run `agent_run_010c10335e78240e607dfa2e9e0e117e65d8ff11cdb498d7` 创建的两次 `html-ppt` 子运行均收到：

- `content_work_context.kind = current_evidence`；
- 两个准确句柄；
- 相同冻结来源正文 hash `d2ce61adcfcbade5ab336387e7872d8e9eec5fb6bdb7f3fc276e6fa89a611ddd`；
- 完整文档/parse/projection/结构来源身份；
- 子输入分别为 1,590 和 1,573 字，未再触发旧的 `content_source_too_large`。

两次均因 `required_artifact_missing` 失败：完成合同要求 1 个 HTML，实际得到 0 个。该结果证明资料集合和通用子任务输入接线成立，但 `html-ppt` 本次没有完成自己的交付合同；不能把它写成组合能力失败，也不能把“被 Host 拦住”写成 HTML 成功。

同一会话随后 run `agent_run_60579b66b8ba5d10680976edca35df3c9e02215a9eb80ee7` 在 0 个工具、1 次模型调用下正确返回 `23 * 17 = 391`，证明 Skill 失败没有卡死普通 Chat。

实际页面重载已核对：两份原文、各自来源、导出/医生评价控件、Skill 失败说明和后续 `391` 均在同一页面可见。

## 5. 失败与边界

- `html-ppt` 本次两次未生成 HTML；这是具体 Skill/子模型交付质量失败，未修改 Skill 以制造通过，也未继续重试刷结果。
- 另一次长历史会话的确认在首次工具前被模型长度截断；属于模型/上下文质量失败，不是来源解析或跨 turn 授权失败。
- 旧多资料选择卡曾携带 `content_source=request`，只能作为旧合同对照，不能冒充本批 `current_evidence` 证明。
- 本批证明普通 Chat 的组合、来源与发布合同以及受限解释技术链；不证明所有自然输入都会正确选工具，不证明所有 Skill 稳定，也不构成医学领域正确性或患者适用性认证。

## 6. 本机状态与停用

本机完整开发栈健康，普通 Chat 地址：`http://127.0.0.1:3000/chat`。端口 3000、8000、8091 及本地数据库、Redis、Qdrant 均正常；文档队列生产者与 worker 身份一致、无排队任务。

停止应用但保留本地数据：

```bash
scripts/dev/stop-local-stack.sh
```

重新启动：

```bash
scripts/dev/start-local-stack.sh
```

本批未推送、未创建 PR、未合并、未部署到其他环境。

## 7. 2026-09-09 公共 Skill 执行与产物交付定点收口

### 7.1 本轮起点与范围

- 实际接续 HEAD：`5cbe2260ab6b8aee0217f25c0a95fb12b23f168e`。
- 分支：`codex/medical-kb-main-integration-20260909`。
- 起点只有 `storage/composable-qfo-model-captures/` 未跟踪历史证据；本轮未清理、覆盖或纳入提交。
- 本轮没有修改 QFO、医学知识库、来源核验、受限解释、Skill 包、前端或消息 finalizer；只修正所有文件型 Tool Runtime 共用的“模型输出在工具调用前被截断”处理。

### 7.2 三组记录的最早偏差

对两次已保存失败和一条可比成功记录逐层核对后，结论不是文件工具缺失，也不是 QFO 内容没有传到子任务：

| 记录 | Skill 版本 | 模型侧结果 | 文件工具 | artifact/完成合同 |
|---|---|---|---|---|
| 历史成功子 run `93f31fa1-9e4f-47db-b4d5-ab8532d8c5e9` | `98fea697-7253-40ee-91c0-fccc120c0dd0` | 正常进入工具循环 | 15 个工具步骤，包含实际 `write_file` | 生成 4,857 字节 HTML，`qualifying_count=1` |
| 原会话两次失败 | 同一版本 | 每次只发生 1 次模型调用，`completion_tokens=4000`、`finish_reason=length` | 0 个工具调用，sandbox 未启动 | 之后被通用完成门禁笼统记为 `required_artifact_missing` |
| 本轮新父 turn | 同一版本 | 第一个子 run 两次响应均被截断；现有父级自动重试的第二个子 run 首次截断后恢复 | 第二个子 run 实际 `write_file` 三次并 `read_file` 一次 | 合格 HTML 被收集、注册、展示和下载 |

原两次失败的子输入分别约 1,590 和 1,573 字，均带两个 `current_evidence` 句柄、冻结正文 hash 及完整文档/parse/projection/结构身份。最早偏差发生在模型尚未形成工具调用时：运行器已解析 `finish_reason=length`，却把无工具的截断片段继续交给“是否有必需 artifact”的完成门禁，因而丢失了真实原因。

同一 Skill 版本的成功记录证明文件写入、输出目录、artifact 收集和完成合同在可执行工具调用到达后可以工作；它不证明该 Skill 的模型执行始终稳定。

### 7.3 公共修复

`backend/app/services/deep_agent_tool_runtime_service.py` 现对“`finish_reason=length` 且没有完整工具调用”执行共用处理：

1. 截断正文不进入后续历史，也不进入用户可见输出；
2. 使用既有 `next_visible_output_recovery_budget` 做一次有界的响应驱动恢复，当前实测从 4,000 增至 8,000 tokens；
3. 恢复提示只要求最小合法工具动作，不要求重复计划或在正文中起草文件；
4. 第二次仍截断时以 `llm_truncated_after_recovery:length` 终止，保留真实 trace，不再被改写成 `required_artifact_missing`；
5. 不提高全局限制、不弱化 artifact 必需条件，也没有按 `html-ppt` 或其他 Skill 名称添加特殊分支。

该修复属于共用 Tool Runtime 的错误分类和一次性恢复能力。它没有改变某个 Skill 的提示词、模型路由、模板或内容标准。

### 7.4 自动化结果

新增固定测试覆盖：

- 首次截断后恢复为真实 `write_file`，并验证截断草稿没有回灌模型历史；
- 连续两次截断时保留 `llm_truncated_after_recovery:length`，不启动 sandbox，不出现 `required_artifact_missing`。

实际执行结果：

- 新增测试及相邻 finalizer 定向测试：6 项通过；
- 普通 Chat/QFO/Skill/受限解释既有定向回归：140 项通过；
- `test_deep_agent_runtime` 与 `test_child_skill_completion_contract`：`Ran 309 tests`，`OK`；
- `git diff --check`：通过。

这些固定测试证明共用运行器的截断处理和完成错误不会相互覆盖；不证明任意模型或任意文件 Skill 一定会生成合格产物。

## 8. 当前版本的真实连续路径

医生可直接打开本轮会话：

[医学资料检索、Skill 产物与后续普通问答](http://127.0.0.1:3000/chat/ab77daf3-39bf-4446-b4ff-09212ee0959e)

### 8.1 资料任务

父 run `agent_run_4a69389f6de961559c2156525b34c1238ecd3f0597a07860` 在正常知识库路径中取得并发布两个独立、Host 冻结的表格行：

1. `质子泵抑制剂审方规则专家共识.pdf` 中奥美拉唑口服制剂适应证行；
2. `儿童流感诊疗及预防指南(1).pdf` 中奥司他韦 `>40 kg` 的治疗和预防用法行。

正式消息 `6d231562-31a8-5966-8ebd-1f45f1ebca0e` 的受控导出返回 200，`x-publication-count: 2`；响应体 1,659 字节，SHA-256 为 `b2bf86234dc7805e71708d3d3a94b6d4a2bfbf9a3ae1415bb77f6ad300a59451`，与响应头 publication hash 一致。

### 8.2 Skill 与真实 artifact

确认父 run `agent_run_6671af4f4b9fd0bf67dfd4861748415d641a31c66492e957` 使用原生父级重试策略运行同一已发布 `html-ppt` 版本：

- 首个子 run `915c0e25-2db2-4bb1-8d00-92339d8b1612`：4,000→8,000 tokens 后仍被截断，准确失败为 `llm_truncated_after_recovery:length`，没有伪造 artifact；
- 自动重试子 run `77f97fe0-3848-47f8-a1fc-07c266f8e29e`：首次截断后恢复成文件工具调用，成功生成 `verified-excerpts.html`。

产物链的同一对象证据：

- 文件大小：4,540 字节；
- 文件与 HTTP 下载 SHA-256：`908ab5c31c70c722b406b53228a405a4c4e3769fea6f26bf35bc07acd94b0b60`；
- `session_artifacts.artifact_id=art_0269c407742440ad`；
- `artifact_versions.version_id=ver_36af5dbfb2c54e46`，`content_ref=run:77f97fe0-3848-47f8-a1fc-07c266f8e29e:path:verified-excerpts.html`；
- 会话 artifact API 返回相同 run、文件名、4,540 字节和可预览/可下载状态；
- 下载接口返回 200、`content-disposition: attachment; filename="verified-excerpts.html"`，下载字节与存储文件哈希一致。

页面里的 artifact 卡片是正式下载入口；后端可复核地址为：

`http://127.0.0.1:8000/api/v1/chat/artifacts/77f97fe0-3848-47f8-a1fc-07c266f8e29e/verified-excerpts.html?download=1`

### 8.3 Skill 后继续普通 Chat

同一会话后续 run `agent_run_e054b084d93badacff87d1274a826e6c983a11b462ad1bb7` 对“`12 * 13`”使用 0 个工具、1 次模型调用，正式 SSE 和数据库消息均为 `156`，发布核验通过。文件子任务的首个失败没有抹掉资料结果，也没有锁死父 Chat。

受限资料解释的最新既有实测仍是第 4.3 节会话 `05289fd7-88af-4b80-be08-3ccdd025d3c1`：解释经审核发布后可继续普通问答。本轮未修改该链，按任务约束没有为重复证明而再次调用模型。

## 9. 按模式状态与影响范围

- **普通 Chat 医学资料问答：可供医生测试。** 当前版本实际取得两份知识库表格来源，来源卡、反馈和受控导出仍使用同一 Host publication；受限解释沿用已验证链。
- **普通 Chat 与 Skill 组合：可供医生测试。** 多份已核验资料能进入子 Skill；Skill 成败是父任务内的局部结果，随后可继续普通问答。
- **公共文件执行与交付：本轮确认无独立写入/收集/注册阻塞。** 共用运行器已修正工具调用前截断的恢复和真实错误归因；本轮有真实文件、注册、版本和下载同对象证据。
- **`html-ppt`：本次父级最终交付成功，但仍不稳定。** 同一父 turn 的首次子尝试仍在 8,000 tokens 后截断，第二个子尝试才成功。后续若要提升稳定性，应作为该 Skill/模型执行质量单独处理；本批不再改提示词、模板或换模型刷成功。
- **未知或未证明：** 本轮没有证明所有 Skill、所有输入或所有医学问题都成功；也没有增加患者适用性判断或医学领域安全认证。

另有一次自然重试中，模型把可见来源 SHA 当成 `current_evidence.result_refs`；Host 在确认时以 `content_source_forbidden` 拒绝，未创建子 run。该记录证明来源边界没有因本轮修复而放宽，也说明跨 turn 调用应使用页面生成的 Host 选择句柄，不能把来源 SHA 当句柄。它不影响本轮正确选择路径的成功结果。

## 10. 当前服务与停用

本轮只重启本机开发栈以加载当前代码；没有部署到外部环境。医生入口继续使用：

`http://127.0.0.1:3000/chat`

停止应用且保留数据库、知识库和本地产物：

```bash
scripts/dev/stop-local-stack.sh
```

恢复：

```bash
scripts/dev/start-local-stack.sh
```

服务保持运行；本轮不推送、不创建 PR、不合并、不部署到其他环境。

## 11. 2026-09-10 普通 Chat 资料发布旁路定点收口

### 11.1 实现结果

本轮从 `87c771dfcfbc14b55797a04421479d569af959f1` 之后的现有组合实现继续，关键实现检查点为 `28bf397a`。变更没有把普通 Chat 改成资料专用会话，也没有删除 Skill 工具或跨轮上下文。

- 普通候选在正式提交前必须通过一次与真实问题、候选 hash、当前 publication 集合及 run/attempt 身份绑定的完成检查；没有调用 QFO 也不能绕过。
- 检查判定需要资料而当前没有 publication 时，Host 暂存候选并在同一父 turn 继续正规 QFO；未经审核的候选增量不进入网络正文。
- QFO 已发生但没有形成 publication 时，不再把资料草稿交给 generic 正文出口。合法 publication 与真正独立的普通任务文字可以在同一最终消息中组合。
- 所有 `composable_evidence_publications` 都由现有消息对象交给页面来源卡、原文预览、反馈和导出，不只显示最后一份 publication。
- PostgreSQL、JSON Schema 和 Node 解析器已经共同接纳版本化的 `default_agent_composable_*_v2` finalization receipt，避免 Host 已核验对象在提交边界被旧枚举拒绝。
- 新用户 turn 会移除上一 turn 的 Host 完成授权与已结束 QFO 流量，但保留公共对话及 Skill 历史，旧 token 不能跨 turn 复用。
- 纯普通回答不再被错误标成“资料阅读没有形成答案”；真正存在未完成资料子任务时仍显示准确提示。

这些约束不依赖药名、医学任务词典、编辑动作白名单、零工具默认放行或模型自报 `sufficient`。

### 11.2 实际会话证据

会话：[医学资料来源与普通追问连续验证](http://127.0.0.1:3000/chat/000984e8-475f-42be-a4ef-dee23fd95f6e)

- 资料 run `agent_run_7a6090c453780c23cfa53d01103476115aa1dd3e69113e2d` 实际执行 `Query → select → completion_review`，提交 `default_agent_composable_mixed_v2`。页面和已提交消息共同显示 `质子泵抑制剂审方规则专家共识.pdf`、第 3 页、表 5 的目标行、完整审核内容、来源卡和打开资料入口。
- 保存的失败 run `agent_run_5fdee5e219652d85b58b7a76355dc196cfded072563a1f2a` 证明旧 Host continuation 曾被下一轮模型重复使用；Host 全部拒绝且没有发布候选。修复后该权限只在原 turn 保留。
- 当前代码复测 run `agent_run_84ebd77c5527920992c4c4d9a024da2cc44ecb841a837469` 在同一 Chat 完成普通改写，DB finalization kind 为 `default_agent_composable_ordinary_v2`；正式正文只有经检查的普通结果，不含旧资料、旧来源或虚假的资料失败提示。页面刷新后仍同时保留前一轮真实来源和本轮普通回答。

### 11.3 定向验证与证明边界

- 后端组合、finalizer 与 Host policy：45 项通过。
- Agent Runtime 的候选抑制、完成检查、同 turn 接续、跨 turn 清理、Skill 历史保留及提交失败边界：30 项通过。
- Agent Runtime 构建及 `git diff --check`：通过。
- 本机端口 3000、8000、8091 与 PostgreSQL、Redis、Qdrant 均健康；文档队列身份一致。

结论：三个已知发布缺口已经在当前普通 Chat 路径收口，来源展示和跨轮普通回答在实际页面成立。完成检查仍是语义模型判断，不能据此宣称所有医学自然语言都能被确定性识别，也不等于医学正确性、患者适用性或临床安全认证。

## 12. 2026-09-10 可组合完成循环与终态所有权收口

### 12.1 起点与版本边界

- 本轮在 `codex/medical-kb-main-integration-20260909` 的实际 `894a883336f6553f8ab13cdcc4ca9d9be76345f0` 上继续；回退引用为 `codex/composable-completion-loop-pre-fix-20260910`。
- 本轮开始时通过远端实时查询确认 `origin/main=87c771dfcfbc14b55797a04421479d569af959f1`；没有推送或合并远端。
- 保留既有未跟踪模型捕获和历史证据；没有 reset、clean、rebase，也没有修改主工作树或 B1/B1.1。

### 12.2 已确认的因果链与实现

原会话 `5ee3a2b0-8c9a-424e-88e5-1ef5b5053bc8` 的失败 run `agent_run_31af7bc2d777e86b57edca45a5c167046ac428621b93171e` 在取得资料后反复进入 completion review。错误不是知识库没有答案，而是完成检查调用把不断增长的父级上下文送到隔离 reviewer，连续触发 `terminal_request_prefix_bytes must be <= 262144`；Host 仍保持 active，最终累计 253 轮和 2,057,896 输入字节。

本轮形成四个代码检查点：

1. `a1c7dfaf`：完成检查改为持久化 preflight；格式错误只允许一次纠正；Host/schema/binding/prefix 错误直接终结；completion reviewer 只计量自己的隔离请求；没有 publication 的 QFO 结果用固定不可用终态结束；可组合父级改用有限模型轮次和单请求上限。
2. `56c2a494`：当 QFO 已经提交受审 publication，而父级额外候选未获支持时，保留并发布既有受审结果，丢弃未受审增量，不再次打开同一资料任务。
3. `684690c8`：Node Runtime 与 Python 的 `completion_preflight/v3` 契约保持一致，旧 v1/v2 继续兼容。
4. `84bb79dc`：任何已传播到调用方的终态 Harness 故障都会标记缓存会话；下一用户轮次关闭故障 adapter，并从同一持久 session 重建，既不重放失败操作，也不让内存故障永久污染会话。

页面实测随后发现：成功的 compact terminal 回执旁仍会因为中间工具失败事件显示一张“未能完成”卡片。`606d5c63` 将 Host 的成功 terminal envelope 设为父轮次唯一终态；中间失败仍留在执行详情，不能再生成与已提交答案矛盾的失败表面，也不额外显示空的“已生成结果”标题。

这些修改没有用药名/任务词典、编辑豁免或零工具默认放行；没有删除 QFO、Skill、连续对话、来源身份、受审对象或 finalizer 约束。

### 12.3 分层验证

- Agent Runtime 构建通过；manual drive、隔离 reviewer、真实终结输入计量、故障 Harness 重建共 36 项通过。
- Agent Runtime service 独立测试 1 项通过。组合执行时曾观察到一次测试自身的并发 session-create 抖动；单项立即复现为通过，没有修改 allowlist 掩盖。
- Python 可组合 QFO、Chat adapter、Host policy、library document route 共 66 项通过。
- PostgreSQL 的“投影失败保留错误并精确关闭同一 attempt”集成测试 1 项通过。
- 前端 `assistantTurnView` 39 项、`AssistantTurnCard` 7 项及 Pi Chat DOM 回归通过；生产构建通过。
- E-controlled 真实 TXT parser/IR/projection/index 与原生 Pi/Node/Python/DB/SSE/history 链通过：`tasks/evidence/qfo-remediation-e-controlled-20260910t020833z-ce21d6a4`。Query 未给出目标、Find 预览没有前提，Read 返回完整第 16 页单元后才选择；DB、SSE、history 哈希一致，表格类型负例仍被拒绝。

### 12.4 真实运行与失败保留

本轮没有只保留最好结果：

- `agent_run_e411bd24...`：QFO 已提交受审 PPI publication 后，旧父级又执行 completion review 并重开 Query；该记录直接促成 `56c2a494`。
- `agent_run_98cdb700...`：Python 已输出 v3、Node 只接收 v1/v2，准确失败为 `agent_composable_completion_preflight_invalid`；该记录促成 `684690c8`。
- `agent_run_812bc6...`：受限解释 reviewer 返回长度截断，Host 准确终结为 `agent_finalizer_terminal_output_truncated`，没有 publication。紧随其后的同会话新轮次暴露内存 Harness 故障持续污染，促成 `84bb79dc`。

最终实际会话：`e197a85e-491f-43aa-beb0-a4fbed44d8c8`。

- 首轮 PPI 给药问题 run `agent_run_925da61b16347d68ff5d13aaf51cbc6a2414f68a1a5465ba`：8 次模型调用、6 个工具、约 46 秒，成功发布 1 个受控解释对象。来源是 `质子泵抑制剂优化应用专家共识.pdf` 第 6 页正文段落；最终消息 `7c5e3e07-c99c-5288-b3b9-8242e50540c9`，publication hash `sha256:f100e2865e7a2657f230a4eb6edbdc87822cffa74b10d28a643a5b10c342785b`。
- 同一会话第二轮奥美拉唑适应证 run `agent_run_b6ade843db347c2b645abf0bf1339e9d299ea894bb727270` 成功。最终消息 `4f8e7f07-c845-5c55-88d7-adbed2cc0ab8`，publication hash `sha256:718b5eedc23a78af40497d6a645a4ed3292ec663d93f4d5202482f6f69a42fdb`；来源包含同一共识第 3 页表格行上下文、第 2 页及第 1 页正文段落。表格结构以 exact hydration 绑定目标行和列头。
- 两轮 history 都消费已经提交的 Host publication；页面显示文件名、页码、正文/表格类型、原文、打开资料、反馈及导出入口。未经审核的父级候选没有进入正式正文。

这证明当前候选能在普通 Chat 中有限完成资料任务并继续下一轮，不证明所有模型输出都不会截断，也不证明医学安全性、患者适用性或领域 D 已完成。

### 12.5 当前判断

- **本机医生测试：可继续。** 普通 Chat、QFO、受限资料解释、来源卡、反馈/导出和跨轮连续性在上述实际会话成立。
- **故障恢复：边界已收口。** 持久终态精确关闭 attempt；故障 Harness 的下一轮重建由 Runtime 回归覆盖。没有把失败改写成成功或自动重放。
- **远端 main：未包含本轮修复。** 本轮没有推送、合并或部署到其他环境；最终远端 SHA 以交付时再次实时查询为准。
- **保留风险：** 外部模型仍可能产生长度截断或低质量动作；中间工具失败只改变页面终态投影，不从审计中删除；本轮未重跑全部历史 E-real，也没有扩大医学能力范围。

## 13. 2026-09-10 普通 Chat资料问答最短有效路径（v14）

### 13.1 本轮起点与根因

- 起点为本地候选 `1c3bd1da425cd021ca77a2fbf13608729b859010`；本轮保留既有未提交实现和历史证据，没有 reset、clean、rebase、推送或远端部署。
- 历史原问题“奥美拉唑的适应症”约 210 秒、10 个已接纳动作之外还包含并行动作拒绝、重复 Find/Read、格式修复和语义修订。当前实现中已经存在单元身份、已读标记和单动作提示，但普通可组合路径没有把它们完整投影成模型可消费的工作集进展；Explain/Revise 也仍让生成器重建 reviewer 字段和整份候选。
- 最早偏差不是“医学分类不全”，也不是“检索非空就应直接放行”，而是 Host 已知的动作、已读单元、结构补全、审核拒绝段和候选身份在 Python/Node/实际模型输入之间不一致。供应商仍可能无视 `parallel_tool_calls=false` 并在同一状态提交多个受控动作，因此 Host 必须在执行第一个动作前检查完整批次。

### 13.2 实现收口

- 新会话绑定 doctor-test v14；旧 v13 及更早绑定保持原合同。v14 在 Query 后只公开当前 Host 允许的动作和对应字段；Find/Read 必须携带具体 `evidence_gap`，但该字段没有充分性判决权。
- 工作集回执区分新增完整单元、已读复用单元、新导航位置、结构上下文补全和已知结构限制；身份由文档、parse、projection、单元内容及复合上下文共同决定。已送达单元的别名命中返回当前合法 ref，不再次增加原文字节或冒充新证据。
- 同一模型响应里出现一个以上 `document_source_quote`，或它与另一工具同批出现时，Node 在执行任何动作前整批拒绝，并只安排一次 Host 纠正；独立 Skill 与普通父循环没有被全局禁用。
- Explain/Revise 的公开 schema 来自同一 Host 状态。Revise 只接受绑定原候选 hash 的 `replace/delete` 段补丁；Host 重建完整新候选并重新审核全篇。超过 6 段、错误字段、未知 segment 或 hash 漂移返回结构化路径和允许值，不截断正文制造通过。
- 完成检查升级到 `default-agent-composable-completion-preflight/v4`，新增 `publication_only`：当父候选只是“答案已发布如上”一类状态、确认、指针或复述且没有独立普通交付时，Host 丢弃父候选，只提交已审核 publication。没有真实 publication 时该动作被拒绝。真正独立的会议邀请、普通写作或 Skill 结果仍沿 `not_required` 混合交付。该规则不依赖药名、页码、医学词典或文字白名单。

### 13.3 固定与构建验证

- Python 分模块运行：可组合 QFO 25 项、受控原生工具 40 项、Host policy 6 项、Default policy 9 项、Chat adapter 20 项、Chat 74 项，共 174 项通过。一次将多个旧测试模块放进同一解释器时出现全局 mock/环境污染；逐模块复现全部通过，没有修改 allowlist 或删除断言。
- Agent Runtime 构建通过；隔离上下文、完整批次预检、Host gateway 共 36 项通过。`git diff --check` 通过。
- 已覆盖：Query 直接 Explain、真实补读、别名复用、不同文档同文保留、结构上下文新增、整批预执行拒绝、结构化 revise、7 段负例、publication-only 必须存在已审核结果、真正普通任务混合交付和旧合同兼容。

### 13.4 实际模型与时延对照

本轮沿用 Registry 36 的 `default_agent_turn_v1 -> deepseek-v4-flash`，没有切换模型或资料版本。原始记录位于 `tasks/evidence/qfo-answer-path-live-20260910t045225z-cee6eb85`；最终两次失败边界位于 `tasks/evidence/qfo-answer-path-final-20260910T052653Z`。

| 场景 | 结果 | 动作 / 模型调用 | 端到端时延 | 内容质量与边界 |
|---|---|---:|---:|---|
| 历史原问题基线 | 成功但冗长 | 约 10 个已接纳动作，另有多次拒绝/修订 | 约 210 秒 | 最终有答案和来源，但路径含重复读取、协议试错和全量重写 |
| v14 原问题，新普通 Chat | 成功 | Query→Read→Find→Find→Read→Find→Read→Read→Explain→Review→Completion；13 次模型调用 | 80.201 秒 | 正确区分口服 5 项与注射 6 项并显示来源；本次真实 Query 只返回无表头矩阵行，补读有事实依据，不冒充“Query 已就绪” |
| v14 明确口服问题，同一 Chat 下一轮 | 成功，短路径 | Query→Explain→Review→Completion；5 次模型调用 | 39.126 秒 | Query 已含第 3 页表 5 完整行；未再 Find/Read；回答 5 项适应证并保留来源和解析局限 |
| v14 大剂量 PPI 对照 | 成功，短路径 | Query→Explain→Review→Completion；5 次模型调用 | 41.051 秒 | 正确回答分早餐前/晚餐前服用及资料内理由；父级仍出现旧的冗余状态句，促成 v4 completion 修复 |
| v14 LPRD 确需补读 | 成功 | Query→Find→Read→Explain→Review→Completion；7 次模型调用 | 54.263 秒 | 首次 Query 没有三个完整阈值；Find/Read 后回答症状改善>50%、RSI≥6、RFS≥3；无格式重试、无语义 revise；旧父级英文状态句促成 v4 修复 |
| v4 修复后真实复测 1 | 失败并安全终止 | 首轮模型同批给出 Query+task_create；0 个业务动作采用，2 次模型调用 | 4.952 秒 | Host 在执行前整批拒绝；纠正请求发生外部 `agent_model_stream_error`；没有正文、来源或 publication 外发 |
| v4 修复后真实复测 2 | 失败并安全终止 | Query 已采用；下一轮同批给出两个 Find；1 个业务动作采用，3 次模型调用 | 22.446 秒 | Host 在执行前拒绝两个 Find；纠正请求发生外部流式错误；没有错误答案或错误来源发布 |

相较历史约 210 秒，当前成功原问题 80.201 秒约缩短 61.8%；Query 真正就绪的直接场景为 39.126 秒，确需补读的场景为 54.263 秒。这个结果证明短路径和补读路径均实际可达，但不证明当前模型每次都遵守单动作合同。最后两次失败不能删除或追认为成功，也不能用 Host 拦住错误来计作任务回答正确。

### 13.5 当前结论与保留问题

- 成立：Host 工作集去重、状态依赖 schema、整批预执行拒绝、结构化修订、完整重审、来源/消息出口和两条成功路径均有代码与实际记录。
- 成立：本机 3000/8000/8091 使用当前脏工作树构建并保持运行；数据库和知识库数据未清理。
- 未完全成立：外部模型仍会在同一状态输出两个工具调用；当前端点随后两次纠正请求均流式失败。Host 保证失败关闭，但医生侧可用性仍受模型/端点稳定性影响。
- 未宣称：检索 100% 命中、医学语义普遍正确、患者适用、所有 Skill 通过或生产可上线。没有新增充分性分类器，也没有重建检索。

## 14. 2026-09-10 普通 Chat 三个已证实边界的定点修复

### 14.1 当前基线与历史结论更正

本轮继续实际提供本机服务的 `yxdp2-medical-kb-main-integration-20260909` 工作树，HEAD 为 `a64506a0f36dddeaef38691f16db90ff3c0e50aa`。开始时已跟踪源码干净，既有未跟踪捕获和历史证据全部保留。本轮没有提交、推送、合并、重建知识库或修改运行开关。实时 `git ls-remote origin refs/heads/main` 返回 `87c771dfcfbc14b55797a04421479d569af959f1`，不是本机修复版本。

第 13 节的历史成功记录发生在最后 v4 完成合同修订之前，不能证明最后 v4 的完整发布链已经成功。随后 10 道题实际有 13 个 turn（测试脚本误发了 3 个重复 turn）：13 次中 9 次被执行器的完成枚举拒绝、4 次 HTTP 400，均没有正式 finalization/completion 回执。应保留这个失败基线，不能以早期成功替代最终代码验证；重叠执行也不能用作可靠的串行时延基线。

### 14.2 因果链与最小改动

1. **模型侧 schema 与实际 Pi 执行 schema 不一致。** Python preflight 和 Node 隔离请求已经允许 `publication_only`，但 `agent_default_tool_spec_service.py` 提供给已安装工具的 schema 仍只有旧三值。Pi 在调用 Python 之前就拒绝了合法结果。现在执行器使用共同枚举全集，逐请求合同继续按版本收窄；Python 仍检查持久状态、签名、run/attempt、候选和 publication 身份，并明确拒绝旧合同使用新值。没有以 `publication_only` 放行未审核候选或不存在的 publication。
2. **Host 批次拒绝遗留空 assistant，被错误转换为供应商消息。** Node 保留被拒绝批次的空审计记录和 Host 纠正，但 `_openai_messages` 以前会外发 `{role: assistant, content: null}`，没有正文也没有工具调用。本轮仅在供应商转换处跳过这种空消息；不修改持久记录，不丢弃真实工具调用/结果配对，也不删除纠正提示。相同历史请求的真实对照：修改前 HTTP 400，端点明确返回 `Invalid assistant message: content or tool_calls must be set`；仅去掉该空消息后 HTTP 200。请求、响应和审计均已留存。`chat_stream.py` 同时读取流式错误响应体，让原有有界错误审计能记录真实原因，不再只剩模糊的 stream error；没有增加重试。
3. **资料审核对混合事实的判定过粗。** 旧 Q08 候选把来源内剂量规则与自认“并非资料原文”的一般药理解释放在同一段，reviewer 仍全部标为 supported。本轮只细化现有资料审核提示：每个事实子句都要有支持；一段混入未支持机制、逆推或常识时不能因为主旨相关而通过；可保留资料规定并明确解释缺口。沿用原候选、来源、完整重审和 Host 门禁，没有新增医学词典、分类器或另一个审核框架。提示与 review_context_hash 一起变化，不改写旧回执。

### 14.3 固定回归与真实边界对照

- Python 六个相关模块合计 82 项通过，覆盖消息转换、HTTP 错误审计、资料审核合同、组合 QFO、finalizer 与 Default Agent policy。
- 使用锁定 Node 22.19.0 构建，Runtime 37 项通过。新测试读取实际 Python execution schema 和 preflight，经过 Node 请求投影，再调用安装依赖的 `validateToolArguments`；不是分别 mock 两个 schema。兼容测试保留 v3 请求可见枚举、非法新值、候选暂存、批次拒绝、Skill 历史和故障终态。
- `git diff --check` 通过。未改前端业务代码，未重跑全部历史或文件生成 Skill。
- 真实传输对照为同一请求的 400→200，只证明供应商消息表示修复，不执行返回工具、不冒充原生端到端。
- 真实 reviewer 对旧 Q08 候选改判拒绝。另一份事先标成“accept”的人工修订 fixture 仅删除第 4 段额外机制，但第 3 段仍有“未超过阈值就维持每天一次”等逆推；reviewer 同样拒绝。原预期及失败保留，没有偷偷改为通过，也没有继续放宽审核。该 fixture 的正例标签不充分，不能归纳为模型质量提升/下降；后述真实 LPRD 发布提供正常正例。没有将模型审核结果冒充独立医学 D 结论。

本轮工具脚本自身的问题也保留：最初直接传输探针用了不在现有 DB 合同内的 `source_kind`，实际外部请求后审计写入失败；后改用已有 `admin_test`，不修改数据库枚举。该外部失败请求计入事实，共 5 次直接传输/审核探针请求（含该次失败）。初版新 Node 测试缺少 ToolCall 的 type，编译报错后修正；Python 初次组合命令漏 `scripts` 导入路径，修正命令后通过，没有删除断言。

### 14.4 真实普通 Chat 与操作中断记录

所有自然请求沿现有普通 Chat API、Pi、Python gateway、QFO、review、completion 与 Host finalizer 执行。使用原有 Registry 36 的 `default_agent_turn_v1 → deepseek-v4-flash`，未更换端点或模型，不控制查询排序或动作序列。

| 场景 | 实际会话 / run | 结果与耗时 |
|---|---|---|
| 口服奥美拉唑适应证 | `d948c40c-f71e-4d78-b140-e7c1c2791cbb` / `agent_run_25c984511a6cdc90b7e822b142d5b3027d8732f3316682c9` | 166.152 秒，11 次模型调用、9 个工具。已经取得核心依据，但另加的跨文件制剂范围概括在一次修订后仍未获支持，最终固定不可用提示。**任务回答失败**，不因 qualified completion 而计成功。 |
| LPRD 饮食与生活方式 | `68276e5f-4742-43ce-af6c-cbf93edb6a4b` / `agent_run_af56eea811d0f0e0267c99522ffb49d89f62f4f86617d9c1` | 81.901 秒，8 个工具，实际 `query → find → read ×3 → explain → review → completion_review(publication_only)`。成功发布资料解释，来源为《咽喉反流性疾病诊断与治疗专家共识.pdf》第 10 页的标题式条款和正文；页面可展开原文、文件名、页码和打开资料入口。 |
| 资料失败后同 Chat 普通追问 | 上述口服适应证 Chat / `agent_run_acd6f3ca78c5303fe7bcf1b0b157ce320c48e785fb4ae78e` | 8.590 秒，回答 12×13=156，`default_agent_composable_ordinary_v2`；没有重新调用 QFO 或把会话永久锁成资料模式。附加了可继续旧话题的提示，不影响算式答案，但仍有可精简的冗余。 |

剂量理由原问题第一次运行 `agent_run_4aa40b655acd19d9bb208ae5ca84c48fda0363e9479a778e` 因本轮操作失误中断：在 SSE 进行中追加测试脚本的离线比较函数，触发 uvicorn 全目录 WatchFiles 重载，旧连接继续轮询而新 Host 请求无法接入。保存了中断前工具/轮次、原 SSE、失败 DB 记录和恢复后的 history；随后通过现有本机脚本恢复应用，数据库未停用或清理。导出首次和直接 localhost 重试也在这段重载期间超时，不能据此断言导出模块或代理故障。恢复后同一消息导出 HTTP 200（1541 bytes）。

这次中断不是自然模型失败，也不是成功回答。没有覆盖原记录；补测 runner 放在工作树之外并保存源码副本，业务源码保持冻结，仅替代这一被操作中断的场景，不重跑已完成失败以刷分。

### 14.5 可复核材料与命令

本轮证据单独存放 `tasks/evidence/chat-boundary-closeout-20260910/`：业务源码哈希、测试日志、固定请求和预期、真实传输/审核响应、Chat 原请求、工具和审核回执、finalizer/消息 artifact、网络流、history、页面 DOM/截图及实际导出。没有重新打包全部历史。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:scripts:. backend/.venv/bin/python -m unittest backend.tests.unit.test_agent_model_gateway backend.tests.unit.test_agent_model_stream backend.tests.unit.test_document_source_limited_explanation_service backend.tests.unit.test_agent_composable_qfo_integration backend.tests.unit.test_agent_default_finalizer_service backend.tests.unit.test_agent_default_policy -v
cd agent-runtime
/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node --test dist/test/composable-boundary-contract.test.js dist/test/isolated-review-context.test.js dist/test/manual-drive-adapter.test.js
```

`scripts/chat_boundary_closeout.py` 保存本轮探针与普通 Chat runner。`prepare/transport/review/live` 会产生相应副作用（后三者含真实模型），不能当作离线回归自动重跑；请求文件使用独占创建，防止覆盖原结果。正常完整批次可用 `compare` 离线核对消息；本次人工操作中断及单独补测须按实际记录分列。捕获位置是应用请求与解码流，不声称供应商原始字节。

本机启动/更新和停用沿用 `scripts/dev/start-local-stack.sh`、`scripts/dev/stop-local-stack.sh`（不带 `--infra`）。本轮保持服务运行；`a64506a0` 是目录基线，当前服务另加载本轮未提交源码，不能把基线 SHA 或远端 `87c771df` 当作运行中完整代码身份。

### 14.6 本轮最终结果与边界

剂量理由问题补测会话为 `638c0a0b-b89c-4c24-aeb8-b52421213453`，run 为 `agent_run_9e839eeb6cd4b29ab554061818e6789a89434391b9942d82`。6 次模型调用、5 个工具，121.092 秒；`query → find → explain → review → completion_review(publication_only)` 成功提交。Query 原本已提供最终采用的完整表格单元，Find 是导航，不冒充已读证据。最终回答区分了口服/注射门槛，来源为《质子泵抑制剂审方规则专家共识.pdf》第 3、2 页表格行及必要上下文；没有复现旧候选那段自称资料之外的药理解释。但它把“为什么”改述成“资料规则要求如此”，未明确解释缺口，故人工任务判断为**部分回答**，不接受 reviewer 的 `task_completeness=complete` 作为最终评分。“强制用法限定”的措辞强度也未经领域人员裁定。

四个完整执行的自然 turn 分列为：LPRD 与普通追问完成；口服适应证未完成；剂量理由部分完成。另有一个本次脚本重载导致的中断，不混入自然质量分母。完整执行的四轮均无枚举拒绝/HTTP 400，并已提交一致的终态正文；这不是“四题全对”。LPRD 10 次模型调用、81.901 秒，含一次 Host 拒绝后接续；口服题也实际出现初轮 Query+task_create 被整批拒绝后正常继续，保存的两份原生请求证明新转换没有再发空 assistant，而不是仅靠直接供应商探针。

`message-comparison-v2.json` 核对了 finalizer 的正文 hash、DB 正文、DB artifact、网络唯一正文以及 history 对应对象。三条资料类终态保留相同 message_id；普通文本按照既有 `chat_message_adapter.core_to_ui_messages` 的相邻合并合同，history 的 UI id 是原生 default_agent 工具分组 id，因此还用同 run_id + client_message_id + 完整正文确认对应关系。第一版比较把这个已有 UI 分组规则误当成身份丢失，其失败输出保留，第二版明确记录映射而非只凭同文放行。资料 publication 的 hash 存在于同消息 history；SSE 此路径交付已提交正文与消息生命周期，并不另传整份 publication。未声称 SSE 存有实际上没有的 publication hash。

失败和后处理的源码版本分别留存：`live-executed-runner.py.txt` 的 SHA-256 精确匹配首次调用前 `live-freeze.json`（`7c60bb30497bf146c63a80ec4966dd5a2138ecdbd680cb62a8615125c28acba5`）；恢复脚本来自工作树外，有独立冻结；后处理版本另存，不冒充全部执行时源码。原生记录包括 43 次主路由审计（含中断运行的 14 次）、8 次标题审计；直接传输/审核探针另有 5 次，含 1 次事后审计写入失败。全部失败保留，无新一轮全面评估或费用效果结论。

最终服务检查：3000 PID 15927，8000 reloader PID 15654 / 加载子进程 PID 17206，8091 PID 15788，工作目录都在本实验工作树；健康检查、知识库数据哨兵、文档队列身份正常。UI 已验证 LPRD 回答、文件名/页码、原文展开、反馈控件；实际导出文件为 `tasks/evidence/chat-boundary-closeout-20260910/lprd-published-export.txt`。没有替医生提交评价，也没有把这些验证当作领域审核。

- **Now（本轮完成）：** 两个明确阻断交付的 schema/消息转换缺陷修复；旧混合事实误放行反例在新审核请求中被拒绝；原生发布、来源页面与跨轮普通回答得到实际验证。本机服务保持运行，源码未提交，远端未改变。
- **Later（明确剩余）：** 已有资料仍可能因无效修订而整题不答；“回答了规定但没有回答原因”仍可能被模型误标完整，真实审核还有误判风险。下一步应围绕这两份完整失败记录修复回答完成性，不能用更大检索规模或调高通过率替代根因。
- **Not needed：** 本轮不重建检索、不新增分类器/编辑白名单、不重新优化 html-ppt、不扩大普通 Chat 为独占资料会话。不能宣布全部医学问题已解决或可用于临床决策。
