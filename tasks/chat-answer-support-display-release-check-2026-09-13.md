# Chat 回答支持边界与资料展示：合并前检查

日期：2026-09-13。基线：`6c188eeed8d2e334222d18c14fc9d4dec3a3d3cb`。

## 范围与结论

用户授权先完成既有改动的收尾、提交、推送和合并，然后形成跨页完整阅读单元计划，确认后再开发。本次不部署中间机，不重建索引。

发布前用户追加要求“不走 CI”：本次提交使用 `[skip ci]`，不创建 PR；在远端 main 允许且仍是当前提交祖先时，采用非强制 fast-forward 推送。不会更改分支保护或仓库 CI 配置。

**READY：针对本次明确发布范围的代码检查和本地回归通过。此记录不代表远端 CI 或合并已完成，也不表示所有医学回答、跨页或截断问题已解决。**

发布内容：

- 只读资料展示投影：使用已发布引用及其固定文献版本恢复分组和阅读顺序；保持逐条原文、引用、审核状态及复制内容；额外结构不可用时回退。
- 回答支持 v20：区分 direct / partial / none / unknown；无支持不发布无关候选，审核失败不伪装为正常无支持；部分回答仍要求已发布的每段得到支持。
- 固定文档无支持时，提供用户点击后的普通 Chat 草稿跳转，不自动发送、不改变原会话绑定。
- 相关后端、Node、前端测试、最小文献 fixtures、只读回放脚本及既有计划/验收记录。

不发布：跨页合并实验逻辑、实验原始响应/冻结包、storage 数据、其他工作区文件。模型参考风险策略保持用户确认的既有状态；不新增医学分类器、模型专属逻辑、模型路由或服务。

## 当前代码检查

- 逐项查看生产 diff、新增展示服务和相关回归；未发现阻塞本期限定目标的新增问题。
- 展示通过现有 publication 校验、文献 ACL、固定 projection/IR 和原文重放后附加 UI-only 元数据；不进入 LLM CoreMessage，不提升 parent context 的证据资格。
- 新增 answer_support 的合法组合、旧格式绕过、无支持短状态、review_failed、部分回答和最终落库校验有定向测试。
- Node v20 继续沿用隔离上下文、引用绑定及单次审核上限；生成器不暴露审核专用字段。
- 草稿仅存浏览器 sessionStorage，URL 不带问题正文，读取后删除，保留用户已有输入，不自动发送。
- 构建产物重新生成，未出现额外不相关的 tracked 变更。

## 本轮执行的验证

1. 后端 194 项通过，0 失败。第一次命令仅含 `PYTHONPATH=backend`，一项测试导入既有脚本失败；补充 `scripts` 路径后重跑同组并加入相邻失败/引用/模型参考回归，全部通过。未修改测试或生产代码绕过该失败。
2. Node 构建通过；隔离审核上下文与截断网关 38 项通过。
3. 前端 adapter 20 项、组件 34 项、复制 3 项、分组及注入/回退测试、字面原文 DOM、一次性草稿、首轮交接与 Pi Chat API/DOM 均通过。TypeScript 无输出错误，退出码 0。
4. 五个既有会话只读回放通过，覆盖普通 Chat、固定单文档、固定多文档、独立资料与表格。原例仍为 9 引用/4 组；同表样例为 7 引用/2 组；所有样例无 fallback 组。每份固定 IR/projection 每个响应最多加载一次，6–8 次有界查询。
5. 原文/消息摘要前后不变，业务任务计数不变；本轮新增真实模型调用 0。
6. 与上一轮三条真实问答验收冻结的 28 个源码文件逐项比较 SHA-256，全部一致。因此复用该轮真实执行证据，不把本轮离线测试称为再次真实生成。

可复现命令：

```sh
PYTHONPATH=backend:scripts backend/.venv/bin/python -m unittest backend.tests.unit.test_chat_answer_support_boundary backend.tests.unit.test_chat_evidence_display_service backend.tests.unit.test_document_source_limited_explanation_service backend.tests.unit.test_document_source_quote_publication_service backend.tests.unit.test_composable_candidate_reference_protocol backend.tests.unit.test_unified_chat_artifacts backend.tests.unit.test_library_access_service backend.tests.unit.test_composable_tool_execution_failure backend.tests.unit.test_composable_review_citation_recovery backend.tests.unit.test_chat_model_reference -q
PYTHONPATH=backend backend/.venv/bin/python scripts/chat_evidence_display_replay.py
```

前端目录：

```sh
npm run test:document-grounded-chat
./node_modules/.bin/tsx src/lib/evidence-search-draft.test.ts
npm run test:chat-pi-runtime
./node_modules/.bin/tsc --noEmit --incremental false
```

Agent Runtime 目录：

```sh
npm run build
node --test dist/test/isolated-review-context.test.js dist/test/review-truncation-gateway.test.js
```

## 证据与未决边界

- 已有展示验收：`tasks/chat-evidence-reading-organization-validation-2026-09-12.md`。
- 已有真实问答三例验收：`tasks/chat-answer-support-boundaries-round2-2026-09-13.md`。初轮失败保留在相邻 validation 记录，不覆盖历史。
- 尚未宣称解决：跨页模型阅读组织、语义审核误判、所有超长输出、答案冗长、纯模型参考的医学风险。
- 合并后的新计划不得将本次 UI 合组等同于建索引/模型阅读合并。新计划仍需用户确认后才能开发。
- 数据与原运行状态不迁移；本次不重启整套服务，不将本地测试等同于中间机已更新。
