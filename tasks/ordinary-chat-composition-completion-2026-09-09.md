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
